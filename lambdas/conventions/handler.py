"""conventions Lambda (docs/schema.md 3, 4.4, 4.5, 4.12, 5, 6 and 11).

Implemented here: list and get conventions, `PUT /fields`, the structured template (GET, PUT), the
deadline settings (GET, PUT) and the whole state machine: sign, reject, request-modification,
correct (`PUT /{id}`) and submit, and the convention PDF (`GET /pdf-url`, FINAL at approval, PREVIEW on
demand; needs the PDF layer or the bundled packages, see infra/build_layer.py).

State machine (every write is ONE transaction: the Conventions update, conditional on the state that
was read, plus the ConventionEvents puts; a lost race re-reads and retries, 3 attempts):

    SUBMITTED --ETU sign--> SIGNED_STUDENT --ENT sign--> SIGNED_COMPANY --RESP sign--> APPROVED
    SUBMITTED | SIGNED_STUDENT | SIGNED_COMPANY --reject (ENT, RESP)--> DRAFT
    SIGNED_STUDENT | SIGNED_COMPANY | APPROVED --request-modification (ETU, ENT)--> DRAFT
    DRAFT --correct (RESP, STATIC fields and articles only)--> DRAFT   --submit (RESP)--> SUBMITTED

The sparse index attributes (currentActorId, stepSince, noSupervisorEtab, approvedAt) are ALWAYS
produced by `common.convention_state.index_attributes`, never written by hand.

Field values never leave this Lambda except in getConvention and the writes that return the
convention (only for the three signatories) and are never logged, never put in an event and never in
a notification: logs carry counts, events carry counts and hashes, notifications carry fixed texts.
"""
import base64
import copy
import datetime
import json
import os
import re

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
import boto3
from botocore.exceptions import ClientError

from common import convention_doc, convention_notify, convention_pdf
from common.config_health import run_config_health
from common.convention_state import (REJECTABLE_STATES, REOPENABLE_STATES, SIGN_STEPS,
                                     SUPERVISED_STATUSES, actor_for_state, expression_parts,
                                     index_attributes, resp_actor)
from common.convention_store import current_template
from common.cv import s3_client
from common.db import client, now_iso, now_iso_ms, table, table_name
from common.errors import ApiError, BadRequest, Conflict, Forbidden, NotFound
from common.response import Router
from common.users import plain

router = Router()

DEFAULT_LIMIT, MAX_LIMIT = 20, 100
FIELDS_ATTEMPTS = 4  # schema 6, Fields: a lost race is retried up to 3 times with a fresh read
EDITABLE_STATES = ("SUBMITTED", "DRAFT")
PARTY_SOURCE = {"ETU": "STUDENT", "ENT": "COMPANY"}  # who writes which fields
# Convention without templateSnapshot and values (listConventions); noSupervisorEtab is internal.
SUMMARY_FIELDS = (
    "conventionId", "studentId", "companyId", "offerId", "etab", "studentName", "companyName",
    "offerTitle", "state", "templateVersion", "completion", "documentHash", "frozenHash",
    "frozenAt", "signatures", "finalSha256", "shortRef", "currentActorId", "stepSince",
    "rejectionReason", "approvedAt", "createdAt",
)
DETAIL_FIELDS = SUMMARY_FIELDS + ("templateSnapshot", "values")
EVENT_FIELDS = ("type", "actorId", "actorRole", "fromState", "toState", "pdfSha256", "fieldCount",
                "oldHash", "newHash", "reason")
# LastEvaluatedKey attributes of each index, to refuse a forged cursor
CURSOR_KEYS = {
    "byCompany": {"conventionId", "companyId"},
    "pendingByActor": {"conventionId", "currentActorId", "stepSince"},
    "noSupervisor": {"conventionId", "noSupervisorEtab", "approvedAt"},
}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SER = TypeSerializer()


# ------------------------------------------------------------------ helpers
def _ser(value):
    return _SER.serialize(value)


def _to_dynamo(d):
    return {k: _ser(v) for k, v in d.items()}


def _is(err, code):
    return err.response["Error"]["Code"] == code


def _cancel_codes(err):
    return [r.get("Code") for r in err.response.get("CancellationReasons") or []]


def _retryable(err):
    """A cancelled transaction caused by a lost race (condition, conflicting transaction)."""
    codes = _cancel_codes(err)
    return not codes or any(c in ("ConditionalCheckFailed", "TransactionConflict") for c in codes)


def _invalid(message, fields=None, **details):
    """400 VALIDATION_ERROR. details.fields is an OBJECT { key: message } here (schema 8)."""
    return BadRequest(message, code="VALIDATION_ERROR",
                      details={"fields": fields} if fields is not None else details)


def _path(req, name):
    value = req.path_params.get(name)
    if not value:
        raise _invalid(f"{name} is required", field=name)
    return value


def _resp_etab(req):
    if not req.etab:
        raise Forbidden("Your account has no institution")
    return req.etab


def _event_item(convention_id, type_, actor_id, actor_role, at=None, **attrs):
    """A ConventionEvents item (schema 4.5): sk = `{timestamp with milliseconds}#{type}`.
    `at` forces the timestamp (see _next_ms). Never put a field value in `attrs`."""
    return {"conventionId": convention_id, "sk": f"{at or now_iso_ms()}#{type_}", "type": type_,
            "actorId": actor_id, "actorRole": actor_role, **attrs}


def _next_ms(timestamp):
    """The timestamp one millisecond later: SIGNED and APPROVED are written in one transaction and
    sk sorts by `timestamp#type`, where "APPROVED" < "SIGNED" would reverse them in the audit trail."""
    moment = datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ")
    moment += datetime.timedelta(milliseconds=1)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _encode_cursor(key):
    return base64.urlsafe_b64encode(json.dumps(key, separators=(",", ":")).encode()).decode()


def _page_params(req):
    limit = DEFAULT_LIMIT
    raw = req.query.get("limit")
    if raw is not None:
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            raise _invalid("limit must be an integer", field="limit")
        if not 1 <= limit <= MAX_LIMIT:
            raise _invalid(f"limit must be between 1 and {MAX_LIMIT}", field="limit")
    start = None
    cursor = req.query.get("cursor")
    if cursor:
        try:
            start = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        except Exception:
            raise _invalid("cursor is not valid", field="cursor")
    return limit, start


def _public(item, fields):
    """Allow-list of attributes (never the whole item), numbers as plain ints."""
    out = {k: plain(item[k]) for k in fields if k in item}
    out["signatures"] = out.get("signatures", [])
    return out


def _projection(fields):
    names = {f"#f{i}": name for i, name in enumerate(fields)}
    return ", ".join(names), names


def _load_convention(convention_id):
    item = table("conventions").get_item(
        Key={"conventionId": convention_id}, ConsistentRead=True).get("Item")
    if not item:
        raise NotFound("Convention not found")
    return item


def _authorize_signatory(req, item):
    """The student, the company and a RESP of the convention's institution: nobody else."""
    allowed = ((req.role == "ETU" and item.get("studentId") == req.user_id)
               or (req.role == "ENT" and item.get("companyId") == req.user_id)
               or (req.role == "RESP" and bool(req.etab) and item.get("etab") == req.etab))
    if not allowed:
        raise Forbidden("You are not a signatory of this convention")


def _events(convention_id):
    """The audit trail, oldest first. Events hold counts and hashes, never a field value."""
    kwargs = {"KeyConditionExpression": Key("conventionId").eq(convention_id),
              "ConsistentRead": True, "ScanIndexForward": True}
    out = []
    while True:
        res = table("conventionevents").query(**kwargs)
        for item in res.get("Items", []):
            event = {"conventionId": convention_id, "timestamp": item["sk"].split("#")[0],
                     **{k: plain(item[k]) for k in EVENT_FIELDS if k in item}}
            out.append(event)
        if not res.get("LastEvaluatedKey"):
            return out
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]


# --------------------------------------------------------------------- list
def _query_index(index, key_name, key_value, limit, start):
    kwargs = {"IndexName": index, "KeyConditionExpression": Key(key_name).eq(key_value),
              "Limit": limit}
    if start is not None:
        valid = (isinstance(start, dict) and set(start) == CURSOR_KEYS[index]
                 and start.get(key_name) == key_value
                 and all(isinstance(v, str) for v in start.values()))
        if not valid:  # a forged cursor must not read another partition
            raise _invalid("cursor is not valid", field="cursor")
        kwargs["ExclusiveStartKey"] = start
    res = table("conventions").query(**kwargs)
    last = res.get("LastEvaluatedKey")
    return ([_public(i, SUMMARY_FIELDS) for i in res.get("Items", [])],
            _encode_cursor(last) if last else None)


def _without_supervisor(req):
    raw = req.query.get("withoutSupervisor")
    if raw is None:
        return False
    if str(raw).lower() not in ("true", "false"):
        raise _invalid("withoutSupervisor must be true or false", field="withoutSupervisor")
    return str(raw).lower() == "true"


@router.route("GET /v1/conventions", roles=("ETU", "ENT", "RESP"))
def list_conventions(req):
    """Summaries only (never values or templateSnapshot).

    ETU: Users.conventionId then GetItem. ENT: byCompany. RESP: pendingByActor `RESP#{etab}` (DRAFT
    and SIGNED_COMPANY waiting for the responsable) or, with withoutSupervisor=true, noSupervisor
    `{etab}`: both partitions are the caller's institution, nothing else is reachable.
    """
    without = _without_supervisor(req)
    if without and req.role != "RESP":
        raise Forbidden("withoutSupervisor is reserved to the responsable")
    limit, start = _page_params(req)
    if req.role == "ETU":
        student = table("users").get_item(
            Key={"userId": req.user_id}, ConsistentRead=True).get("Item") or {}
        if not student.get("conventionId"):
            return {"items": [], "nextCursor": None}
        expression, names = _projection(SUMMARY_FIELDS)
        item = table("conventions").get_item(
            Key={"conventionId": student["conventionId"]}, ConsistentRead=True,
            ProjectionExpression=expression, ExpressionAttributeNames=names).get("Item")
        return {"items": [_public(item, SUMMARY_FIELDS)] if item else [], "nextCursor": None}
    if req.role == "ENT":
        items, cursor = _query_index("byCompany", "companyId", req.user_id, limit, start)
    elif without:
        items, cursor = _query_index("noSupervisor", "noSupervisorEtab", _resp_etab(req),
                                     limit, start)
    else:
        items, cursor = _query_index("pendingByActor", "currentActorId",
                                     f"RESP#{_resp_etab(req)}", limit, start)
    return {"items": items, "nextCursor": cursor}


# --------------------------------------------------------------------- get
@router.route("GET /v1/conventions/{id}", roles=("ETU", "ENT", "RESP"))
def get_convention(req):
    """ConventionDetail: values and templateSnapshot for the three signatories of THIS convention."""
    item = _load_convention(_path(req, "id"))
    _authorize_signatory(req, item)
    return {**_public(item, DETAIL_FIELDS), "events": _events(item["conventionId"])}


# ------------------------------------------------------------------- fields
def _raise_if_frozen(item):
    if item.get("frozenHash") or item.get("state") not in EDITABLE_STATES:
        raise Conflict("The document is frozen. Request a modification", code="DOCUMENT_FROZEN")


@router.route("PUT /v1/conventions/{id}/fields", roles=("ETU", "ENT"))
def update_fields(req):
    """Each party writes only its own keys (ETU: STUDENT, ENT: COMPANY). Recomputes completion and
    documentHash, writes a FIELDS_UPDATED event with the party and the NUMBER of changed fields.

    Order of the answers: 400 (body, unknown key) then 403 (not a party, FIELD_NOT_ALLOWED) then 409
    DOCUMENT_FROZEN then 400 (a value invalid for its type). The student and the company write
    disjoint keys but share the hash: the update is conditional on the hash that was read, and a lost
    race is retried with a fresh read.
    """
    convention_id = _path(req, "id")
    body = req.json_body()
    extra = sorted(set(body) - {"values"})
    if extra:
        raise _invalid("Unknown fields", {k: "Champ inconnu" for k in extra})
    sent = body.get("values")
    if not isinstance(sent, dict) or not sent:
        raise _invalid("values must be a non-empty object", {"values": "Objet non vide attendu"})
    not_text = {k: "La valeur doit être une chaîne de caractères"
                for k, v in sent.items() if not isinstance(v, str)}
    if not_text:
        raise _invalid("Invalid values", not_text)
    new_values = {k: convention_doc.norm(v) for k, v in sent.items()}  # stored trimmed and NFC

    for attempt in range(1, FIELDS_ATTEMPTS + 1):
        item = _load_convention(convention_id)
        if not ((req.role == "ETU" and item.get("studentId") == req.user_id)
                or (req.role == "ENT" and item.get("companyId") == req.user_id)):
            raise Forbidden("You are not a party of this convention")
        snapshot = plain(item["templateSnapshot"])
        fields = {f["key"]: f for f in convention_doc.iter_fields(snapshot)}
        unknown = sorted(k for k in sent if k not in fields)
        if unknown:
            raise _invalid("Unknown fields", {k: "Champ inconnu" for k in unknown})
        denied = sorted(k for k in sent if fields[k]["source"] != PARTY_SOURCE[req.role])
        if denied:
            raise Forbidden("You cannot write these fields", code="FIELD_NOT_ALLOWED",
                            details={"keys": denied})
        _raise_if_frozen(item)
        errors = {}
        for key, value in sent.items():
            message = convention_doc.validate_field(fields[key], value)
            if message:
                errors[key] = message
        if errors:
            raise _invalid("Invalid input", errors)

        old = plain(item.get("values") or {})
        changed = {k: v for k, v in new_values.items() if old.get(k, "") != v}
        if not changed:  # a write that changes nothing writes nothing
            return _public(item, DETAIL_FIELDS)
        merged = {k: v for k, v in {**old, **changed}.items() if v != ""}
        if len(json.dumps(merged, ensure_ascii=False).encode("utf-8")) > convention_doc.MAX_VALUES_BYTES:
            raise _invalid("Invalid input", {"values": "Valeurs trop volumineuses (100 Ko maximum)"})
        completion = convention_doc.compute_completion(snapshot, merged)
        new_hash = convention_doc.hash_convention(snapshot, merged)

        try:
            _write_fields(item, req, changed, completion, new_hash)
            break
        except ClientError as err:
            if not (_is(err, "TransactionCanceledException") and _retryable(err)):
                raise
            req.log.warn("fields_retry", attempt=attempt, conventionId=convention_id)
            if attempt == FIELDS_ATTEMPTS:
                raise Conflict("The convention changed while saving, try again", code="CONFLICT")
    req.log.info("fields_updated", conventionId=convention_id, role=req.role,
                 fieldCount=len(changed))
    return _public({**item, "values": merged, "completion": completion, "documentHash": new_hash},
                   DETAIL_FIELDS)


def _write_fields(item, req, changed, completion, new_hash):
    """Conventions (SET / REMOVE per changed key, completion, documentHash) and the FIELDS_UPDATED
    event in one transaction, conditional on the hash that was read."""
    names = {"#v": "values", "#dh": "documentHash", "#c": "completion", "#s": "state",
             "#fh": "frozenHash"}
    values = {":new": new_hash, ":c": completion, ":old": item["documentHash"],
              ":sub": "SUBMITTED", ":draft": "DRAFT"}
    sets, removes = ["#dh = :new", "#c = :c"], []
    for i, (key, value) in enumerate(changed.items()):
        names[f"#k{i}"] = key
        if value == "":
            removes.append(f"#v.#k{i}")
        else:
            sets.append(f"#v.#k{i} = :v{i}")
            values[f":v{i}"] = value
    expression = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    event = _event_item(item["conventionId"], "FIELDS_UPDATED", req.user_id, req.role,
                        fieldCount=len(changed))
    client().transact_write_items(TransactItems=[
        {"Update": {
            "TableName": table_name("conventions"),
            "Key": {"conventionId": _ser(item["conventionId"])},
            "UpdateExpression": expression,
            "ConditionExpression": "attribute_not_exists(#fh) AND #s IN (:sub, :draft) AND #dh = :old",
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": _to_dynamo(values),
        }},
        {"Put": {
            "TableName": table_name("conventionevents"), "Item": _to_dynamo(event),
            "ConditionExpression": "attribute_not_exists(#cid)",
            "ExpressionAttributeNames": {"#cid": "conventionId"},
        }},
    ])


# ----------------------------------------------------------------- template
@router.route("GET /v1/templates/convention", roles=("RESP",))
def get_template(req):
    template = current_template(_resp_etab(req))
    if template is None:
        raise NotFound("The institution has no convention template")
    return template


@router.route("PUT /v1/templates/convention", roles=("RESP",))
def put_template(req):
    """The whole structure as version n+1 (Template save, schema 6): the previous versions are
    kept and the conventions already created keep the version they were created with."""
    etab = _resp_etab(req)
    body = req.json_body()
    errors = convention_doc.validate_template(body)
    if errors:
        raise _invalid("Invalid template", errors)
    settings = table("reference").get_item(
        Key={"type": "SETTINGS", "id": etab}, ConsistentRead=True).get("Item") or {}
    current = settings.get("templateVersion")
    version = (int(current) if current is not None else 0) + 1
    now = now_iso()
    structure = {key: body[key] for key in convention_doc.TEMPLATE_KEYS}
    names, values = {"#t": "type", "#tv": "templateVersion"}, {":new": version}
    if current is None:
        condition = "attribute_not_exists(#tv)"
    else:
        condition = "#tv = :n"
        values[":n"] = int(current)
    try:
        client().transact_write_items(TransactItems=[
            {"Put": {
                "TableName": table_name("reference"),
                "Item": _to_dynamo({"type": "CONV_TEMPLATE", "id": f"{etab}#v{version}",
                                    "version": version, "structure": structure,
                                    "createdAt": now}),
                "ConditionExpression": "attribute_not_exists(#t)",
                "ExpressionAttributeNames": {"#t": "type"},
            }},
            {"Update": {
                "TableName": table_name("reference"),
                "Key": _to_dynamo({"type": "SETTINGS", "id": etab}),
                "UpdateExpression": "SET #tv = :new",
                "ConditionExpression": condition,
                "ExpressionAttributeNames": {"#tv": "templateVersion"},
                "ExpressionAttributeValues": _to_dynamo(values),
            }},
        ])
    except ClientError as err:
        if _is(err, "TransactionCanceledException") and _retryable(err):  # two RESP saving at once
            raise Conflict("The template was changed by someone else, reload it", code="CONFLICT")
        raise
    req.log.info("template_saved", etab=etab, version=version)
    return {"etab": etab, "version": version, "createdAt": now, **structure}


# ----------------------------------------------------------------- deadline
def _settings_response(item):
    item = item or {}
    return {"deadline": item.get("deadline"), "deadlineEnabled": bool(item.get("deadlineEnabled"))}


@router.route("GET /v1/settings/deadline", roles=("ETU", "RESP"))
def get_deadline(req):
    """RESP: its institution. ETU: its own institution, read-only (Users GetItem then Reference
    GetItem). No SETTINGS item: deadlineEnabled = false and deadline = null."""
    if req.role == "RESP":
        etab = _resp_etab(req)
    else:
        etab = (table("users").get_item(
            Key={"userId": req.user_id}, ConsistentRead=True).get("Item") or {}).get("etab")
    if not etab:
        return _settings_response(None)
    item = table("reference").get_item(
        Key={"type": "SETTINGS", "id": etab}, ConsistentRead=True).get("Item")
    return _settings_response(item)


def _valid_date(value):
    if not isinstance(value, str) or not _DATE.match(value):
        return False
    try:
        datetime.date(int(value[:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        return False
    return True


@router.route("PUT /v1/settings/deadline", roles=("RESP",))
def put_deadline(req):
    """deadlineEnabled is required; a date is required when it is true. The item is updated key by
    key: templateVersion (same SETTINGS item) is never touched."""
    etab = _resp_etab(req)
    body = req.json_body()
    extra = sorted(set(body) - {"deadline", "deadlineEnabled"})
    if extra:
        raise _invalid("Unknown fields", {k: "Champ inconnu" for k in extra})
    enabled, deadline = body.get("deadlineEnabled"), body.get("deadline")
    errors = {}
    if not isinstance(enabled, bool):
        errors["deadlineEnabled"] = "Booléen obligatoire"
    if deadline is not None and not _valid_date(deadline):
        errors["deadline"] = "Date invalide (AAAA-MM-JJ)"
    elif enabled is True and deadline is None:
        errors["deadline"] = "Une date est obligatoire quand l'échéance est activée"
    if errors:
        raise _invalid("Invalid input", errors)
    names, values = {"#de": "deadlineEnabled"}, {":e": enabled}
    expression = "SET #de = :e"
    if deadline is None:
        expression += " REMOVE #d"
        names["#d"] = "deadline"
    else:
        expression += ", #d = :d"
        names["#d"] = "deadline"
        values[":d"] = deadline
    res = table("reference").update_item(
        Key={"type": "SETTINGS", "id": etab}, UpdateExpression=expression,
        ExpressionAttributeNames=names, ExpressionAttributeValues=values, ReturnValues="ALL_NEW")
    return _settings_response(res["Attributes"])


# =========================================================================== state machine
TRANSITION_ATTEMPTS = 3  # a lost race re-reads the item and replays the checks (schema 6)
REASON_MAX = 1000
# finalSha256 is the frozen documentHash (the canonical DOCUMENT hash, never a hash of the PDF bytes);
# it names the final PDF in S3 (see _pdf_target).
NAMES = {"#s": "state", "#sig": "signatures", "#fh": "frozenHash", "#fa": "frozenAt",
         "#dh": "documentHash", "#ca": "currentActorId", "#c": "completion", "#cc": "complete",
         "#rr": "rejectionReason", "#fs": "finalSha256", "#fk": "finalPdfKey", "#sr": "shortRef",
         "#ts": "templateSnapshot"}


def _names(*keys, **extra):
    return {**{k: NAMES[k] for k in keys}, **extra}


def _invalid_state(item, message):
    return Conflict(message, code="INVALID_STATE", details={"state": item.get("state")})


def _actor_of(req):
    """The currentActorId the caller would hold: its own id, or the queue of its institution."""
    return resp_actor(req.etab) if req.role == "RESP" else req.user_id


def _snapshot_and_values(item):
    return plain(item["templateSnapshot"]), plain(item.get("values") or {})


def _state_update(item, state, now, sets, removes, names, values, condition, supervised=False):
    """The Conventions `Update` of a transaction that leaves the item in `state`: the caller's own
    clauses plus the sparse attributes of `state` (convention_state.index_attributes)."""
    ix_sets, ix_removes = index_attributes(state, item, now, supervised=supervised)
    set_c, rem_c, ix_names, ix_values = expression_parts(ix_sets, ix_removes)
    removes = list(removes) + rem_c
    expression = "SET " + ", ".join(list(sets) + set_c)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    return {"Update": {
        "TableName": table_name("conventions"),
        "Key": {"conventionId": _ser(item["conventionId"])},
        "UpdateExpression": expression,
        "ConditionExpression": condition,
        "ExpressionAttributeNames": {**names, **ix_names},
        "ExpressionAttributeValues": _to_dynamo({**values, **ix_values}),
    }}


def _event_put(event):
    return {"Put": {
        "TableName": table_name("conventionevents"), "Item": _to_dynamo(event),
        "ConditionExpression": "attribute_not_exists(#cid)",
        "ExpressionAttributeNames": {"#cid": "conventionId"},
    }}


def _retrying(req, operation, convention_id, step):
    """Run `step` (read, check, write); a transaction cancelled by a lost race is replayed from a
    fresh read, so the answer is the one of the state that won (NOT_YOUR_TURN, INVALID_STATE...)."""
    for attempt in range(1, TRANSITION_ATTEMPTS + 1):
        try:
            return step()
        except ClientError as err:
            if not (_is(err, "TransactionCanceledException") and _retryable(err)):
                raise
            req.log.warn("transition_retry", operation=operation, attempt=attempt,
                         conventionId=convention_id)
    raise Conflict("The convention changed while saving, try again", code="CONFLICT")


def _has_supervisor(student_id):
    """The student already has an ACCEPTED or ASSIGNED supervision (read just before approval)."""
    sup = table("supervisions").get_item(
        Key={"studentId": student_id}, ConsistentRead=True).get("Item")
    return bool(sup) and sup.get("status") in SUPERVISED_STATUSES


def _next_short_ref(etab, year):
    """PFE-{year}-{seq}: atomic ADD on the Reference COUNTER item (schema 4.12), outside the
    transaction. `confirm` already assigns the shortRef, so this only runs for a convention that has
    none (a legacy item): a failed transaction would leave a gap, never a reused number."""
    res = table("reference").update_item(
        Key={"type": "COUNTER", "id": f"{etab}#{year}"},
        UpdateExpression="ADD #q :one", ExpressionAttributeNames={"#q": "seq"},
        ExpressionAttributeValues={":one": 1}, ReturnValues="UPDATED_NEW")
    return f"PFE-{year}-{int(res['Attributes']['seq']):04d}"


def _recheck_configuration(req, reason):
    """Raise the admin warnings now (a convention waits for a responsable that does not exist).

    Deployed: invokes the config_health Lambda asynchronously (CONFIG_HEALTH_FUNCTION, set by
    deploy.py); without the variable (tests, local runs) the check runs inline. Never fails the
    request: the daily check catches up (also when the index has not caught up yet)."""
    function = os.environ.get("CONFIG_HEALTH_FUNCTION")
    try:
        if function:
            boto3.client("lambda").invoke(
                FunctionName=function, InvocationType="Event",
                Payload=json.dumps({"source": "conventions", "reason": reason}).encode())
        else:
            run_config_health()
    except Exception as err:
        req.log.error("config_health_trigger_failed", reason=reason, error=type(err).__name__)


def _responsables(req, etab):
    """Every RESP of the institution, or None when the lookup failed (nobody is notified then)."""
    try:
        return convention_notify.resp_ids(etab)
    except Exception as err:
        req.log.error("resp_lookup_failed", etab=etab, error=type(err).__name__)
        return None


def _reason(body, required):
    """The `reason` of reject (required) and request-modification (optional): 1 to 1000
    characters once trimmed. Returns the normalized text, or None when absent and optional."""
    extra = sorted(set(body) - {"reason"})
    if extra:
        raise _invalid("Unknown fields", {k: "Champ inconnu" for k in extra})
    if "reason" not in body:
        if required:
            raise _invalid("Invalid input", {"reason": "Motif obligatoire"})
        return None
    raw = body["reason"]
    if not isinstance(raw, str):
        raise _invalid("Invalid input", {"reason": "La valeur doit être une chaîne de caractères"})
    if convention_doc.has_lone_surrogate(raw):
        raise _invalid("Invalid input", {"reason": "Caractère non valide dans la valeur"})
    text = convention_doc.norm(raw)
    if not 1 <= len(text) <= REASON_MAX:
        raise _invalid("Invalid input", {"reason": f"Le motif doit faire de 1 à {REASON_MAX} caractères"})
    return text


def _convention_out(convention_id):
    return _public(_load_convention(convention_id), DETAIL_FIELDS)


# -------------------------------------------------------------------------------------- sign
def _sign_attempt(req, convention_id):
    """Checks in this order: 403 (not a signatory), 409 INVALID_STATE, 409 NOT_YOUR_TURN, 409
    DOCUMENT_INCOMPLETE, 409 DOCUMENT_CHANGED. Completion and the hash are RECOMPUTED here from the
    snapshot and the values; the stored completion and documentHash are only compared, never trusted."""
    item = _load_convention(convention_id)
    _authorize_signatory(req, item)
    state = item.get("state")
    if state not in SIGN_STEPS:
        raise _invalid_state(item, "The convention cannot be signed in this state")
    role, next_state = SIGN_STEPS[state]
    actor = actor_for_state(state, item)
    if req.role != role or _actor_of(req) != actor:
        raise Conflict("It is not your turn to sign", code="NOT_YOUR_TURN", details={"state": state})
    snapshot, values = _snapshot_and_values(item)
    missing = convention_doc.missing_required(snapshot, values)
    if missing:
        raise Conflict("Required fields are missing", code="DOCUMENT_INCOMPLETE",
                       details={"missing": missing})
    doc_hash = convention_doc.hash_convention(snapshot, values)
    frozen = item.get("frozenHash")
    if item.get("documentHash") != doc_hash or (frozen and frozen != doc_hash):
        req.log.warn("document_changed", conventionId=convention_id, state=state)
        raise Conflict("The document changed since it was frozen", code="DOCUMENT_CHANGED")

    now, first, approving = now_iso(), not frozen, next_state == "APPROVED"
    signature = {"role": req.role, "signerId": req.user_id, "signedAt": now, "hash": doc_hash}
    names = _names("#s", "#sig", "#fh", "#dh", "#ca", "#c", "#cc")
    values_ = {":cur": state, ":next": next_state, ":empty": [], ":sig": [signature],
               ":h": doc_hash, ":actor": actor, ":true": True}
    sets = ["#s = :next", "#sig = list_append(if_not_exists(#sig, :empty), :sig)"]
    condition = ["#s = :cur", "#ca = :actor", "#dh = :h", "#c.#cc = :true",
                 "attribute_not_exists(#fh)" if first else "#fh = :h"]
    if first:  # the first signature freezes the document
        names["#fa"] = "frozenAt"
        values_[":now"] = now
        sets += ["#fh = :h", "#fa = :now"]
    supervised = False
    items = []
    signed_at = now_iso_ms()
    events = [_event_item(convention_id, "SIGNED", req.user_id, req.role, at=signed_at,
                          fromState=state, toState=next_state, pdfSha256=doc_hash)]
    if approving:
        supervised = _has_supervisor(item["studentId"])
        names["#fs"] = "finalSha256"
        sets.append("#fs = :h")
        if not item.get("shortRef"):
            names["#sr"] = "shortRef"
            values_[":sr"] = _next_short_ref(item["etab"], now[:4])
            sets.append("#sr = if_not_exists(#sr, :sr)")
        events.append(_event_item(convention_id, "APPROVED", req.user_id, req.role,
                                  at=_next_ms(signed_at), fromState=state, toState="APPROVED",
                                  pdfSha256=doc_hash))
        # The student enters the journal reminders: stageEtab = etab, lastJournal = the approval day,
        # kept when the student already has journals (a re-approval after a modification).
        items.append({"Update": {
            "TableName": table_name("users"), "Key": {"userId": _ser(item["studentId"])},
            "UpdateExpression": "SET #se = :etab, #lj = if_not_exists(#lj, :day)",
            "ConditionExpression": "attribute_exists(#uid)",
            "ExpressionAttributeNames": {"#se": "stageEtab", "#lj": "lastJournal",
                                         "#uid": "userId"},
            "ExpressionAttributeValues": _to_dynamo({":etab": item["etab"], ":day": now[:10]}),
        }})
    update = _state_update(item, next_state, now, sets, [], names, values_,
                           " AND ".join(condition), supervised=supervised)
    client().transact_write_items(
        TransactItems=[update] + items + [_event_put(e) for e in events])
    return item, next_state


def _notify_signed(req, item, next_state):
    convention_id = item["conventionId"]
    if next_state == "SIGNED_STUDENT":
        deliveries = [(item["companyId"], "CONVENTION_SIGNATURE_REQUIRED", "WARNING")]
    elif next_state == "SIGNED_COMPANY":
        resps = _responsables(req, item["etab"])
        deliveries = [(item["studentId"], "CONVENTION_SIGNED", "INFO")]
        deliveries += [(r, "CONVENTION_SIGNATURE_REQUIRED", "WARNING") for r in resps or []]
        if resps == []:  # nobody can sign: raise the admin warning (CONVENTION_WAITING_NO_RESPONSABLE)
            _recheck_configuration(req, "convention_without_responsable")
    else:
        deliveries = [(item["studentId"], "CONVENTION_APPROVED", "INFO"),
                      (item["companyId"], "CONVENTION_APPROVED", "INFO")]
    convention_notify.send(req, convention_id, deliveries, exclude=(req.user_id,))


@router.route("POST /v1/conventions/{id}/sign", roles=("ETU", "ENT", "RESP"))
def sign_convention(req):
    """Sign at the caller's step; the RESP signature is the final approval (schema 6, Sign and Approve).

    The first signature sets frozenHash = documentHash and frozenAt; each signature stores the hash
    it signs. Approval, in the SAME transaction: approvedAt, finalSha256, the Users attributes of the
    student (stageEtab, lastJournal), noSupervisorEtab (unless a supervisor exists) and the SIGNED and
    APPROVED events."""
    convention_id = _path(req, "id")
    item, next_state = _retrying(req, "sign", convention_id,
                                 lambda: _sign_attempt(req, convention_id))
    req.log.info("convention_signed", conventionId=convention_id, role=req.role, toState=next_state)
    _notify_signed(req, item, next_state)
    if next_state == "APPROVED":
        _generate_final_pdf(req, convention_id)
    return _convention_out(convention_id)


# ------------------------------------------------------------------------------------ reject
def _reject_attempt(req, convention_id, reason):
    item = _load_convention(convention_id)
    _authorize_signatory(req, item)
    state = item.get("state")
    if state not in REJECTABLE_STATES:
        raise _invalid_state(item, "The convention cannot be rejected in this state")
    now = now_iso()
    update = _state_update(
        item, "DRAFT", now, ["#s = :draft", "#sig = :empty", "#rr = :reason"], ["#fh", "#fa"],
        _names("#s", "#sig", "#rr", "#fh", "#fa"),
        {":cur": state, ":draft": "DRAFT", ":empty": [], ":reason": reason}, "#s = :cur")
    event = _event_item(convention_id, "REJECTED", req.user_id, req.role, fromState=state,
                        toState="DRAFT", reason=reason)
    client().transact_write_items(TransactItems=[update, _event_put(event)])
    return item


@router.route("POST /v1/conventions/{id}/reject", roles=("ENT", "RESP"))
def reject_convention(req):
    """Back to DRAFT, signatures and frozen hash cleared, the queue of the responsable. The reason is
    stored in rejectionReason and in the REJECTED event, never in a notification."""
    convention_id = _path(req, "id")
    reason = _reason(req.json_body(), required=True)
    item = _retrying(req, "reject", convention_id,
                     lambda: _reject_attempt(req, convention_id, reason))
    req.log.info("convention_rejected", conventionId=convention_id, role=req.role,
                 fromState=item["state"])
    if req.role == "ENT":  # the student and every responsable
        deliveries = [(item["studentId"], "CONVENTION_REJECTED", "WARNING")]
        resps = _responsables(req, item["etab"]) or []
        deliveries += [(r, "CONVENTION_REJECTED", "WARNING") for r in resps]
    else:  # the other parties
        deliveries = [(item["studentId"], "CONVENTION_REJECTED", "WARNING"),
                      (item["companyId"], "CONVENTION_REJECTED", "INFO")]
    convention_notify.send(req, convention_id, deliveries, exclude=(req.user_id,))
    return _convention_out(convention_id)


# ------------------------------------------------------------------- request-modification
def _modification_attempt(req, convention_id, reason):
    item = _load_convention(convention_id)
    _authorize_signatory(req, item)
    state, frozen = item.get("state"), item.get("frozenHash")
    if not frozen or state not in REOPENABLE_STATES:
        raise _invalid_state(item, "The document is not frozen. Edit the fields directly")
    approved = state == "APPROVED"
    now = now_iso()
    removes = ["#fh", "#fa"] + (["#fs", "#fk"] if approved else [])
    update = _state_update(
        item, "DRAFT", now, ["#s = :draft", "#sig = :empty"], removes,
        _names("#s", "#sig", "#fh", "#fa", *(("#fs", "#fk") if approved else ())),
        {":cur": state, ":draft": "DRAFT", ":empty": []}, "attribute_exists(#fh) AND #s = :cur")
    # approvedAt and noSupervisorEtab leave the sparse indexes through index_attributes("DRAFT").
    attrs = {"oldHash": frozen}
    if reason:
        attrs["reason"] = reason
    event = _event_item(convention_id, "MODIFIED", req.user_id, req.role, fromState=state,
                        toState="DRAFT", **attrs)
    items = [update]
    if approved:
        # The convention is no longer approved, so the student leaves the journal reminders
        # (internsByLastJournal is keyed on stageEtab). lastJournal is kept: a re-approval does not
        # reset it (if_not_exists). Supervisions is NOT touched: a supervision already ASSIGNED or
        # ACCEPTED stays, the teacher keeps the student while the convention is reopened, and the
        # next approval does not put the convention back in the noSupervisor queue because
        # _has_supervisor finds it. The journals and reports already written stay too.
        items.append({"Update": {
            "TableName": table_name("users"), "Key": {"userId": _ser(item["studentId"])},
            "UpdateExpression": "REMOVE #se", "ConditionExpression": "attribute_exists(#uid)",
            "ExpressionAttributeNames": {"#se": "stageEtab", "#uid": "userId"},
        }})
    items.append(_event_put(event))
    client().transact_write_items(TransactItems=items)
    return item


@router.route("POST /v1/conventions/{id}/request-modification", roles=("ETU", "ENT"))
def request_modification(req):
    """Reopen a frozen or approved convention: DRAFT, signatures cleared, frozenHash removed (and
    approvedAt, finalSha256 and noSupervisorEtab when it was APPROVED). Body: { reason? }."""
    convention_id = _path(req, "id")
    reason = _reason(req.json_body(), required=False)
    item = _retrying(req, "request_modification", convention_id,
                     lambda: _modification_attempt(req, convention_id, reason))
    req.log.info("convention_reopened", conventionId=convention_id, role=req.role,
                 fromState=item["state"])
    other = item["companyId"] if req.role == "ETU" else item["studentId"]
    deliveries = [(other, "CONVENTION_MODIFIED", "INFO")]
    deliveries += [(r, "CONVENTION_MODIFIED", "WARNING")
                   for r in _responsables(req, item["etab"]) or []]
    convention_notify.send(req, convention_id, deliveries, exclude=(req.user_id,))
    return _convention_out(convention_id)


# ----------------------------------------------------------------------------------- correct
def _correction_body(body):
    """Shape and values of { staticValues?, articles? }: 400 VALIDATION_ERROR, details.fields object."""
    extra = sorted(set(body) - {"staticValues", "articles"})
    if extra:
        raise _invalid("Unknown fields", {k: "Champ inconnu" for k in extra})
    static, articles = body.get("staticValues"), body.get("articles")
    if static is None and articles is None:
        raise _invalid("Invalid input", {"staticValues": "staticValues ou articles obligatoire"})
    errors = {}
    if static is not None:
        if not isinstance(static, dict) or not static:
            errors["staticValues"] = "Objet non vide attendu"
        else:
            for key, value in static.items():
                message = convention_doc.validate_static_value(value)
                if message:
                    errors[f"staticValues.{key}"] = message
    if articles is not None:
        errors.update(convention_doc.validate_articles(articles))
    if errors:
        raise _invalid("Invalid input", errors)
    return ({k: convention_doc.norm(v) for k, v in static.items()} if static is not None else None,
            articles)


def _correct_attempt(req, convention_id, static, articles):
    """Order: 400 (body), 403 (not the responsable of the institution), 400 unknown key, 403
    FIELD_NOT_ALLOWED (a key that is not STATIC), 409 INVALID_STATE (not DRAFT)."""
    item = _load_convention(convention_id)
    _authorize_signatory(req, item)
    snapshot, values = _snapshot_and_values(item)
    fields = {f["key"]: f for f in convention_doc.iter_fields(snapshot)}
    unknown = sorted(k for k in (static or {}) if k not in fields)
    if unknown:
        raise _invalid("Unknown fields", {f"staticValues.{k}": "Champ inconnu" for k in unknown})
    denied = sorted(k for k in (static or {}) if fields[k].get("source") != "STATIC")
    if denied:
        raise Forbidden("Only STATIC fields can be corrected", code="FIELD_NOT_ALLOWED",
                        details={"keys": denied})
    if item.get("state") != "DRAFT":
        raise _invalid_state(item, "The convention is not in DRAFT")
    corrected = copy.deepcopy(snapshot)
    for field in convention_doc.iter_fields(corrected):  # the party values are never touched
        if field.get("source") == "STATIC" and field["key"] in (static or {}):
            field["value"] = static[field["key"]]
    if articles is not None:
        corrected["articles"] = copy.deepcopy(articles)
    if len(json.dumps(corrected, ensure_ascii=False).encode("utf-8")) > convention_doc.MAX_TEMPLATE_BYTES:
        raise _invalid("Invalid input", {"template": "Modèle trop volumineux (100 Ko maximum)"})
    old_hash, new_hash = item.get("documentHash"), convention_doc.hash_convention(corrected, values)
    if new_hash == old_hash:  # a correction that changes nothing writes nothing
        return item, False
    update = {"Update": {
        "TableName": table_name("conventions"),
        "Key": {"conventionId": _ser(convention_id)},
        "UpdateExpression": "SET #ts = :snapshot, #dh = :new",
        "ConditionExpression": "#s = :draft AND #dh = :old",
        "ExpressionAttributeNames": _names("#ts", "#dh", "#s"),
        "ExpressionAttributeValues": _to_dynamo(
            {":snapshot": corrected, ":new": new_hash, ":old": old_hash, ":draft": "DRAFT"}),
    }}
    event = _event_item(convention_id, "CORRECTED", req.user_id, req.role, fromState="DRAFT",
                        toState="DRAFT", oldHash=old_hash, newHash=new_hash)
    client().transact_write_items(TransactItems=[update, _event_put(event)])
    return item, True


@router.route("PUT /v1/conventions/{id}", roles=("RESP",))
def correct_convention(req):
    """RESP, DRAFT only: the STATIC fields and the articles of THIS convention's snapshot (the
    institution template is untouched), never a party value. Recomputes documentHash; the student and
    the company are notified (stepSince and the queues do not change: this is not a state change)."""
    convention_id = _path(req, "id")
    static, articles = _correction_body(req.json_body())
    item, changed = _retrying(req, "correct", convention_id,
                              lambda: _correct_attempt(req, convention_id, static, articles))
    if changed:
        req.log.info("convention_corrected", conventionId=convention_id,
                     staticCount=len(static or {}), articles=articles is not None)
        convention_notify.send(req, convention_id, [
            (item["studentId"], "CONVENTION_CORRECTED", "INFO"),
            (item["companyId"], "CONVENTION_CORRECTED", "INFO")], exclude=(req.user_id,))
    return _convention_out(convention_id)


# ------------------------------------------------------------------------------------ submit
def _submit_attempt(req, convention_id):
    item = _load_convention(convention_id)
    _authorize_signatory(req, item)
    if item.get("state") != "DRAFT":
        raise _invalid_state(item, "The convention is not in DRAFT")
    snapshot, values = _snapshot_and_values(item)
    missing = convention_doc.missing_required(snapshot, values)
    if missing:
        raise Conflict("Required fields are missing", code="DOCUMENT_INCOMPLETE",
                       details={"missing": missing})
    now = now_iso()
    # rejectionReason is removed: the circuit restarts and the reason stays in the REJECTED event
    update = _state_update(
        item, "SUBMITTED", now, ["#s = :sub"], ["#rr"], _names("#s", "#dh", "#c", "#cc", "#rr"),
        {":draft": "DRAFT", ":sub": "SUBMITTED", ":dh": item.get("documentHash"), ":true": True},
        "#s = :draft AND #dh = :dh AND #c.#cc = :true")
    event = _event_item(convention_id, "RESUBMITTED", req.user_id, req.role, fromState="DRAFT",
                        toState="SUBMITTED")
    client().transact_write_items(TransactItems=[update, _event_put(event)])
    return item


@router.route("POST /v1/conventions/{id}/submit", roles=("RESP",))
def resubmit_convention(req):
    """RESP, DRAFT only and only when complete: SUBMITTED, currentActorId = the student, stepSince now.
    The signature circuit restarts at the student."""
    convention_id = _path(req, "id")
    item = _retrying(req, "submit", convention_id, lambda: _submit_attempt(req, convention_id))
    req.log.info("convention_resubmitted", conventionId=convention_id)
    convention_notify.send(req, convention_id, [
        (item["studentId"], "CONVENTION_SIGNATURE_REQUIRED", "WARNING"),
        (item["companyId"], "CONVENTION_SIGNATURE_REQUIRED", "WARNING")], exclude=(req.user_id,))
    return _convention_out(convention_id)


# ------------------------------------------------------------------------------------ PDF
PDF_EXPIRES_IN = 300
PDF_CONTENT_TYPE = "application/pdf"


def _documents_bucket():
    bucket = os.environ.get("BUCKET_CONVENTIONS")
    if not bucket:
        raise RuntimeError("Missing env var BUCKET_CONVENTIONS")
    return bucket


def _public_app_url():
    return os.environ.get("PUBLIC_APP_URL") or "http://localhost:5173"


def _pdf_target(req, item):
    """(kind, key) of the PDF of a convention. The hash is always RECOMPUTED from the snapshot and the
    values (never the stored one): the key then names the content that gets rendered.

    APPROVED: FINAL, `conventions/{id}/final-{finalSha256[:16]}.pdf`. finalSha256 is the canonical
    document hash (not a hash of the PDF bytes): a modification removes it and a re-approval after a
    change has another one, so a stale file is never served. If the stored values no longer give
    finalSha256 the convention was altered behind the API: no PDF is produced for it.
    Other states: PREVIEW, `previews/{id}/{documentHash[:16]}.pdf`, cached by hash.
    """
    snapshot, values = _snapshot_and_values(item)
    doc_hash = convention_doc.hash_convention(snapshot, values)
    convention_id = item["conventionId"]
    if item.get("state") != "APPROVED":
        return "PREVIEW", convention_pdf.preview_key(convention_id, doc_hash)
    final = item.get("finalSha256") or doc_hash
    if final != doc_hash:
        req.log.error("final_pdf_hash_mismatch", conventionId=convention_id)
        raise ApiError("The stored document does not match the signed version")
    return "FINAL", convention_pdf.final_key(convention_id, final)


def _object_exists(s3, bucket, key):
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as err:
        if err.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def _ensure_pdf(req, item):
    """Make sure the PDF of `item` is in S3 (head_object, render and put when it is not) and return
    (kind, key). The renderer and the packages it needs are only loaded here."""
    kind, key = _pdf_target(req, item)
    s3, bucket = s3_client(), _documents_bucket()
    if not _object_exists(s3, bucket, key):
        pdf = convention_pdf.render_convention_pdf(item, kind, _public_app_url())
        s3.put_object(Bucket=bucket, Key=key, Body=pdf, ContentType=PDF_CONTENT_TYPE)
        req.log.info("convention_pdf_generated", conventionId=item["conventionId"], kind=kind,
                     size=len(pdf))
    return kind, key


def _generate_final_pdf(req, convention_id):
    """After the approval transaction: best effort. A failure is logged and changes nothing (the
    approval stands; getConventionPdfUrl generates the file when it is first asked for)."""
    try:
        item = _load_convention(convention_id)
        if item.get("state") == "APPROVED":
            _ensure_pdf(req, item)
    except Exception as err:
        req.log.error("final_pdf_failed", conventionId=convention_id, error=type(err).__name__)


@router.route("GET /v1/conventions/{id}/pdf-url", roles=("ETU", "ENT", "RESP"))
def get_pdf_url(req):
    """The three signatories of THIS convention: 404 unknown id, 403 anybody else. FINAL once APPROVED,
    otherwise a watermarked PREVIEW. Presigned GET, 300 s, shown inline."""
    item = _load_convention(_path(req, "id"))
    _authorize_signatory(req, item)
    kind, key = _ensure_pdf(req, item)
    url = s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": _documents_bucket(), "Key": key,
                "ResponseContentType": PDF_CONTENT_TYPE,
                "ResponseContentDisposition": f'inline; filename="{convention_pdf.file_name(item)}"'},
        ExpiresIn=PDF_EXPIRES_IN)
    return {"url": url, "expiresIn": PDF_EXPIRES_IN, "kind": kind}


handler = router.handle

"""conventions Lambda (docs/schema.md 3, 4.4, 4.5, 4.12, 5, 6 and 11).

Implemented here: list and get conventions, `PUT /fields`, the structured template (GET, PUT) and the
deadline settings (GET, PUT). The other operations of the contract (sign, reject, submit,
request-modification, correct, pdf-url) are routes that answer 501 NOT_IMPLEMENTED until their code
exists: replace the stub of a route by its implementation, the Router entry stays the same. The
helpers they need are ready: `_load_convention`, `_authorize_signatory`, `_to_dynamo`,
`_cancel_codes`, `_event_item`, `convention_doc.hash_convention` and `convention_doc.missing_required`.

Field values never leave this Lambda except in getConvention and updateConventionFields (both only
for the three signatories) and are never logged: logs carry counts, events carry counts.
"""
import base64
import datetime
import json
import re

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import convention_doc
from common.convention_store import current_template
from common.db import client, now_iso, now_iso_ms, table, table_name
from common.errors import BadRequest, Conflict, Forbidden, NotFound, NotImplementedOperation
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


def _event_item(convention_id, type_, actor_id, actor_role, **attrs):
    """A ConventionEvents item (schema 4.5): sk = `{timestamp with milliseconds}#{type}`.
    Never put a field value in `attrs`."""
    return {"conventionId": convention_id, "sk": f"{now_iso_ms()}#{type_}", "type": type_,
            "actorId": actor_id, "actorRole": actor_role, **attrs}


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


# ------------------------------------------- not implemented yet (501, routes exist)
def _not_implemented(operation, what):
    def stub(req):
        raise NotImplementedOperation(f"{what} is not implemented yet",
                                      details={"operation": operation})
    return stub


for _key, _roles, _operation, _what in (
        ("POST /v1/conventions/{id}/sign", ("ETU", "ENT", "RESP"), "signConvention",
         "Signing a convention"),
        ("POST /v1/conventions/{id}/reject", ("ENT", "RESP"), "rejectConvention",
         "Rejecting a convention"),
        ("POST /v1/conventions/{id}/submit", ("RESP",), "resubmitConvention",
         "Resubmitting a convention"),
        ("POST /v1/conventions/{id}/request-modification", ("ETU", "ENT"),
         "requestConventionModification", "Requesting a modification"),
        ("PUT /v1/conventions/{id}", ("RESP",), "correctConvention", "Correcting a convention"),
        ("GET /v1/conventions/{id}/pdf-url", ("ETU", "ENT", "RESP"), "getConventionPdfUrl",
         "The convention PDF")):
    router.route(_key, roles=_roles)(_not_implemented(_operation, _what))


handler = router.handle

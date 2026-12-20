"""applications Lambda: apply (with the snapshot fields), lists, status changes (including the Confirm
transaction that creates the convention), company summary, candidate CV link and candidate profile
(docs/schema.md 4.3, 5, 6 and 12.2)."""
import base64
import json

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import application_notify, convention_doc
from common.convention_store import current_template
from common.cv import CV_EXPIRES_IN, presigned_cv_url
from common.db import batch_get, client, new_id, now_iso, now_iso_ms, table, table_name
from common.enums import ACTIVE_APPLICATION_STATUS, MAX_ACTIVE_APPLICATIONS
from common.errors import BadRequest, Conflict, Forbidden, NotFound
from common.notify import create_notification
from common.response import Router
from common.users import cv_info, plain, public_links
from common.validate import as_enum

router = Router()

DEFAULT_LIMIT, MAX_LIMIT = 20, 100
APPLICATION_FIELDS = (
    "studentId", "offerId", "companyId", "status",
    "offerTitle", "companyName", "studentName", "specialty", "skills", "gouvernorat", "etab",
    "cvAvailable", "createdAt", "updatedAt", "viewedAt",
)
PROFILE_ENDED_STATUS = ("REJECTED", "DECLINED", "WITHDRAWN")
TO_PROCESS_STATUS = ("PENDING", "VIEWED")
ACTIONS = ("in_progress", "accept", "reject", "confirm", "decline", "withdraw")
# action -> (role allowed, statuses it may start from, resulting status)
TRANSITIONS = {
    "in_progress": ("ENT", ("VIEWED",), "IN_PROGRESS"),
    "accept": ("ENT", ("PENDING", "VIEWED", "IN_PROGRESS"), "ACCEPTED"),
    "reject": ("ENT", ACTIVE_APPLICATION_STATUS, "REJECTED"),
    "decline": ("ETU", ("ACCEPTED",), "DECLINED"),
    "withdraw": ("ETU", ACTIVE_APPLICATION_STATUS, "WITHDRAWN"),
}
LEAVING_ACTIVE = ("REJECTED", "DECLINED", "WITHDRAWN")
_SER = TypeSerializer()


# ------------------------------------------------------------------ helpers
def _ser(value):
    return _SER.serialize(value)


def _to_dynamo(d):
    return {k: _ser(v) for k, v in d.items()}


def public_application(item):
    """Only the openapi Application fields (never an e-mail or a phone: they are not stored)."""
    out = {k: plain(item[k]) for k in APPLICATION_FIELDS if k in item}
    out["skills"] = out.get("skills", [])  # DynamoDB cannot store an empty set
    out["cvAvailable"] = bool(item.get("cvAvailable", False))  # legacy items
    return out


def _path(req, name):
    value = req.path_params.get(name)
    if not value:
        raise BadRequest(f"{name} is required", details={"field": name})
    return value


def _app_key(student_id, offer_id):
    return {"studentId": student_id, "offerId": offer_id}


def _get_offer(offer_id):
    item = table("offers").get_item(Key={"offerId": offer_id}, ConsistentRead=True).get("Item")
    if not item:
        raise NotFound("Offer not found", details={"reason": "OFFER_NOT_FOUND"})
    return item


def _get_application(student_id, offer_id):
    item = table("applications").get_item(
        Key=_app_key(student_id, offer_id), ConsistentRead=True).get("Item")
    if not item:
        raise NotFound("Application not found", details={"reason": "APPLICATION_NOT_FOUND"})
    return item


def _get_user(user_id, message="User not found"):
    item = table("users").get_item(Key={"userId": user_id}, ConsistentRead=True).get("Item")
    if not item:
        raise NotFound(message)
    return item


def _company_name_snapshot(offer):
    """Offers.companyName; a legacy offer without it falls back to the company's Users item."""
    name = offer.get("companyName")
    if name:
        return name
    company = table("users").get_item(
        Key={"userId": offer["companyId"]}, ConsistentRead=True).get("Item") or {}
    return company.get("companyName")


def _student_snapshot(student):
    """Snapshot fields copied from the student's Users item. Never the e-mail or a phone."""
    out = {}
    name = f"{student.get('firstName', '')} {student.get('lastName', '')}".strip()
    if name:
        out["studentName"] = name
    for field in ("specialty", "gouvernorat", "etab"):
        if student.get(field):
            out[field] = student[field]
    if student.get("skills"):  # an empty set cannot be stored
        out["skills"] = set(student["skills"])
    out["cvAvailable"] = bool(student.get("cvUploadedAt"))
    return out


def _cancel_codes(err):
    return [r.get("Code") for r in err.response.get("CancellationReasons") or []]


def _is(err, code):
    return err.response["Error"]["Code"] == code


def _encode_cursor(key):
    return base64.urlsafe_b64encode(json.dumps(key, separators=(",", ":")).encode()).decode()


def _page_params(req):
    limit = DEFAULT_LIMIT
    raw = req.query.get("limit")
    if raw is not None:
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            raise BadRequest("limit must be an integer", details={"field": "limit"})
        if not 1 <= limit <= MAX_LIMIT:
            raise BadRequest(f"limit must be between 1 and {MAX_LIMIT}",
                             details={"field": "limit"})
    start = None
    cursor = req.query.get("cursor")
    if cursor:
        try:
            start = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        except Exception:
            raise BadRequest("cursor is not valid", details={"field": "cursor"})
    return limit, start


def _query_page(req, key_name, key_value, index=None):
    """One page of Applications for a partition. Returns (items, nextCursor)."""
    limit, start = _page_params(req)
    kwargs = {"KeyConditionExpression": Key(key_name).eq(key_value), "Limit": limit}
    if index:
        kwargs["IndexName"] = index  # GSIs do not support ConsistentRead
    else:
        kwargs["ConsistentRead"] = True
    if start is not None:
        valid = (isinstance(start, dict) and set(start) == {"studentId", "offerId"}
                 and start.get(key_name) == key_value
                 and all(isinstance(v, str) for v in start.values()))
        if not valid:  # a forged cursor must not read another partition
            raise BadRequest("cursor is not valid", details={"field": "cursor"})
        kwargs["ExclusiveStartKey"] = start
    res = table("applications").query(**kwargs)
    last = res.get("LastEvaluatedKey")
    return res.get("Items", []), (_encode_cursor(last) if last else None)


def _mark_viewed(item):
    """PENDING -> VIEWED on first company read. Returns the fresh item."""
    now = now_iso()
    key = _app_key(item["studentId"], item["offerId"])
    try:
        res = table("applications").update_item(
            Key=key,
            UpdateExpression="SET #s = :viewed, #va = :now, #u = :now",
            ConditionExpression="#s = :pending",
            ExpressionAttributeNames={"#s": "status", "#va": "viewedAt", "#u": "updatedAt"},
            ExpressionAttributeValues={":viewed": "VIEWED", ":pending": "PENDING", ":now": now},
            ReturnValues="ALL_NEW",
        )
        return res["Attributes"]
    except ClientError as err:
        if _is(err, "ConditionalCheckFailedException"):  # status moved meanwhile
            return table("applications").get_item(Key=key, ConsistentRead=True).get("Item") or item
        raise


def _invalid_transition(current, action, target):
    return Conflict(f"Cannot {action} an application in status {current}",
                    code="INVALID_TRANSITION",
                    details={"from": current, "action": action, "to": target})


# ------------------------------------------------------------------- apply
@router.route("POST /v1/offers/{id}/applications", roles=("ETU",))
def apply_to_offer(req):
    offer_id = _path(req, "id")
    offer = _get_offer(offer_id)
    if offer.get("status") != "OPEN":
        raise Conflict("Offer is not open", code="OFFER_NOT_OPEN")
    student = _get_user(req.user_id)  # read just before the transaction (snapshot source)

    now = now_iso()
    item = {
        "studentId": req.user_id,
        "offerId": offer_id,
        "companyId": offer["companyId"],
        "status": "PENDING",
        **_student_snapshot(student),
        "createdAt": now,
        "updatedAt": now,
    }
    if offer.get("title"):
        item["offerTitle"] = offer["title"]
    company_name = _company_name_snapshot(offer)
    if company_name:
        item["companyName"] = company_name
    try:
        client().transact_write_items(TransactItems=[
            {"Update": {
                "TableName": table_name("users"),
                "Key": {"userId": _ser(req.user_id)},
                "UpdateExpression": "SET #ac = #ac + :one",
                "ConditionExpression": "#ac < :max",
                "ExpressionAttributeNames": {"#ac": "activeCount"},
                "ExpressionAttributeValues": {
                    ":one": _ser(1), ":max": _ser(MAX_ACTIVE_APPLICATIONS)},
            }},
            {"Put": {
                "TableName": table_name("applications"),
                "Item": _to_dynamo(item),
                "ConditionExpression": "attribute_not_exists(#sid)",
                "ExpressionAttributeNames": {"#sid": "studentId"},
            }},
        ])
    except ClientError as err:
        if not _is(err, "TransactionCanceledException"):
            raise
        codes = _cancel_codes(err)
        failed = "ConditionalCheckFailed"
        if len(codes) >= 2:
            users_failed, app_failed = codes[0] == failed, codes[1] == failed
        else:  # no reasons reported: find out whether the application exists
            exists = table("applications").get_item(
                Key=_app_key(req.user_id, offer_id), ConsistentRead=True).get("Item")
            users_failed, app_failed = not exists, bool(exists)
        if app_failed:
            raise Conflict("Already applied to this offer", code="ALREADY_APPLIED")
        if users_failed:
            raise Conflict(f"Maximum of {MAX_ACTIVE_APPLICATIONS} active applications reached",
                           code="APPLICATION_LIMIT")
        raise

    req.log.info("application_created", studentId=req.user_id, offerId=offer_id)
    application_notify.send(req, offer_id, req.user_id, offer["companyId"], "APPLICATION_RECEIVED")
    return 201, public_application(item)


# -------------------------------------------------------------------- lists
@router.route("GET /v1/students/me/applications", roles=("ETU",))
def list_my_applications(req):
    items, cursor = _query_page(req, "studentId", req.user_id)
    return {"items": [public_application(i) for i in items], "nextCursor": cursor}


@router.route("GET /v1/offers/{id}/applications", roles=("ENT",))
def list_offer_applications(req):
    offer_id = _path(req, "id")
    offer = _get_offer(offer_id)
    if offer.get("companyId") != req.user_id:
        raise Forbidden("This offer belongs to another company")
    items, cursor = _query_page(req, "offerId", offer_id, index="byOffer")
    items = [_mark_viewed(i) if i.get("status") == "PENDING" else i for i in items]
    return {"items": [public_application(i) for i in items], "nextCursor": cursor}


# ------------------------------------------------------------------ summary
@router.route("GET /v1/applications/summary", roles=("ENT",))
def application_summary(req):
    """Read-only counters: no Scan, no stored counter, no VIEWED update.

    Offers.byCompany (all pages), then ONE Applications.byOffer Query per offer with Select COUNT and
    a filter on PENDING / VIEWED: Count = toProcess, ScannedCount = total (summed over the pages).
    """
    offers = table("offers")
    kwargs = {"IndexName": "byCompany", "KeyConditionExpression": Key("companyId").eq(req.user_id),
              "ProjectionExpression": "offerId", "ScanIndexForward": False}
    offer_ids = []
    while True:
        res = offers.query(**kwargs)
        offer_ids.extend(i["offerId"] for i in res.get("Items", []))
        if not res.get("LastEvaluatedKey"):
            break
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]

    values = {f":p{i}": s for i, s in enumerate(TO_PROCESS_STATUS)}
    per_offer, to_process_total = [], 0
    for offer_id in offer_ids:
        total = to_process = 0
        count_kwargs = {
            "IndexName": "byOffer", "Select": "COUNT",
            "KeyConditionExpression": Key("offerId").eq(offer_id),
            "FilterExpression": f"#s IN ({', '.join(values)})",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": values,
        }
        while True:
            res = table("applications").query(**count_kwargs)
            to_process += res.get("Count", 0)
            total += res.get("ScannedCount", 0)
            if not res.get("LastEvaluatedKey"):
                break
            count_kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]
        per_offer.append({"offerId": offer_id, "total": total, "toProcess": to_process})
        to_process_total += to_process
    return {"toProcessTotal": to_process_total, "perOffer": per_offer}


# ------------------------------------------------------------- candidate CV
@router.route("GET /v1/applications/{offerId}/{studentId}/cv-url", roles=("ENT",))
def application_cv_url(req):
    """Checks in order: offer exists and is the caller's, the student applied, the student has a CV
    (read live from Users.cvUploadedAt). Any application status gives access (schema.md point 17)."""
    offer_id, student_id = _path(req, "offerId"), _path(req, "studentId")
    offer = _get_offer(offer_id)
    if offer.get("companyId") != req.user_id:
        raise Forbidden("This offer belongs to another company")
    _get_application(student_id, offer_id)
    student = table("users").get_item(Key={"userId": student_id}, ConsistentRead=True).get("Item")
    if not student or not student.get("cvUploadedAt"):
        raise NotFound("The candidate has no CV", code="CV_NOT_FOUND",
                       details={"reason": "CV_NOT_FOUND"})
    return {"url": presigned_cv_url(student_id), "expiresIn": CV_EXPIRES_IN}


# -------------------------------------------------------- candidate profile
@router.route("GET /v1/applications/{offerId}/{studentId}/profile", roles=("ENT",))
def candidate_profile(req):
    """GetItem Applications, GetItem Users, GetItem Reference (ETAB). No write of any kind.

    The response is built from an explicit allow-list: the Users item is never copied or filtered.
    """
    offer_id, student_id = _path(req, "offerId"), _path(req, "studentId")
    app = _get_application(student_id, offer_id)
    if app.get("companyId") != req.user_id:
        raise Forbidden("This application belongs to another company")
    status = app.get("status")
    if status in PROFILE_ENDED_STATUS:
        raise Forbidden("Profile access ended with this application",
                        code="PROFILE_ACCESS_ENDED", details={"status": status})
    student = table("users").get_item(Key={"userId": student_id}, ConsistentRead=True).get("Item")
    if not student:
        raise NotFound("Student not found", details={"reason": "STUDENT_NOT_FOUND"})

    out = {
        "studentId": student_id,
        "firstName": student.get("firstName", ""),
        "lastName": student.get("lastName", ""),
        "etab": student.get("etab", ""),
    }
    if student.get("etab"):
        etab = table("reference").get_item(
            Key={"type": "ETAB", "id": student["etab"]}, ConsistentRead=True).get("Item")
        if etab and etab.get("name"):
            out["institutionName"] = etab["name"]
    for field in ("department", "specialty", "gouvernorat"):
        if student.get(field):
            out[field] = student[field]
    out["skills"] = sorted(student.get("skills") or [])
    out["bio"] = student.get("bio") or ""
    out["links"] = public_links(student)
    out["cv"] = cv_info(student)
    out["application"] = {"status": status, "createdAt": app.get("createdAt")}
    return out


# ------------------------------------------------------------------ confirm
def _active_values():
    return {f":a{i}": s for i, s in enumerate(ACTIVE_APPLICATION_STATUS)}


def _display_names(student, etab):
    """Names (not codes) of the institution, department and specialty, from Reference."""
    dept, spec = student.get("department"), student.get("specialty")
    keys = [{"type": "ETAB", "id": etab}]
    if dept:
        keys.append({"type": "DEPARTMENT", "id": f"{etab}#{dept}"})
        if spec:
            keys.append({"type": "SPECIALTY", "id": f"{etab}#{dept}#{spec}"})
    found = {(i["type"], i["id"]): i.get("name", "") for i in batch_get("reference", keys)}
    return {"institutionName": found.get(("ETAB", etab), ""),
            "departmentName": found.get(("DEPARTMENT", f"{etab}#{dept}"), ""),
            "specialtyName": found.get(("SPECIALTY", f"{etab}#{dept}#{spec}"), "")}


def _other_active_applications(student_id, offer_id):
    """The student's other active applications (at most 4: the cap is 5 including the accepted one)."""
    values = _active_values()
    kwargs = {"KeyConditionExpression": Key("studentId").eq(student_id),
              "FilterExpression": f"#s IN ({', '.join(values)})",
              "ExpressionAttributeNames": {"#s": "status"},
              "ExpressionAttributeValues": values, "ConsistentRead": True}
    found = []
    while True:
        res = table("applications").query(**kwargs)
        found.extend(i for i in res.get("Items", []) if i["offerId"] != offer_id)
        if not res.get("LastEvaluatedKey"):
            return found
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]


def _read_for_confirm(student_id, offer_id):
    """Everything the Confirm transaction needs, read just before it (schema 5, Confirm)."""
    app = _get_application(student_id, offer_id)
    if app["status"] != "ACCEPTED":
        raise Conflict("Only an accepted application can be confirmed", code="INVALID_STATE",
                       details={"state": app["status"]})
    student = _get_user(student_id)
    if student.get("conventionId"):
        raise Conflict("The student already has a convention", code="INVALID_STATE",
                       details={"state": app["status"], "reason": "CONVENTION_EXISTS"})
    etab = student.get("etab")
    snapshot = current_template(etab)
    if snapshot is None:
        raise Conflict("The institution has no convention template", code="TEMPLATE_NOT_FOUND")
    offer = _get_offer(offer_id)
    company = table("users").get_item(
        Key={"userId": app["companyId"]}, ConsistentRead=True).get("Item") or {}
    others = _other_active_applications(student_id, offer_id)
    if len(others) > MAX_ACTIVE_APPLICATIONS - 1:  # keeps the transaction at 8 items at most
        raise Conflict("Active application counter is out of sync", code="COUNTER_OUT_OF_SYNC")
    return {"app": app, "student": student, "etab": etab, "snapshot": snapshot, "offer": offer,
            "company": company, "others": others, **_display_names(student, etab)}


def _next_short_ref(etab, year):
    """PFE-{year}-{sequence zero-padded to 4 digits}: atomic ADD on the Reference COUNTER item.

    Reserved just BEFORE the Confirm transaction and outside it, so a transaction that fails or is
    retried leaves a gap in the sequence (and so does a convention that is never approved). That is
    accepted: a number is never reused, it is only skipped.
    """
    res = table("reference").update_item(
        Key={"type": "COUNTER", "id": f"{etab}#{year}"},
        UpdateExpression="ADD #q :one", ExpressionAttributeNames={"#q": "seq"},
        ExpressionAttributeValues={":one": 1}, ReturnValues="UPDATED_NEW")
    return f"PFE-{year}-{int(res['Attributes']['seq']):04d}"


def _confirm_transaction(data, convention_id, short_ref, now, event_ts):
    """Applications (CONFIRMED), up to 4 others (WITHDRAWN), Users, Conventions, ConventionEvents:
    8 items at most. Users.activeCount = the count read just before: a concurrent apply or leave
    makes the transaction fail."""
    app, student, snapshot = data["app"], data["student"], data["snapshot"]
    student_id, offer_id = app["studentId"], app["offerId"]
    ctx = {"student": student, "company": data["company"], "offer": data["offer"],
           "institutionName": data["institutionName"], "departmentName": data["departmentName"],
           "specialtyName": data["specialtyName"]}
    values = convention_doc.resolve_auto_values(snapshot, ctx)
    convention = {
        "conventionId": convention_id,
        "studentId": student_id, "companyId": app["companyId"], "offerId": offer_id,
        "etab": data["etab"],
        "studentName": app.get("studentName") or convention_doc.resolve_auto(
            "student.fullName", ctx),
        "companyName": app.get("companyName") or convention_doc.resolve_auto("company.name", ctx),
        "offerTitle": app.get("offerTitle") or convention_doc.resolve_auto("offer.title", ctx),
        "state": "SUBMITTED",
        "templateVersion": snapshot["version"],
        "templateSnapshot": snapshot,
        "values": values,
        "completion": convention_doc.compute_completion(snapshot, values),
        "documentHash": convention_doc.hash_convention(snapshot, values),
        "signatures": [],
        "shortRef": short_ref,
        "currentActorId": student_id,
        "stepSince": now,
        "createdAt": now,
    }
    event = {"conventionId": convention_id, "sk": f"{event_ts}#SUBMITTED", "type": "SUBMITTED",
             "actorId": student_id, "actorRole": "ETU", "toState": "SUBMITTED"}

    active = _active_values()
    items = [{"Update": {
        "TableName": table_name("applications"),
        "Key": _to_dynamo(_app_key(student_id, offer_id)),
        "UpdateExpression": "SET #s = :confirmed, #u = :now",
        "ConditionExpression": "#s = :accepted",
        "ExpressionAttributeNames": {"#s": "status", "#u": "updatedAt"},
        "ExpressionAttributeValues": _to_dynamo(
            {":confirmed": "CONFIRMED", ":accepted": "ACCEPTED", ":now": now}),
    }}]
    for other in data["others"]:
        items.append({"Update": {
            "TableName": table_name("applications"),
            "Key": _to_dynamo(_app_key(student_id, other["offerId"])),
            "UpdateExpression": "SET #s = :withdrawn, #u = :now",
            "ConditionExpression": f"#s IN ({', '.join(active)})",
            "ExpressionAttributeNames": {"#s": "status", "#u": "updatedAt"},
            "ExpressionAttributeValues": _to_dynamo(
                {":withdrawn": "WITHDRAWN", ":now": now, **active}),
        }})
    users_values = {":zero": 0, ":cid": convention_id}
    if "activeCount" in student:
        users_condition = "#ac = :n AND attribute_not_exists(#cid)"
        users_values[":n"] = int(student["activeCount"])
    else:
        users_condition = "attribute_not_exists(#ac) AND attribute_not_exists(#cid)"
    items.append({"Update": {
        "TableName": table_name("users"),
        "Key": {"userId": _ser(student_id)},
        "UpdateExpression": "SET #ac = :zero, #cid = :cid REMOVE #ss",
        "ConditionExpression": users_condition,
        "ExpressionAttributeNames": {"#ac": "activeCount", "#cid": "conventionId",
                                     "#ss": "sansStageEtab"},
        "ExpressionAttributeValues": _to_dynamo(users_values),
    }})
    for logical, item in (("conventions", convention), ("conventionevents", event)):
        items.append({"Put": {
            "TableName": table_name(logical), "Item": _to_dynamo(item),
            "ConditionExpression": "attribute_not_exists(#cid)",
            "ExpressionAttributeNames": {"#cid": "conventionId"},
        }})
    client().transact_write_items(TransactItems=items)


def _confirm(req, offer_id, student_id):
    """ETU, own application, status ACCEPTED: the Confirm transaction of schema.md section 6.

    A failed condition (a concurrent apply, leave or confirm) re-reads everything and retries ONCE; a
    second failure is a 409. The retry of an application that is already CONFIRMED answers 409
    INVALID_STATE (the re-read finds it no longer ACCEPTED).
    """
    if student_id != req.user_id:
        raise Forbidden("Not your application")
    short_ref = None
    for attempt in (1, 2):
        data = _read_for_confirm(student_id, offer_id)
        now = now_iso()
        if short_ref is None:  # once: a retry reuses the number it already reserved
            short_ref = _next_short_ref(data["etab"], now[:4])
        convention_id = new_id()
        try:
            _confirm_transaction(data, convention_id, short_ref, now, now_iso_ms())
            break
        except ClientError as err:
            if not _is(err, "TransactionCanceledException"):
                raise
            codes = _cancel_codes(err)
            retryable = not codes or any(
                c in ("ConditionalCheckFailed", "TransactionConflict") for c in codes)
            if not retryable:
                raise
            req.log.warn("confirm_retry", attempt=attempt, studentId=student_id, offerId=offer_id)
            if attempt == 2:
                raise Conflict("The application changed while it was being confirmed, try again",
                               code="CONFLICT")
    req.log.info("convention_created", studentId=student_id, offerId=offer_id,
                 conventionId=convention_id, withdrawn=len(data["others"]))
    try:  # best effort: the convention exists, a lost notification must not undo it
        create_notification(
            data["app"]["companyId"], "CONVENTION_SIGNATURE_REQUIRED",
            "Convention de stage à compléter",
            "Une convention de stage vient d'être ouverte. Renseignez vos champs puis signez-la.",
            "CONVENTION", convention_id, level="WARNING")
    except Exception:
        req.log.warn("notification_failed", conventionId=convention_id)
    return public_application(_get_application(student_id, offer_id))


# ------------------------------------------------------------ status change
@router.route("PATCH /v1/applications/{offerId}/{studentId}", roles=("ETU", "ENT"))
def update_application_status(req):
    offer_id, student_id = _path(req, "offerId"), _path(req, "studentId")
    body = req.json_body()
    unknown = sorted(set(body) - {"action"})
    if unknown:
        raise BadRequest("Unknown fields", details={"unknown": unknown})
    action = as_enum(body.get("action"), "action", ACTIONS)

    if action == "confirm":
        if req.role != "ETU":
            raise Forbidden("Action not allowed for this role")
        return _confirm(req, offer_id, student_id)
    role, sources, target = TRANSITIONS[action]
    if req.role != role:
        raise Forbidden("Action not allowed for this role")

    if req.role == "ETU" and student_id != req.user_id:
        raise Forbidden("Not your application")
    app = _get_application(student_id, offer_id)
    if req.role == "ENT" and app.get("companyId") != req.user_id:
        raise Forbidden("This application belongs to another company")

    current = app["status"]
    if current not in sources:
        raise _invalid_transition(current, action, target)

    now = now_iso()
    names = {"#s": "status", "#u": "updatedAt"}
    src_values = {f":src{i}": s for i, s in enumerate(sources)}
    cond = f"#s IN ({', '.join(src_values)})"
    values = {":new": target, ":now": now, **src_values}
    update = "SET #s = :new, #u = :now"

    if target in LEAVING_ACTIVE:
        try:
            client().transact_write_items(TransactItems=[
                {"Update": {
                    "TableName": table_name("applications"),
                    "Key": _to_dynamo(_app_key(student_id, offer_id)),
                    "UpdateExpression": update,
                    "ConditionExpression": cond,
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": _to_dynamo(values),
                }},
                {"Update": {
                    "TableName": table_name("users"),
                    "Key": {"userId": _ser(student_id)},
                    "UpdateExpression": "SET #ac = #ac - :one",
                    "ConditionExpression": "#ac > :zero",
                    "ExpressionAttributeNames": {"#ac": "activeCount"},
                    "ExpressionAttributeValues": {":one": _ser(1), ":zero": _ser(0)},
                }},
            ])
        except ClientError as err:
            if not _is(err, "TransactionCanceledException"):
                raise
            codes = _cancel_codes(err)
            if (len(codes) >= 2 and codes[0] != "ConditionalCheckFailed"
                    and codes[1] == "ConditionalCheckFailed"):
                raise Conflict("Active application counter is out of sync",
                               code="COUNTER_OUT_OF_SYNC")
            raise _invalid_transition(current, action, target)
        updated = _get_application(student_id, offer_id)
    else:
        try:
            updated = table("applications").update_item(
                Key=_app_key(student_id, offer_id),
                UpdateExpression=update,
                ConditionExpression=cond,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except ClientError as err:
            if _is(err, "ConditionalCheckFailedException"):
                raise _invalid_transition(current, action, target)
            raise

    req.log.info("application_status", studentId=student_id, offerId=offer_id,
                 action=action, status=target)
    # the other party hears about it: company actions notify the student, student actions the company
    recipient = student_id if req.role == "ENT" else app.get("companyId")
    application_notify.send(req, offer_id, student_id, recipient, "APPLICATION_STATUS_CHANGED")
    return public_application(updated)


handler = router.handle

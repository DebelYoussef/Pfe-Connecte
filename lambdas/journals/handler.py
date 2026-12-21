"""Weekly journal routes with convention, supervision and company ownership checks."""
import base64
import binascii
import datetime
import json

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import domain_notify
from common.convention_state import SUPERVISED_STATUSES
from common.db import client, now_iso, table, table_name
from common.errors import BadRequest, Conflict, Forbidden, NotFound
from common.response import Router

router = Router()
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
JOURNAL_STATES = ("SUBMITTED", "VALIDATED", "CHANGES_REQUESTED")
_SER = TypeSerializer()


def _ser(value):
    return _SER.serialize(value)


def _to_dynamo(values):
    return {key: _ser(value) for key, value in values.items()}


def _path(req, name):
    value = req.path_params.get(name)
    if not value:
        raise BadRequest(f"{name} is required", details={"field": name})
    return value


def _reject_unknown(body, allowed):
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BadRequest("Unknown fields", details={"unknown": unknown})


def _validate_week(week):
    if (not isinstance(week, str) or len(week) != 8 or week[4:6] != "-W"
            or not week[:4].isdigit() or not week[6:].isdigit()):
        raise BadRequest("week must be an ISO week", details={"field": "week"})
    year, number = int(week[:4]), int(week[6:])
    if not 1 <= number <= 53:
        raise BadRequest("week must be an ISO week", details={"field": "week"})
    try:
        datetime.date.fromisocalendar(year, number, 1)
    except ValueError:
        raise BadRequest("week must be an ISO week", details={"field": "week"})


def _get_student(student_id):
    student = table("users").get_item(
        Key={"userId": student_id},
        ProjectionExpression="#uid,#role,#cid",
        ExpressionAttributeNames={
            "#uid": "userId", "#role": "role", "#cid": "conventionId",
        },
        ConsistentRead=True).get("Item")
    if not student or student.get("role") != "ETU":
        raise NotFound("Student not found")
    return student


def _get_convention(convention_id):
    if not convention_id:
        return None
    return table("conventions").get_item(
        Key={"conventionId": convention_id},
        ProjectionExpression="#cid,#sid,#company,#state",
        ExpressionAttributeNames={
            "#cid": "conventionId", "#sid": "studentId",
            "#company": "companyId", "#state": "state",
        },
        ConsistentRead=True).get("Item")


def _require_company_owner(req, student_id):
    student = _get_student(student_id)
    convention = _get_convention(student.get("conventionId"))
    if (not convention or convention.get("studentId") != student_id
            or convention.get("companyId") != req.user_id):
        raise Forbidden("The student does not belong to your company")
    return student, convention


def _require_supervisor(req, student_id):
    _get_student(student_id)
    supervision = table("supervisions").get_item(
        Key={"studentId": student_id}, ConsistentRead=True).get("Item")
    if (not supervision or supervision.get("teacherId") != req.user_id
            or supervision.get("status") not in SUPERVISED_STATUSES):
        raise Forbidden("The student is not supervised by you")


def _require_journal_access(req, student_id):
    if req.role == "ETU":
        if student_id != req.user_id:
            raise Forbidden("Students can only access their own journals")
        _get_student(student_id)
    elif req.role == "ENS":
        _require_supervisor(req, student_id)
    elif req.role == "ENT":
        _require_company_owner(req, student_id)


def _page_params(req, expected_cursor_keys, student_id):
    raw_limit = req.query.get("limit")
    try:
        limit = DEFAULT_LIMIT if raw_limit in (None, "") else int(raw_limit)
    except (TypeError, ValueError):
        raise BadRequest("limit must be an integer", details={"field": "limit"})
    if not 1 <= limit <= MAX_LIMIT:
        raise BadRequest(f"limit must be between 1 and {MAX_LIMIT}",
                         details={"field": "limit"})

    cursor = req.query.get("cursor")
    if not cursor:
        return limit, None
    try:
        start = json.loads(base64.urlsafe_b64decode(
            cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, TypeError, binascii.Error):
        raise BadRequest("cursor is not valid", details={"field": "cursor"})
    if (not isinstance(start, dict) or set(start) != expected_cursor_keys
            or start.get("studentId") != student_id
            or not all(isinstance(value, str) for value in start.values())):
        raise BadRequest("cursor is not valid", details={"field": "cursor"})
    return limit, start


def _encode_cursor(key):
    return base64.urlsafe_b64encode(
        json.dumps(key, separators=(",", ":")).encode()).decode()


def _journal_key(student_id, week):
    return {"studentId": student_id, "week": week}


def _get_journal(student_id, week):
    return table("journals").get_item(
        Key=_journal_key(student_id, week), ConsistentRead=True).get("Item")


def _journal_state(item):
    if item.get("state") in JOURNAL_STATES:
        return item["state"]
    return "VALIDATED" if item.get("validated") else "SUBMITTED"


def public_journal(item):
    state = _journal_state(item)
    fields = (
        "studentId", "week", "content", "submittedAt", "validatedBy", "validatedAt",
        "comment", "changeRequest",
    )
    result = {key: item[key] for key in fields if key in item}
    result.update({
        "state": state,
        "validated": state == "VALIDATED",
        "changeHistory": item.get("changeHistory") or [],
    })
    return result


def _approved_convention(req, student_id):
    student = _get_student(student_id)
    convention = _get_convention(student.get("conventionId"))
    if (not convention or convention.get("studentId") != student_id
            or convention.get("state") != "APPROVED"):
        raise Conflict("An approved convention is required to save a journal")
    return student, convention


def _journal_write_with_convention(student_id, convention, journal_write,
                                   notification_event=None):
    convention_id = convention["conventionId"]
    now = journal_write["now"]
    tx = [
        {"ConditionCheck": {
            "TableName": table_name("conventions"),
            "Key": {"conventionId": _ser(convention_id)},
            "ConditionExpression": "#s = :approved AND studentId = :student",
            "ExpressionAttributeNames": {"#s": "state"},
            "ExpressionAttributeValues": _to_dynamo(
                {":approved": "APPROVED", ":student": student_id}),
        }},
        journal_write["write"],
        {"Update": {
            "TableName": table_name("users"),
            "Key": {"userId": _ser(student_id)},
            "UpdateExpression": "SET #lj = :now",
            "ConditionExpression": "attribute_exists(userId) AND conventionId = :cid",
            "ExpressionAttributeNames": {"#lj": "lastJournal"},
            "ExpressionAttributeValues": _to_dynamo({":now": now, ":cid": convention_id}),
        }},
    ]
    notification_put = domain_notify.outbox_put(notification_event)
    if notification_put:
        tx.append(notification_put)
    try:
        client().transact_write_items(TransactItems=tx)
    except ClientError as err:
        code = err.response["Error"]["Code"]
        if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            current_convention = _get_convention(convention_id)
            if not current_convention or current_convention.get("state") != "APPROVED":
                raise Conflict("The internship convention is not approved")
            current_journal = _get_journal(student_id, journal_write["week"])
            if current_journal and _journal_state(current_journal) == "VALIDATED":
                raise Conflict("A validated journal cannot be modified",
                               code="JOURNAL_VALIDATED")
            raise Conflict("The journal or convention changed")
        raise
    return _get_journal(student_id, journal_write["week"])


def _legacy_submitted_condition():
    return ("attribute_not_exists(#s) AND "
            "(attribute_not_exists(#v) OR #v = :false)")


def _conditional_journal_conflict(student_id, week, err, message, code):
    if err.response["Error"]["Code"] not in (
            "ConditionalCheckFailedException", "TransactionCanceledException"):
        raise err
    current = _get_journal(student_id, week)
    if not current or _journal_state(current) != "SUBMITTED":
        raise Conflict(message, code=code)
    raise Conflict("The journal changed")


@router.route("PUT /v1/journals/{week}", roles=("ETU",))
def put_journal_entry(req):
    week = _path(req, "week")
    _validate_week(week)
    body = req.json_body()
    _reject_unknown(body, {"content"})
    content = body.get("content")
    if not isinstance(content, str) or not 1 <= len(content) <= 5000:
        raise BadRequest("content must be a string of 1-5000 characters",
                         details={"field": "content"})

    student_id = req.user_id
    student, convention = _approved_convention(req, student_id)
    now = now_iso()
    current = _get_journal(student_id, week)
    old_state = _journal_state(current) if current else None
    if old_state == "VALIDATED":
        raise Conflict("A validated journal cannot be modified", code="JOURNAL_VALIDATED")

    values = {":content": content, ":now": now, ":submitted": "SUBMITTED",
              ":false": False, ":empty": []}
    names = {
        "#s": "state", "#v": "validated",
        "#content": "content", "#submittedAt": "submittedAt", "#history": "changeHistory",
        "#changeRequest": "changeRequest", "#validatedBy": "validatedBy",
        "#validatedAt": "validatedAt", "#comment": "comment",
    }
    if current is None:
        item = {
            "studentId": student_id, "week": week, "content": content,
            "submittedAt": now, "state": "SUBMITTED", "validated": False,
            "changeHistory": [],
        }
        write = {"Put": {
            "TableName": table_name("journals"),
            "Item": _to_dynamo(item),
            "ConditionExpression": "attribute_not_exists(#sid)",
            "ExpressionAttributeNames": {"#sid": "studentId"},
        }}
        notification = "JOURNAL_SUBMITTED"
    else:
        expression = (
            "SET #content = :content, #submittedAt = :now, #s = :submitted, "
            "#v = :false, #history = if_not_exists(#history, :empty) "
            "REMOVE #changeRequest, #validatedBy, #validatedAt, #comment"
        )
        if old_state == "CHANGES_REQUESTED":
            change_request = current.get("changeRequest") or {}
            requested_at = change_request.get("requestedAt")
            comment = change_request.get("comment")
            if not requested_at or not isinstance(comment, str):
                raise Conflict("The requested journal changes are incomplete")
            values.update({
                ":changes_requested": "CHANGES_REQUESTED",
                ":requestedAt": requested_at,
                ":historyItem": [{
                    "comment": comment, "requestedAt": requested_at, "resolvedAt": now,
                }],
            })
            expression = (
                "SET #content = :content, #submittedAt = :now, #s = :submitted, "
                "#v = :false, #history = list_append(if_not_exists(#history, :empty), "
                ":historyItem) REMOVE #changeRequest, #validatedBy, #validatedAt, #comment"
            )
            condition = "#s = :changes_requested AND #changeRequest.#requestedAt = :requestedAt"
            names["#requestedAt"] = "requestedAt"
            notification = "JOURNAL_RESUBMITTED"
        else:
            condition = f"#s = :submitted OR ({_legacy_submitted_condition()})"
            notification = None
        write = {"Update": {
            "TableName": table_name("journals"),
            "Key": {"studentId": _ser(student_id), "week": _ser(week)},
            "UpdateExpression": expression,
            "ConditionExpression": condition,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": _to_dynamo(values),
        }}

    notification_event = None
    if notification:
        notification_event = domain_notify.create_event(
            convention.get("companyId"), notification, "JOURNAL",
            f"{student_id}#{week}", "INFO")
    saved = _journal_write_with_convention(
        student_id, convention, {"now": now, "week": week, "write": write},
        notification_event)
    return public_journal(saved)


@router.route("GET /v1/students/{id}/journals", roles=("ETU", "ENS", "ENT"))
def list_student_journals(req):
    student_id = _path(req, "id")
    _require_journal_access(req, student_id)
    limit, start = _page_params(req, {"studentId", "week"}, student_id)
    kwargs = {
        "KeyConditionExpression": Key("studentId").eq(student_id),
        "Limit": limit,
        "ConsistentRead": True,
    }
    if start:
        kwargs["ExclusiveStartKey"] = start
    result = table("journals").query(**kwargs)
    last = result.get("LastEvaluatedKey")
    return {
        "items": [public_journal(item) for item in result.get("Items", [])],
        "nextCursor": _encode_cursor(last) if last else None,
    }


@router.route("POST /v1/journals/{studentId}/{week}/validate", roles=("ENT",))
def validate_journal_entry(req):
    student_id = _path(req, "studentId")
    week = _path(req, "week")
    _validate_week(week)
    _require_company_owner(req, student_id)
    body = req.json_body()
    _reject_unknown(body, {"comment"})
    comment = body.get("comment")
    if comment is not None and (not isinstance(comment, str) or len(comment) > 1000):
        raise BadRequest("comment must be a string of at most 1000 characters",
                         details={"field": "comment"})

    current = _get_journal(student_id, week)
    if not current:
        raise NotFound("Journal entry not found")
    if _journal_state(current) != "SUBMITTED":
        raise Conflict("Only a submitted journal can be validated",
                       code="JOURNAL_NOT_SUBMITTED")
    now = now_iso()
    values = {":validated": "VALIDATED", ":true": True, ":false": False,
              ":now": now, ":submitted": "SUBMITTED", ":empty": []}
    update = (
        "SET #s = :validated, #v = :true, validatedBy = :by, validatedAt = :now, "
        "#history = if_not_exists(#history, :empty)"
    )
    values[":by"] = req.user_id
    if comment is not None:
        update += ", #comment = :comment"
        values[":comment"] = comment
    else:
        update += " REMOVE #comment"
    names = {"#s": "state", "#v": "validated", "#history": "changeHistory",
             "#comment": "comment"}
    condition = "#s = :submitted OR (" + _legacy_submitted_condition() + ")"
    transaction = {
        "TableName": table_name("journals"),
        "Key": _to_dynamo(_journal_key(student_id, week)),
        "UpdateExpression": update,
        "ConditionExpression": condition,
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": _to_dynamo(values),
    }
    notification_event = domain_notify.create_event(
        student_id, "JOURNAL_VALIDATED", "JOURNAL", f"{student_id}#{week}", "INFO")
    writes = [{"Update": transaction}]
    notification_put = domain_notify.outbox_put(notification_event)
    if notification_put:
        writes.append(notification_put)
    try:
        client().transact_write_items(TransactItems=writes)
    except ClientError as err:
        _conditional_journal_conflict(
            student_id, week, err, "Only a submitted journal can be validated",
            "JOURNAL_NOT_SUBMITTED")

    return public_journal(_get_journal(student_id, week))


@router.route("POST /v1/journals/{studentId}/{week}/request-changes", roles=("ENT",))
def request_journal_changes(req):
    student_id = _path(req, "studentId")
    week = _path(req, "week")
    _validate_week(week)
    _require_company_owner(req, student_id)
    body = req.json_body()
    _reject_unknown(body, {"comment"})
    comment = body.get("comment")
    if not isinstance(comment, str) or not 1 <= len(comment) <= 1000:
        raise BadRequest("comment must be a string of 1-1000 characters",
                         details={"field": "comment"})

    current = _get_journal(student_id, week)
    if not current:
        raise NotFound("Journal entry not found")
    if _journal_state(current) != "SUBMITTED":
        raise Conflict("Only a submitted journal can be changed",
                       code="JOURNAL_NOT_SUBMITTED")
    now = now_iso()
    transaction = {
        "TableName": table_name("journals"),
        "Key": _to_dynamo(_journal_key(student_id, week)),
        "UpdateExpression": (
            "SET #s = :changes_requested, #v = :false, #request = :change_request, "
            "#history = if_not_exists(#history, :empty) "
            "REMOVE #validatedBy, #validatedAt, #comment"
        ),
        "ConditionExpression": (
            "#s = :submitted OR (" + _legacy_submitted_condition() + ")"),
        "ExpressionAttributeNames": {
            "#s": "state", "#v": "validated", "#request": "changeRequest",
            "#history": "changeHistory", "#validatedBy": "validatedBy",
            "#validatedAt": "validatedAt", "#comment": "comment",
        },
        "ExpressionAttributeValues": _to_dynamo({
            ":changes_requested": "CHANGES_REQUESTED", ":false": False,
            ":change_request": {"comment": comment, "requestedAt": now},
            ":submitted": "SUBMITTED", ":empty": [],
        }),
    }
    notification_event = domain_notify.create_event(
        student_id, "JOURNAL_CHANGES_REQUESTED", "JOURNAL",
        f"{student_id}#{week}", "WARNING")
    writes = [{"Update": transaction}]
    notification_put = domain_notify.outbox_put(notification_event)
    if notification_put:
        writes.append(notification_put)
    try:
        client().transact_write_items(TransactItems=writes)
    except ClientError as err:
        _conditional_journal_conflict(
            student_id, week, err, "Only a submitted journal can be changed",
            "JOURNAL_NOT_SUBMITTED")

    return public_journal(_get_journal(student_id, week))


def handler(event, context):
    return router.handle(event, context)

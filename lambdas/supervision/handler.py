"""Supervision routes backed by the Users, Conventions and Supervisions tables."""
import base64
import binascii
import json

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import domain_notify
from common.convention_state import SUPERVISED_STATUSES
from common.db import client, now_iso, table, table_name
from common.enums import SUPERVISION_STATUS
from common.errors import BadRequest, Conflict, Forbidden, NotFound
from common.response import Router
from common.validate import as_enum, normalize

router = Router()
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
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


def _get_user(user_id, message="User not found"):
    user = table("users").get_item(
        Key={"userId": user_id},
        ProjectionExpression="#uid,#role,#etab,#first,#last,#specialty,#cid",
        ExpressionAttributeNames={
            "#uid": "userId", "#role": "role", "#etab": "etab",
            "#first": "firstName", "#last": "lastName",
            "#specialty": "specialty", "#cid": "conventionId",
        },
        ConsistentRead=True).get("Item")
    if not user:
        raise NotFound(message)
    return user


def _get_convention(convention_id):
    if not convention_id:
        return None
    return table("conventions").get_item(
        Key={"conventionId": convention_id},
        ProjectionExpression="#cid,#sid,#state,#offer,#company",
        ExpressionAttributeNames={
            "#cid": "conventionId", "#sid": "studentId", "#state": "state",
            "#offer": "offerTitle", "#company": "companyName",
        },
        ConsistentRead=True).get("Item")


def _student_snapshot(student, teacher, convention):
    snapshot = {
        "studentId": student["userId"],
        "teacherId": teacher["userId"],
        "status": "REQUESTED",
        "etab": student["etab"],
    }
    student_name = f"{student.get('firstName', '')} {student.get('lastName', '')}".strip()
    teacher_name = f"{teacher.get('firstName', '')} {teacher.get('lastName', '')}".strip()
    for key, value in (
        ("studentName", student_name),
        ("specialty", student.get("specialty")),
        ("teacherName", teacher_name),
        ("subjectTitle", convention.get("offerTitle")),
        ("companyName", convention.get("companyName")),
    ):
        if value:
            snapshot[key] = value
    return snapshot


def public_supervision(item):
    fields = (
        "studentId", "teacherId", "status", "etab", "studentName", "specialty",
        "teacherName", "subjectTitle", "companyName", "requestedAt", "respondedAt",
        "assignedBy",
    )
    return {key: item[key] for key in fields if key in item}


def _page_params(req, expected_cursor_keys):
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
            or not all(isinstance(value, str) for value in start.values())):
        raise BadRequest("cursor is not valid", details={"field": "cursor"})
    return limit, start


def _encode_cursor(key):
    return base64.urlsafe_b64encode(
        json.dumps(key, separators=(",", ":")).encode()).decode()


def _teacher_page(req, expertise):
    limit, start = _page_params(req, {"etab", "role", "userId"})
    etab = req.etab
    if not etab:
        raise Forbidden("Institution is required")
    if start and (start["etab"] != etab or start["role"] != "ENS"):
        raise BadRequest("cursor is not valid", details={"field": "cursor"})

    kwargs = {
        "IndexName": "byEtabRole",
        "KeyConditionExpression": Key("etab").eq(etab) & Key("role").eq("ENS"),
        "Limit": limit,
        "ProjectionExpression": "#uid,#first,#last,#etab,#expertise",
        "ExpressionAttributeNames": {
            "#uid": "userId", "#first": "firstName", "#last": "lastName",
            "#etab": "etab", "#expertise": "expertise",
        },
    }
    if start:
        kwargs["ExclusiveStartKey"] = start

    normalized_expertise = normalize(expertise) if expertise is not None else None
    teachers = []
    last = None
    while len(teachers) < limit:
        result = table("users").query(**kwargs)
        for item in result.get("Items", []):
            values = item.get("expertise") or ()
            if normalized_expertise is not None and not any(
                    normalize(value) == normalized_expertise for value in values):
                continue
            teachers.append({
                key: value for key, value in (
                    ("userId", item.get("userId")),
                    ("firstName", item.get("firstName")),
                    ("lastName", item.get("lastName")),
                    ("etab", item.get("etab")),
                    ("expertise", sorted(values)),
                ) if value is not None
            })
            if len(teachers) == limit:
                break
        last = result.get("LastEvaluatedKey")
        if len(teachers) == limit or not last:
            break
        kwargs["ExclusiveStartKey"] = last

    return {"items": teachers, "nextCursor": _encode_cursor(last) if last else None}


@router.route("GET /v1/teachers", roles=("ETU", "RESP"))
def list_teachers(req):
    expertise = req.query.get("expertise")
    if expertise is not None and not isinstance(expertise, str):
        raise BadRequest("expertise must be a string", details={"field": "expertise"})
    return _teacher_page(req, expertise)


@router.route("POST /v1/supervision/request", roles=("ETU",))
def request_supervision(req):
    body = req.json_body()
    _reject_unknown(body, {"teacherId"})
    teacher_id = body.get("teacherId")
    if not isinstance(teacher_id, str) or not teacher_id:
        raise BadRequest("teacherId is required", details={"field": "teacherId"})

    student = _get_user(req.user_id)
    teacher = _get_user(teacher_id, "Teacher not found")
    if (not student.get("etab") or teacher.get("role") != "ENS"
            or teacher.get("etab") != student.get("etab")):
        raise Forbidden("Teacher must belong to your institution")
    convention = _get_convention(student.get("conventionId"))
    if (not convention or convention.get("studentId") != req.user_id
            or convention.get("state") != "APPROVED"):
        raise Conflict("An approved convention is required for a supervision request")

    now = now_iso()
    item = _student_snapshot(student, teacher, convention)
    item.update({"requestedAt": now})
    notification = domain_notify.create_event(
        teacher_id, "SUPERVISION_REQUESTED", "SUPERVISION", req.user_id, "WARNING")
    transact = [
        {"ConditionCheck": {
            "TableName": table_name("conventions"),
            "Key": {"conventionId": _ser(convention["conventionId"])},
            "ConditionExpression": "#s = :approved AND studentId = :student",
            "ExpressionAttributeNames": {"#s": "state"},
            "ExpressionAttributeValues": _to_dynamo(
                {":approved": "APPROVED", ":student": req.user_id}),
        }},
        {"Put": {
            "TableName": table_name("supervisions"),
            "Item": _to_dynamo(item),
            "ConditionExpression": "attribute_not_exists(#sid) OR #s = :declined",
            "ExpressionAttributeNames": {"#sid": "studentId", "#s": "status"},
            "ExpressionAttributeValues": _to_dynamo({":declined": "DECLINED"}),
        }},
    ]
    notification_put = domain_notify.outbox_put(notification)
    if notification_put:
        transact.append(notification_put)
    try:
        client().transact_write_items(TransactItems=transact)
    except ClientError as err:
        if err.response["Error"]["Code"] in (
                "TransactionCanceledException", "ConditionalCheckFailedException"):
            current = table("supervisions").get_item(
                Key={"studentId": req.user_id}, ConsistentRead=True).get("Item")
            latest_convention = _get_convention(student.get("conventionId"))
            if ((current and current.get("status") != "DECLINED")
                    or not latest_convention or latest_convention.get("state") != "APPROVED"):
                raise Conflict("The supervision request can no longer be created")
        raise

    return 201, public_supervision(item)


@router.route("GET /v1/supervision/requests", roles=("ENS",))
def list_supervision_requests(req):
    status = req.query.get("status", "REQUESTED")
    as_enum(status, "status", SUPERVISION_STATUS)
    limit, start = _page_params(req, {"studentId", "teacherId", "status"})
    if start and (start["teacherId"] != req.user_id or start["status"] != status):
        raise BadRequest("cursor is not valid", details={"field": "cursor"})
    kwargs = {
        "IndexName": "byTeacher",
        "KeyConditionExpression": Key("teacherId").eq(req.user_id) & Key("status").eq(status),
        "Limit": limit,
    }
    if start:
        kwargs["ExclusiveStartKey"] = start
    result = table("supervisions").query(**kwargs)
    last = result.get("LastEvaluatedKey")
    return {
        "items": [public_supervision(item) for item in result.get("Items", [])],
        "nextCursor": _encode_cursor(last) if last else None,
    }


@router.route("POST /v1/supervision/{studentId}/respond", roles=("ENS",))
def respond_to_supervision(req):
    student_id = _path(req, "studentId")
    body = req.json_body()
    _reject_unknown(body, {"decision"})
    decision = body.get("decision")
    if decision not in ("ACCEPTED", "DECLINED"):
        raise BadRequest("decision must be ACCEPTED or DECLINED",
                         details={"field": "decision"})
    item = table("supervisions").get_item(
        Key={"studentId": student_id}, ConsistentRead=True).get("Item")
    if not item:
        raise NotFound("Supervision not found")
    if not req.etab or item.get("teacherId") != req.user_id or item.get("etab") != req.etab:
        raise Forbidden("This supervision request belongs to another teacher")
    if item.get("status") != "REQUESTED":
        raise Conflict("Only a REQUESTED supervision can be answered")

    now = now_iso()
    notification = domain_notify.create_event(
        student_id, "SUPERVISION_RESPONDED", "SUPERVISION", student_id, "INFO")
    values = {":next": decision, ":requested": "REQUESTED", ":now": now,
              ":teacher": req.user_id}
    update = {
        "TableName": table_name("supervisions"),
        "Key": {"studentId": _ser(student_id)},
        "UpdateExpression": "SET #s = :next, respondedAt = :now",
        "ConditionExpression": "#s = :requested AND teacherId = :teacher",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": _to_dynamo(values),
    }
    try:
        if decision == "ACCEPTED":
            student = _get_user(student_id, "Student not found")
            convention_id = student.get("conventionId")
            if not convention_id:
                raise Conflict("The student's convention is no longer available")
            transact = [
                {"Update": update},
                {"Update": {
                    "TableName": table_name("conventions"),
                    "Key": {"conventionId": _ser(convention_id)},
                    "UpdateExpression": "REMOVE #ns",
                    "ConditionExpression": "attribute_exists(conventionId) AND studentId = :student",
                    "ExpressionAttributeNames": {"#ns": "noSupervisorEtab"},
                    "ExpressionAttributeValues": _to_dynamo({":student": student_id}),
                }},
            ]
            notification_put = domain_notify.outbox_put(notification)
            if notification_put:
                transact.append(notification_put)
            client().transact_write_items(TransactItems=transact)
        else:
            transact = [{"Update": update}]
            notification_put = domain_notify.outbox_put(notification)
            if notification_put:
                transact.append(notification_put)
            client().transact_write_items(TransactItems=transact)
    except ClientError as err:
        code = err.response["Error"]["Code"]
        if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            raise Conflict("The supervision request has already changed")
        raise

    updated = {**item, "status": decision, "respondedAt": now}
    return public_supervision(updated)


@router.route("POST /v1/supervision/{studentId}/assign", roles=("RESP",))
def assign_supervisor(req):
    student_id = _path(req, "studentId")
    body = req.json_body()
    _reject_unknown(body, {"teacherId"})
    teacher_id = body.get("teacherId")
    if not isinstance(teacher_id, str) or not teacher_id:
        raise BadRequest("teacherId is required", details={"field": "teacherId"})

    student = _get_user(student_id, "Student not found")
    teacher = _get_user(teacher_id, "Teacher not found")
    if (student.get("role") != "ETU" or not req.etab
            or student.get("etab") != req.etab):
        raise Forbidden("Student must belong to your institution")
    if teacher.get("role") != "ENS" or teacher.get("etab") != req.etab:
        raise Forbidden("Teacher must belong to your institution")
    convention = _get_convention(student.get("conventionId"))
    if not convention or convention.get("studentId") != student_id:
        raise Conflict("The student's convention is unavailable")
    if convention.get("state") != "APPROVED":
        raise Conflict("An approved convention is required to assign a supervisor")

    now = now_iso()
    item = _student_snapshot(student, teacher, convention)
    item.update({"status": "ASSIGNED", "assignedBy": req.user_id})
    accepted, assigned = SUPERVISED_STATUSES
    notifications = [
        domain_notify.create_event(
            recipient_id, "SUPERVISION_ASSIGNED", "SUPERVISION", student_id, "INFO")
        for recipient_id in {student_id, teacher_id}
    ]
    transact = [
        {"Put": {
            "TableName": table_name("supervisions"),
            "Item": _to_dynamo(item),
            "ConditionExpression": (
                "attribute_not_exists(#sid) OR #s IN (:accepted, :assigned)"),
            "ExpressionAttributeNames": {"#sid": "studentId", "#s": "status"},
            "ExpressionAttributeValues": _to_dynamo(
                {":accepted": accepted, ":assigned": assigned}),
        }},
        {"Update": {
            "TableName": table_name("conventions"),
            "Key": {"conventionId": _ser(convention["conventionId"])},
            "UpdateExpression": "REMOVE #ns",
            "ConditionExpression": (
                "attribute_exists(conventionId) AND studentId = :student "
                "AND #state = :approved"),
            "ExpressionAttributeNames": {"#ns": "noSupervisorEtab", "#state": "state"},
            "ExpressionAttributeValues": _to_dynamo(
                {":student": student_id, ":approved": "APPROVED"}),
        }},
    ]
    transact.extend(
        notification_put
        for notification in notifications
        if (notification_put := domain_notify.outbox_put(notification))
    )
    try:
        client().transact_write_items(TransactItems=transact)
    except ClientError as err:
        code = err.response["Error"]["Code"]
        if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            current = table("supervisions").get_item(
                Key={"studentId": student_id}, ConsistentRead=True).get("Item")
            if current and current.get("status") not in SUPERVISED_STATUSES:
                raise Conflict("Only an existing supervised student can be reassigned")
            latest = _get_convention(convention["conventionId"])
            if not latest or latest.get("state") != "APPROVED":
                raise Conflict("An approved convention is required to assign a supervisor")
            raise Conflict("The supervision assignment has changed")
        raise

    return 200, public_supervision(item)


@router.route("GET /v1/students/me/supervision", roles=("ETU",))
def get_my_supervision(req):
    item = table("supervisions").get_item(
        Key={"studentId": req.user_id}, ConsistentRead=True).get("Item")
    return {"supervision": public_supervision(item) if item else None}


def handler(event, context):
    return router.handle(event, context)

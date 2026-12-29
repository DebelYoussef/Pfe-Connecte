"""Report routes: upload URL, version lists, download URL and the two-reviewer decision."""
import base64
import binascii
import json
import os
from urllib.parse import quote

from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import domain_notify, report_store
from common.db import client, new_id, table, table_name
from common.enums import REPORT_DECISION
from common.errors import BadRequest, Conflict, Forbidden, NotFound
from common.response import Router

router = Router()
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
MAX_TITLE, MAX_TITLE_ENCODED, MAX_COMMENT = 200, 1500, 2000
PUBLIC_FIELDS = (
    "studentId", "version", "title", "studentName", "companyName", "teacherName", "offerTitle",
    "sha256", "status", "companyId", "teacherId", "companyDecision", "teacherDecision",
    "companyComment", "teacherComment", "submittedAt",
)
# role -> (own id, decision, comment, pending, the other decision, the other id, index suffix)
REVIEWER = {
    "ENT": ("companyId", "companyDecision", "companyComment", "pendingCompanyId",
            "teacherDecision", "teacherId", "Company"),
    "ENS": ("teacherId", "teacherDecision", "teacherComment", "pendingTeacherId",
            "companyDecision", "companyId", "Teacher"),
}
_SER = TypeSerializer()


def _map(values):
    return {key: _SER.serialize(value) for key, value in values.items()}


def _invalid(message, field):
    return BadRequest(message, code="VALIDATION_ERROR", details={"field": field})


def public_report(item):
    result = {key: item[key] for key in PUBLIC_FIELDS if key in item}
    result["version"] = int(result["version"])
    return result


def _body(req, allowed):
    body = req.json_body()
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BadRequest("Unknown fields", code="VALIDATION_ERROR", details={"unknown": unknown})
    return body


def _path_report(req):
    student_id = req.path_params.get("studentId")
    if not student_id:
        raise _invalid("studentId is required", "studentId")
    raw = req.path_params.get("version") or ""
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 9 and int(raw) >= 1):
        raise _invalid("version must be a positive integer", "version")
    return student_id, int(raw)


def _limit(req):
    raw = req.query.get("limit")
    if raw in (None, ""):
        return DEFAULT_LIMIT
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        raise _invalid("limit must be an integer", "limit")
    if not 1 <= limit <= MAX_LIMIT:
        raise _invalid(f"limit must be between 1 and {MAX_LIMIT}", "limit")
    return limit


def _encode_cursor(value):
    return base64.urlsafe_b64encode(
        json.dumps(value, separators=(",", ":"), default=int).encode()).decode()


def _decode_cursor(req, expected):
    """None without a cursor. `expected` maps each key to a fixed value, or to a type."""
    cursor = req.query.get("cursor")
    if not cursor:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, TypeError, binascii.Error):
        raise _invalid("cursor is not valid", "cursor")
    if not isinstance(data, dict) or set(data) != set(expected) or not all(
            type(data[k]) is v if isinstance(v, type) else data[k] == v
            for k, v in expected.items()):
        raise _invalid("cursor is not valid", "cursor")
    return data


def _query_page(kwargs, limit, start):
    kwargs["Limit"] = limit
    if start:
        kwargs["ExclusiveStartKey"] = start
    result = table("reports").query(**kwargs)
    last = result.get("LastEvaluatedKey")
    return {"items": [public_report(i) for i in result.get("Items", [])],
            "nextCursor": _encode_cursor(last) if last else None}


@router.route("POST /v1/students/me/report-upload-url", roles=("ETU",))
def create_upload_url(req):
    body = _body(req, {"title"})
    fields = {"Content-Type": report_store.PDF_CONTENT_TYPE}
    if "title" in body:
        title = body["title"]
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= MAX_TITLE:
            raise _invalid(f"title must be 1-{MAX_TITLE} characters", "title")
        try:
            encoded = quote(title.strip(), safe="")
        except UnicodeEncodeError:
            raise _invalid("title is not valid text", "title")
        if len(encoded) > MAX_TITLE_ENCODED:
            raise _invalid("title is too long once encoded", "title")
        fields["x-amz-meta-title"] = encoded

    reason = report_store.eligibility(req.user_id)[3]
    if reason:
        raise Conflict(reason)
    key = f"{report_store.UPLOAD_PREFIX}{req.user_id}/{new_id()}.pdf"
    conditions = [{name: value} for name, value in fields.items()]
    conditions.append(["content-length-range", 1, report_store.MAX_REPORT_BYTES])
    post = report_store.s3_client().generate_presigned_post(
        Bucket=os.environ["BUCKET_REPORTS"], Key=key, Fields=fields, Conditions=conditions,
        ExpiresIn=report_store.EXPIRES_IN)
    return {"url": post["url"], "fields": post["fields"], "key": key,
            "expiresIn": report_store.EXPIRES_IN}


@router.route("GET /v1/students/me/reports", roles=("ETU",))
def list_my_reports(req):
    limit = _limit(req)
    start = _decode_cursor(req, {"studentId": req.user_id, "version": int})
    return _query_page({"KeyConditionExpression": Key("studentId").eq(req.user_id),
                        "ScanIndexForward": False, "ConsistentRead": True}, limit, start)


@router.route("GET /v1/reports", roles=("ENT", "ENS"))
def list_reports(req):
    scope, pending = req.query.get("scope", "pending"), req.query.get("pending")
    if scope not in ("pending", "all"):
        raise _invalid("scope must be pending or all", "scope")
    if pending is not None and (pending != "me" or scope == "all"):
        raise _invalid("pending=me is only valid with scope=pending", "pending")
    own_id, _, _, pending_id, _, _, suffix = REVIEWER[req.role]
    limit = _limit(req)

    if scope == "pending":
        start = _decode_cursor(req, {pending_id: req.user_id, "submittedAt": str,
                                     "studentId": str, "version": int})
        return _query_page({"IndexName": f"pendingFor{suffix}",
                            "KeyConditionExpression": Key(pending_id).eq(req.user_id)},
                           limit, start)

    start = _decode_cursor(req, {"scope": "all", "owner": req.user_id, "offset": int})
    offset = start["offset"] if start else 0
    if offset < 0:
        raise _invalid("cursor is not valid", "cursor")
    kwargs = {"IndexName": f"by{suffix}",
              "KeyConditionExpression": Key(own_id).eq(req.user_id),
              "ScanIndexForward": False}
    latest = {}
    while True:
        result = table("reports").query(**kwargs)
        for item in result.get("Items", []):
            held = latest.get(item["studentId"])
            if not held or item["version"] > held["version"]:
                latest[item["studentId"]] = item
        if not result.get("LastEvaluatedKey"):
            break
        kwargs["ExclusiveStartKey"] = result["LastEvaluatedKey"]
    ordered = sorted(latest.values(), key=lambda i: (i["submittedAt"], i["studentId"]),
                     reverse=True)
    end = offset + limit
    return {"items": [public_report(i) for i in ordered[offset:end]],
            "nextCursor": _encode_cursor(
                {"scope": "all", "owner": req.user_id, "offset": end})
            if end < len(ordered) else None}


def _authorize(req, student_id, item):
    """The student themself, or the company / teacher recorded on this version."""
    if req.role == "ETU":
        return
    if item.get(REVIEWER[req.role][0]) != req.user_id:
        raise Forbidden("This report is not one of yours")


@router.route("GET /v1/reports/{studentId}/{version}/pdf-url", roles=("ETU", "ENT", "ENS"))
def get_pdf_url(req):
    student_id, version = _path_report(req)
    if req.role == "ETU" and student_id != req.user_id:
        raise Forbidden("This report is not one of yours")
    item = report_store.get_version(student_id, version)
    if not item:
        raise NotFound("Report not found")
    _authorize(req, student_id, item)
    url = report_store.s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": os.environ["BUCKET_REPORTS"], "Key": item["s3Key"],
                "ResponseContentType": report_store.PDF_CONTENT_TYPE,
                "ResponseContentDisposition": "inline"},
        ExpiresIn=report_store.EXPIRES_IN)
    return {"url": url, "expiresIn": report_store.EXPIRES_IN}


@router.route("POST /v1/reports/{studentId}/{version}/review", roles=("ENT", "ENS"))
def review_report(req):
    student_id, version = _path_report(req)
    own_id, mine, my_comment, my_pending, theirs, their_id, _ = REVIEWER[req.role]
    body = _body(req, {"decision", "comment"})
    decision = body.get("decision")
    if decision not in REPORT_DECISION:
        raise _invalid("decision must be APPROVED or CHANGES_REQUESTED", "decision")
    comment = body.get("comment")
    if comment is not None and (not isinstance(comment, str) or len(comment) > MAX_COMMENT):
        raise _invalid(f"comment must be at most {MAX_COMMENT} characters", "comment")
    comment = (comment or "").strip()
    if decision == "CHANGES_REQUESTED" and not comment:
        raise _invalid("comment is required to request changes", "comment")

    for _attempt in range(4):  # the other reviewer may decide between our read and write
        item = report_store.get_version(student_id, version)
        if not item:
            raise NotFound("Report not found")
        _authorize(req, student_id, item)
        if report_store.get_version(student_id, version + 1):
            raise Conflict("A newer version of this report exists")
        if mine in item or item["status"] == "VALIDATED":
            raise Conflict("This version has already been decided")

        other = item.get(theirs)
        if decision == "CHANGES_REQUESTED":
            status = "CHANGES_REQUESTED"
        elif other == "APPROVED":
            status = "VALIDATED"
        else:
            status = item["status"]
        sets = ["#mine = :decision", "#status = :status"]
        names = {"#mine": mine, "#status": "status", "#pending": my_pending,
                 "#own": own_id, "#theirs": theirs}
        values = {":decision": decision, ":status": status, ":me": req.user_id}
        if comment:
            sets.append("#comment = :comment")
            names["#comment"] = my_comment
            values[":comment"] = comment
        condition = "#own = :me AND attribute_not_exists(#mine) AND "
        if other:
            condition += "#theirs = :other"
            values[":other"] = other
        else:
            condition += "attribute_not_exists(#theirs)"

        if status == "VALIDATED":
            deliveries = [(student_id, "REPORT_VALIDATED"), (item[their_id], "REPORT_VALIDATED")]
        else:
            deliveries = [(student_id, "REPORT_REVIEWED")]
        writes = [
            {"Update": {
                "TableName": table_name("reports"),
                "Key": _map({"studentId": student_id, "version": version}),
                "UpdateExpression": f"SET {', '.join(sets)} REMOVE #pending",
                "ConditionExpression": condition,
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": _map(values),
            }},
            {"ConditionCheck": {  # versions are contiguous: no version+1 means this is the latest
                "TableName": table_name("reports"),
                "Key": _map({"studentId": student_id, "version": version + 1}),
                "ConditionExpression": "attribute_not_exists(studentId)",
            }},
        ]
        writes.extend(
            domain_notify.outbox_put(domain_notify.create_event(
                recipient, type_, "REPORT", f"{student_id}#{version}", "INFO"))
            for recipient, type_ in deliveries)
        try:
            client().transact_write_items(TransactItems=writes)
        except ClientError as err:
            if err.response["Error"]["Code"] not in (
                    "TransactionCanceledException", "TransactionInProgressException"):
                raise
            continue
        return public_report(report_store.get_version(student_id, version))
    raise Conflict("The report changed; reload and try again")


def handler(event, context):
    return router.handle(event, context)

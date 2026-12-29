"""S3 ObjectCreated on the reports bucket (prefix uploads/) -> new report version, UNDER_REVIEW.

Idempotent: the stored key is derived from the upload key and the content hash, and a version that
already carries it ends the processing. Concurrent safe: versions are contiguous and each is written
with attribute_not_exists, so a writer working from a stale list fails and re-reads.
Invalid or no longer eligible uploads are logged and dropped; AWS errors are raised so Lambda retries.
"""
import hashlib
import os
import random
import re
import time
from urllib.parse import unquote, unquote_plus

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import domain_notify, report_store
from common.convention_state import SUPERVISED_STATUSES
from common.db import client, now_iso, table_name
from common.log import get_logger

ATTEMPTS = 10
_KEY = re.compile(r"^uploads/([A-Za-z0-9._-]+)/([A-Za-z0-9-]+)\.pdf$")
_SER = TypeSerializer()


def _map(values):
    return {key: _SER.serialize(value) for key, value in values.items()}


def _name(user):
    return f"{user.get('firstName', '')} {user.get('lastName', '')}".strip()


def _transaction(item, previous, convention, notifications):
    student_id = item["studentId"]
    writes = [
        {"Put": {
            "TableName": table_name("reports"),
            "Item": _map(item),
            "ConditionExpression": "attribute_not_exists(#v)",
            "ExpressionAttributeNames": {"#v": "version"},
        }},
        {"ConditionCheck": {
            "TableName": table_name("conventions"),
            "Key": _map({"conventionId": convention["conventionId"]}),
            "ConditionExpression": "#s = :approved AND studentId = :student",
            "ExpressionAttributeNames": {"#s": "state"},
            "ExpressionAttributeValues": _map({":approved": "APPROVED", ":student": student_id}),
        }},
        {"ConditionCheck": {
            "TableName": table_name("supervisions"),
            "Key": _map({"studentId": student_id}),
            "ConditionExpression": "teacherId = :teacher AND #s IN (:accepted, :assigned)",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": _map({
                ":teacher": item["teacherId"], ":accepted": SUPERVISED_STATUSES[0],
                ":assigned": SUPERVISED_STATUSES[1]}),
        }},
    ]
    if previous:  # a superseded version leaves both pending queues
        writes.append({"Update": {
            "TableName": table_name("reports"),
            "Key": _map({"studentId": student_id, "version": int(previous["version"])}),
            "UpdateExpression": "REMOVE pendingCompanyId, pendingTeacherId",
            "ConditionExpression": "attribute_exists(studentId)",
        }})
    writes.extend(domain_notify.outbox_put(event) for event in notifications)
    return writes


def _create_version(student_id, stored_key, sha256, title, log):
    for attempt in range(ATTEMPTS):
        versions = report_store.all_versions(student_id)
        if any(v.get("s3Key") == stored_key for v in versions):
            log.info("report_duplicate_event", studentId=student_id)
            return
        student, convention, supervision, reason = report_store.eligibility(student_id)
        if reason:
            log.warn("report_not_eligible", studentId=student_id, reason=reason)
            return
        previous = versions[-1] if versions else None
        number = int(previous["version"]) + 1 if previous else 1
        item = {
            "studentId": student_id, "version": number, "s3Key": stored_key, "sha256": sha256,
            "status": "UNDER_REVIEW", "submittedAt": now_iso(),
            "companyId": convention["companyId"], "teacherId": supervision["teacherId"],
            "pendingCompanyId": convention["companyId"],
            "pendingTeacherId": supervision["teacherId"],
        }
        for key, value in (("title", title), ("studentName", _name(student)),
                           ("companyName", convention.get("companyName")),
                           ("offerTitle", convention.get("offerTitle")),
                           ("teacherName", supervision.get("teacherName"))):
            if value:
                item[key] = value
        notifications = [
            domain_notify.create_event(recipient, "REPORT_SUBMITTED", "REPORT",
                                       f"{student_id}#{number}", "WARNING")
            for recipient in (item["companyId"], item["teacherId"])]
        try:
            client().transact_write_items(
                TransactItems=_transaction(item, previous, convention, notifications))
        except ClientError as err:
            if err.response["Error"]["Code"] not in (
                    "TransactionCanceledException", "TransactionInProgressException"):
                raise
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(random.uniform(0, 0.05 * (attempt + 1)))
            continue
        log.info("report_version_created", studentId=student_id, version=number)
        return


def _ingest(bucket, key, log):
    match = _KEY.match(key)
    if bucket != os.environ["BUCKET_REPORTS"] or not match:
        log.warn("report_ignored_object", key=key)
        return
    student_id, upload_id = match.groups()
    s3 = report_store.s3_client()
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as err:
        if err.response["Error"]["Code"] in ("NoSuchKey", "404"):
            log.warn("report_object_gone", key=key)
            return
        raise
    data = b""
    if 0 < obj["ContentLength"] <= report_store.MAX_REPORT_BYTES:
        data = obj["Body"].read()
    if not data.startswith(b"%PDF-"):
        log.warn("report_invalid_file", studentId=student_id, size=obj["ContentLength"])
        s3.delete_object(Bucket=bucket, Key=key)
        return
    sha256 = hashlib.sha256(data).hexdigest()
    stored_key = f"{report_store.STORED_PREFIX}{student_id}/{upload_id}-{sha256}.pdf"
    # Store exactly the hashed bytes. Same key means same content, so repeating this is harmless.
    s3.put_object(Bucket=bucket, Key=stored_key, Body=data,
                  ContentType=report_store.PDF_CONTENT_TYPE)
    title = unquote((obj.get("Metadata") or {}).get("title", ""))[:200]
    _create_version(student_id, stored_key, sha256, title, log)


def handler(event, context):
    log = get_logger(getattr(context, "aws_request_id", "local"))
    for record in event.get("Records", []):  # s3:TestEvent has no Records
        s3 = record.get("s3") or {}
        key = unquote_plus((s3.get("object") or {}).get("key", ""))
        _ingest((s3.get("bucket") or {}).get("name"), key, log)

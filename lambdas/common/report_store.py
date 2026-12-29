"""Shared by `reports` and `report-ingest`: S3 layout, eligibility and Reports reads.

Uploads land under uploads/{studentId}/, which is the only prefix that triggers report-ingest. The
ingest copies the bytes it has validated and hashed to reports/{studentId}/, where no presigned POST
can write, so a recorded version can never be overwritten.
"""
from boto3.dynamodb.conditions import Key

from .convention_state import SUPERVISED_STATUSES
from .db import table

UPLOAD_PREFIX = "uploads/"
STORED_PREFIX = "reports/"
MAX_REPORT_BYTES = 20 * 1024 * 1024
PDF_CONTENT_TYPE = "application/pdf"
EXPIRES_IN = 300


def s3_client():
    import boto3
    from botocore.config import Config
    return boto3.client("s3", config=Config(signature_version="s3v4"))


def eligibility(student_id):
    """(student, convention, supervision, reason). `reason` is None when a report may be submitted.
    The convention is read without `values` and `templateSnapshot` (schema.md 4.4)."""
    student = table("users").get_item(
        Key={"userId": student_id}, ConsistentRead=True).get("Item")
    convention = None
    if student and student.get("conventionId"):
        convention = table("conventions").get_item(
            Key={"conventionId": student["conventionId"]},
            ProjectionExpression="#cid,#sid,#state,#company,#companyName,#offer",
            ExpressionAttributeNames={
                "#cid": "conventionId", "#sid": "studentId", "#state": "state",
                "#company": "companyId", "#companyName": "companyName", "#offer": "offerTitle",
            },
            ConsistentRead=True).get("Item")
    if (not convention or convention.get("studentId") != student_id
            or convention.get("state") != "APPROVED" or not convention.get("companyId")):
        return student, convention, None, "An approved convention is required"
    supervision = table("supervisions").get_item(
        Key={"studentId": student_id}, ConsistentRead=True).get("Item")
    if (not supervision or supervision.get("status") not in SUPERVISED_STATUSES
            or not supervision.get("teacherId")):
        return student, convention, supervision, "A supervisor is required"
    return student, convention, supervision, None


def all_versions(student_id):
    """Every version of a student's report, oldest first (Query, all pages)."""
    kwargs = {"KeyConditionExpression": Key("studentId").eq(student_id), "ConsistentRead": True}
    items = []
    while True:
        result = table("reports").query(**kwargs)
        items.extend(result.get("Items", []))
        if not result.get("LastEvaluatedKey"):
            return items
        kwargs["ExclusiveStartKey"] = result["LastEvaluatedKey"]


def get_version(student_id, version):
    return table("reports").get_item(
        Key={"studentId": student_id, "version": version}, ConsistentRead=True).get("Item")

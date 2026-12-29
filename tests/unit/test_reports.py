"""reports and report-ingest: upload, ingest, review, lists, authorization and duplicate events."""
import base64
import hashlib
import json
from urllib.parse import quote_plus

import boto3
import pytest
from boto3.dynamodb.conditions import Key

import config as C
from common import report_store
from support import (
    PDF_BYTES, invoke, load_handler, read_item, stack, store_student, store_user, table_of,
)

reports = load_handler("test_reports_api", "reports")
ingest = load_handler("test_reports_ingest", "report-ingest")

STUDENT = ("s1", "ETU", "ETAB1")
COMPANY = ("ent1", "ENT")
TEACHER = ("ens1", "ENS", "ETAB1")
UPLOAD = "POST /v1/students/me/report-upload-url"
MINE = "GET /v1/students/me/reports"
LIST = "GET /v1/reports"
PDF = "GET /v1/reports/{studentId}/{version}/pdf-url"
REVIEW = "POST /v1/reports/{studentId}/{version}/review"


@pytest.fixture
def world(stack, monkeypatch):
    bucket = C.bucket_name("reports", stack["deploy"].ACCOUNT)
    monkeypatch.setenv("BUCKET_REPORTS", bucket)
    for student_id in ("s1", "s2"):
        store_student(student_id, conventionId=f"conv-{student_id}")
        convention(student_id)
        supervise(student_id)
    store_user("ent1", "ENT")
    store_user("ens1", "ENS", etab="ETAB1")
    return {**stack, "bucket": bucket}


def convention(student_id, state="APPROVED"):
    table_of("conventions").put_item(Item={
        "conventionId": f"conv-{student_id}", "studentId": student_id, "companyId": "ent1",
        "etab": "ETAB1", "state": state, "companyName": "Acme", "offerTitle": "Cloud"})


def supervise(student_id, status="ACCEPTED"):
    table_of("supervisions").put_item(Item={
        "studentId": student_id, "teacherId": "ens1", "status": status,
        "teacherName": "Ali Trabelsi"})


def upload(world, student="s1", name="u1", body=PDF_BYTES, title=None):
    key = f"uploads/{student}/{name}.pdf"
    extra = {"Metadata": {"title": title}} if title else {}
    world["s3"].put_object(Bucket=world["bucket"], Key=key, Body=body, **extra)
    event = {"Records": [{"s3": {"bucket": {"name": world["bucket"]},
                                 "object": {"key": quote_plus(key, safe="/")}}}]}
    ingest.handler(event, None)
    return event


def versions(student="s1"):
    return report_store.all_versions(student)


def events(type_=None):
    items = table_of("notificationoutbox").query(
        IndexName="pendingByStatus", KeyConditionExpression=Key("status").eq("PENDING"))["Items"]
    return sorted((i["recipientId"], i["type"], i["refId"]) for i in items
                  if type_ in (None, i["type"]))


def review(user, decision="APPROVED", version=1, comment=None, student="s1"):
    body = {"decision": decision}
    if comment is not None:
        body["comment"] = comment
    return invoke(reports, REVIEW, user, body, {"studentId": student, "version": str(version)})


def code(result):
    return result[0], result[1]["error"]["code"]


# ------------------------------------------------------------------ upload URL
def test_upload_url_pins_type_size_and_title(world):
    status, body = invoke(reports, UPLOAD, STUDENT, {"title": "Étude cloud"})
    assert status == 200 and body["expiresIn"] == 300
    assert body["key"].startswith("uploads/s1/") and body["fields"]["key"] == body["key"]
    assert body["fields"]["x-amz-meta-title"] == "%C3%89tude%20cloud"
    policy = json.loads(base64.b64decode(body["fields"]["policy"]))["conditions"]
    assert ["content-length-range", 1, 20 * 1024 * 1024] in policy
    assert {"Content-Type": "application/pdf"} in policy
    assert {"x-amz-meta-title": "%C3%89tude%20cloud"} in policy
    assert invoke(reports, UPLOAD, STUDENT)[0] == 200  # body is optional


@pytest.mark.parametrize("body", [
    {"title": ""}, {"title": "x" * 201}, {"title": 5}, {"title": None}, {"title": "😀" * 200},
    {"other": 1}])
def test_upload_url_validation(world, body):
    assert code(invoke(reports, UPLOAD, STUDENT, body)) == (400, "VALIDATION_ERROR")


@pytest.mark.parametrize("state,supervision", [
    ("SIGNED_COMPANY", "ACCEPTED"), ("DRAFT", "ASSIGNED"), ("APPROVED", "REQUESTED"),
    ("APPROVED", "DECLINED")])
def test_upload_url_requires_convention_and_supervisor(world, state, supervision):
    convention("s1", state)
    supervise("s1", supervision)
    assert code(invoke(reports, UPLOAD, STUDENT)) == (409, "CONFLICT")


def test_roles_are_enforced(world):
    assert code(invoke(reports, UPLOAD, COMPANY)) == (403, "FORBIDDEN")
    assert code(invoke(reports, MINE, TEACHER)) == (403, "FORBIDDEN")
    assert code(invoke(reports, LIST, STUDENT)) == (403, "FORBIDDEN")
    assert code(review(STUDENT)) == (403, "FORBIDDEN")
    assert invoke(reports, MINE)[0] == 401


# ---------------------------------------------------------------------- ingest
def test_ingest_creates_a_version_with_hash_snapshots_and_notifications(world):
    upload(world, title="%C3%89tude%20cloud")
    item = versions()[0]
    assert item["version"] == 1 and item["status"] == "UNDER_REVIEW"
    assert item["sha256"] == hashlib.sha256(PDF_BYTES).hexdigest()
    assert (item["title"], item["studentName"], item["teacherName"], item["companyName"],
            item["offerTitle"]) == ("Étude cloud", "Sara Ben Ali", "Ali Trabelsi", "Acme", "Cloud")
    assert item["pendingCompanyId"] == "ent1" and item["pendingTeacherId"] == "ens1"
    assert events() == [("ens1", "REPORT_SUBMITTED", "s1#1"), ("ent1", "REPORT_SUBMITTED", "s1#1")]


def test_repeated_event_creates_nothing_more(world):
    event = upload(world)
    ingest.handler(event, None)
    ingest.handler(event, None)
    assert len(versions()) == 1 and len(events()) == 2


def test_overwriting_the_upload_key_never_changes_a_recorded_version(world):
    upload(world)
    upload(world, body=PDF_BYTES + b"second")
    first, second = versions()
    stored = world["s3"].get_object(Bucket=world["bucket"], Key=first["s3Key"])["Body"].read()
    assert stored == PDF_BYTES and second["version"] == 2


def test_new_version_supersedes_the_previous_one(world):
    upload(world)
    upload(world, name="u2")
    old, new = versions()
    assert "pendingCompanyId" not in old and "pendingTeacherId" not in old
    status, body = invoke(reports, LIST, COMPANY)
    assert [i["version"] for i in body["items"]] == [2]
    assert code(review(COMPANY, version=1)) == (409, "CONFLICT")


def test_concurrent_upload_retries_on_the_next_version(world, monkeypatch):
    upload(world)
    real, calls = report_store.all_versions, []

    def stale_once(student_id):
        calls.append(1)
        return [] if len(calls) == 1 else real(student_id)

    monkeypatch.setattr(report_store, "all_versions", stale_once)
    upload(world, name="u2")
    assert len(calls) == 2
    assert [int(v["version"]) for v in table_of("reports").query(
        KeyConditionExpression=Key("studentId").eq("s1"))["Items"]] == [1, 2]


@pytest.mark.parametrize("body", [b"", b"hello", b"%PDF-" + b"0" * (20 * 1024 * 1024)])
def test_invalid_files_are_deleted_and_create_nothing(world, body):
    upload(world, body=body)
    assert versions() == [] and events() == []
    assert world["s3"].list_objects_v2(Bucket=world["bucket"])["KeyCount"] == 0


def test_ineligible_foreign_and_test_events_are_ignored(world):
    convention("s1", "DRAFT")
    upload(world)
    ingest.handler({"Event": "s3:TestEvent"}, None)
    ingest.handler({"Records": [{"s3": {"bucket": {"name": world["bucket"]},
                                        "object": {"key": "reports/s1/x.pdf"}}}]}, None)
    ingest.handler({"Records": [{"s3": {"bucket": {"name": world["bucket"]},
                                        "object": {"key": "uploads/s1/gone.pdf"}}}]}, None)
    assert versions() == []


# ---------------------------------------------------------------------- review
@pytest.mark.parametrize("first,second", [(COMPANY, TEACHER), (TEACHER, COMPANY)])
def test_validated_only_when_both_approve(world, first, second):
    upload(world)
    status, body = review(first)
    assert status == 200 and body["status"] == "UNDER_REVIEW" and body["version"] == 1
    assert events("REPORT_REVIEWED") == [("s1", "REPORT_REVIEWED", "s1#1")]
    status, body = review(second, comment="Bien")
    assert status == 200 and body["status"] == "VALIDATED"
    assert events("REPORT_VALIDATED") == sorted(
        [("s1", "REPORT_VALIDATED", "s1#1"), (first[0], "REPORT_VALIDATED", "s1#1")])
    item = versions()[0]
    assert "pendingCompanyId" not in item and "pendingTeacherId" not in item


def test_changes_requested_keeps_the_report_unvalidated(world):
    upload(world)
    status, body = review(COMPANY, "CHANGES_REQUESTED", comment="SECRET")
    assert status == 200 and body["status"] == "CHANGES_REQUESTED"
    assert body["companyComment"] == "SECRET"
    status, body = review(TEACHER)
    assert status == 200 and body["status"] == "CHANGES_REQUESTED"
    assert events("REPORT_VALIDATED") == []
    stored = table_of("notificationoutbox").query(
        IndexName="pendingByStatus", KeyConditionExpression=Key("status").eq("PENDING"))["Items"]
    assert "SECRET" not in str(stored)


def test_decided_version_is_a_conflict_without_new_notification(world):
    upload(world)
    review(COMPANY)
    before = events()
    assert code(review(COMPANY)) == (409, "CONFLICT")
    assert events() == before


def test_other_reviewer_deciding_between_read_and_write(world, monkeypatch):
    upload(world)
    real, raced = report_store.get_version, []

    def racing(student_id, version):
        item = real(student_id, version)
        if version == 1 and not raced:
            raced.append(1)
            table_of("reports").update_item(
                Key={"studentId": "s1", "version": 1},
                UpdateExpression="SET teacherDecision = :a REMOVE pendingTeacherId",
                ExpressionAttributeValues={":a": "APPROVED"})
        return item

    monkeypatch.setattr(report_store, "get_version", racing)
    status, body = review(COMPANY)
    assert status == 200 and body["status"] == "VALIDATED"


@pytest.mark.parametrize("body", [
    {}, {"decision": "NO"}, {"decision": "CHANGES_REQUESTED"},
    {"decision": "CHANGES_REQUESTED", "comment": "  "},
    {"decision": "APPROVED", "comment": "x" * 2001}, {"decision": "APPROVED", "x": 1}])
def test_review_validation(world, body):
    upload(world)
    result = invoke(reports, REVIEW, COMPANY, body, {"studentId": "s1", "version": "1"})
    assert code(result) == (400, "VALIDATION_ERROR")


def test_only_the_reviewers_of_the_report_and_existing_versions(world):
    upload(world)
    for user in (("ent2", "ENT"), ("ens2", "ENS", "ETAB1")):
        assert code(review(user)) == (403, "FORBIDDEN")
        assert code(invoke(reports, PDF, user, path={"studentId": "s1", "version": "1"})) == (
            403, "FORBIDDEN")
    assert code(review(COMPANY, version=9)) == (404, "NOT_FOUND")
    assert code(review(COMPANY, version="abc")) == (400, "VALIDATION_ERROR")


# ----------------------------------------------------------------- pdf + lists
def test_pdf_url(world):
    upload(world)
    path = {"studentId": "s1", "version": "1"}
    for user in (STUDENT, COMPANY, TEACHER):
        status, body = invoke(reports, PDF, user, path=path)
        assert status == 200 and body["expiresIn"] == 300 and "/reports/s1/" in body["url"]
    assert code(invoke(reports, PDF, ("s2", "ETU", "ETAB1"), path=path)) == (403, "FORBIDDEN")
    assert code(invoke(reports, PDF, STUDENT, path={"studentId": "s1", "version": "2"})) == (
        404, "NOT_FOUND")


@pytest.mark.parametrize("user", [COMPANY, TEACHER])
def test_lists_paginate_pending_and_latest_per_student(world, user):
    upload(world)
    upload(world, name="u2")
    upload(world, student="s2")
    for query in ({"limit": "1"}, {"limit": "1", "scope": "all"}):
        seen, cursor = [], None
        while True:
            status, body = invoke(reports, LIST, user,
                                  query={**query, **({"cursor": cursor} if cursor else {})})
            assert status == 200
            seen += [(i["studentId"], i["version"]) for i in body["items"]]
            cursor = body["nextCursor"]
            if not cursor:
                break
        assert sorted(seen) == [("s1", 2), ("s2", 1)]


def test_my_reports_and_list_validation(world):
    upload(world)
    upload(world, name="u2")
    status, body = invoke(reports, MINE, STUDENT, query={"limit": "1"})
    assert status == 200 and body["items"][0]["version"] == 2 and "s3Key" not in body["items"][0]
    status, body = invoke(reports, MINE, STUDENT, query={"cursor": body["nextCursor"]})
    assert [i["version"] for i in body["items"]] == [1]
    assert invoke(reports, LIST, COMPANY, query={"pending": "me"})[0] == 200
    for query in ({"scope": "x"}, {"pending": "me", "scope": "all"}, {"limit": "0"},
                  {"cursor": "!!"}):
        assert code(invoke(reports, LIST, COMPANY, query=query)) == (400, "VALIDATION_ERROR")


# ----------------------------------------------------------------------- infra
def test_config_and_cors(world):
    assert "reports" in C.LAMBDAS and len(C.LAMBDAS["reports"]["routes"]) == 5
    assert C.REPORT_INGEST_LAMBDA in C.FUNCTIONS
    assert C.REPORT_UPLOAD_PREFIX == report_store.UPLOAD_PREFIX
    rules = world["s3"].get_bucket_cors(Bucket=world["bucket"])["CORSRules"]
    assert {"POST", "GET"} <= set(rules[0]["AllowedMethods"])


def test_trigger_is_filtered_and_idempotent(world, monkeypatch):
    deploy, permissions = world["deploy"], []

    class Lam:
        class exceptions:
            class ResourceConflictException(Exception):
                pass

        def get_function(self, FunctionName):
            return {"Configuration": {
                "FunctionArn": f"arn:aws:lambda:us-east-1:1:function:{FunctionName}"}}

        def add_permission(self, **kwargs):
            if permissions:
                raise self.exceptions.ResourceConflictException()
            permissions.append(kwargs)

    class S3:
        saved = {}

        def get_bucket_notification_configuration(self, Bucket):
            return {"ResponseMetadata": {}, **self.saved}

        def put_bucket_notification_configuration(self, Bucket, NotificationConfiguration):
            S3.saved = NotificationConfiguration

    fakes = {"lambda": Lam(), "s3": S3()}
    monkeypatch.setattr(deploy, "aws", fakes.__getitem__)
    deploy.ensure_triggers()
    deploy.ensure_triggers()
    [config] = S3.saved["LambdaFunctionConfigurations"]
    assert config["Filter"]["Key"]["FilterRules"] == [{"Name": "prefix", "Value": "uploads/"}]
    assert permissions[0]["Principal"] == "s3.amazonaws.com" and len(permissions) == 1


def test_teardown_removes_queues_alarms_log_groups_and_mappings(world, monkeypatch):
    import teardown
    deploy = world["deploy"]
    deploy.ensure_domain_notification_queue()
    deploy.ensure_domain_notification_alarms()
    cloudwatch = boto3.client("cloudwatch")
    assert {a["AlarmName"] for a in cloudwatch.describe_alarms()["MetricAlarms"]} == set(
        C.NOTIFICATION_ALARMS)
    deleted = []

    class Lam:
        def list_event_source_mappings(self, **kwargs):
            return {"EventSourceMappings": [{"UUID": "m1"}]}

        def delete_event_source_mapping(self, UUID):
            deleted.append(UUID)

    real = teardown.aws
    monkeypatch.setattr(teardown, "aws", lambda s: Lam() if s == "lambda" else real(s))
    for _ in range(2):  # safe to run twice
        teardown.delete_event_source_mappings()
        teardown.delete_alarms()
        teardown.delete_log_groups()
        teardown.delete_queues()
    assert deleted == ["m1", "m1"]
    assert cloudwatch.describe_alarms()["MetricAlarms"] == []
    assert boto3.client("logs").describe_log_groups()["logGroups"] == []
    assert not boto3.client("sqs").list_queues().get("QueueUrls")

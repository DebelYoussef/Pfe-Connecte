"""Unit tests for lambdas/applications/handler.py (pytest + moto)."""
import importlib.util
import json
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lambdas"))

from common import auth as authlib  # noqa: E402
from common import db  # noqa: E402
from support import (invoke, read_item, stack, store_application, store_offer,  # noqa: E402
                     store_student, store_user, table_of, walk_keys)

TABLES = ("Users", "Offers", "Applications")
STUDENT, STUDENT2 = "stu-1", "stu-2"
COMPANY, OTHER_COMPANY = "comp-1", "comp-2"


def _load_handler():
    spec = importlib.util.spec_from_file_location(
        "applications_handler", ROOT / "lambdas" / "applications" / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("JWT_SECRET", "unit-test-secret")
    for name in TABLES:
        monkeypatch.setenv(f"TABLE_{name.upper()}", f"pfe-connect-{name}")
    with mock_aws():
        db._resource = None
        db._client = None
        ddb = boto3.client("dynamodb")
        ddb.create_table(
            TableName="pfe-connect-Users", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}])
        ddb.create_table(
            TableName="pfe-connect-Offers", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "offerId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "offerId", "KeyType": "HASH"}])
        ddb.create_table(
            TableName="pfe-connect-Applications", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "studentId", "AttributeType": "S"},
                                  {"AttributeName": "offerId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "studentId", "KeyType": "HASH"},
                       {"AttributeName": "offerId", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "byOffer",
                "KeySchema": [{"AttributeName": "offerId", "KeyType": "HASH"},
                              {"AttributeName": "studentId", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"}}])
        res = boto3.resource("dynamodb")
        res.Table("pfe-connect-Users").put_item(
            Item={"userId": STUDENT, "role": "ETU", "activeCount": 0})
        res.Table("pfe-connect-Users").put_item(
            Item={"userId": STUDENT2, "role": "ETU", "activeCount": 0})
        yield _load_handler()
        db._resource = None
        db._client = None


# ------------------------------------------------------------------ helpers
def _tables():
    res = boto3.resource("dynamodb")
    return {n: res.Table(f"pfe-connect-{n}") for n in TABLES}


def add_offer(offer_id, status="OPEN", company=COMPANY):
    _tables()["Offers"].put_item(
        Item={"offerId": offer_id, "companyId": company, "title": "T", "status": status})


def seed_application(offer_id, status, student=STUDENT, company=COMPANY, active_count=None):
    t = _tables()
    t["Applications"].put_item(Item={
        "studentId": student, "offerId": offer_id, "companyId": company,
        "status": status, "createdAt": "2026-10-01T00:00:00Z",
        "updatedAt": "2026-10-01T00:00:00Z"})
    if active_count is not None:
        t["Users"].update_item(Key={"userId": student},
                               UpdateExpression="SET activeCount = :n",
                               ExpressionAttributeValues={":n": active_count})


def active_count(student=STUDENT):
    item = _tables()["Users"].get_item(Key={"userId": student}, ConsistentRead=True)["Item"]
    return int(item["activeCount"])


def stored_status(offer_id, student=STUDENT):
    item = _tables()["Applications"].get_item(
        Key={"studentId": student, "offerId": offer_id}, ConsistentRead=True)["Item"]
    return item["status"]


def call(h, route, uid, role, path=None, body=None, query=None):
    token = authlib.sign_token({"sub": uid, "role": role})
    event = {
        "routeKey": route,
        "headers": {"Authorization": f"Bearer {token}"},
        "pathParameters": path or {},
        "queryStringParameters": query,
        "requestContext": {"requestId": "req-1"},
    }
    if body is not None:
        event["body"] = json.dumps(body)
    resp = h.handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def apply(h, offer_id, student=STUDENT):
    return call(h, "POST /v1/offers/{id}/applications", student, "ETU", {"id": offer_id})


def patch(h, offer_id, student_id, action, uid, role):
    return call(h, "PATCH /v1/applications/{offerId}/{studentId}", uid, role,
                {"offerId": offer_id, "studentId": student_id}, {"action": action})


# -------------------------------------------------------------------- apply
def test_apply_success_increments_active_count(env):
    add_offer("o1")
    status, body = apply(env, "o1")
    assert status == 201
    assert body["studentId"] == STUDENT and body["offerId"] == "o1"
    assert body["status"] == "PENDING" and body["companyId"] == COMPANY
    assert active_count() == 1
    assert stored_status("o1") == "PENDING"


def test_sixth_application_is_rejected(env):
    for i in range(6):
        add_offer(f"o{i}")
    for i in range(5):
        assert apply(env, f"o{i}")[0] == 201
    status, body = apply(env, "o5")
    assert status == 409
    assert body["error"]["code"] == "APPLICATION_LIMIT"
    assert active_count() == 5
    assert "Item" not in _tables()["Applications"].get_item(
        Key={"studentId": STUDENT, "offerId": "o5"})


def test_duplicate_application_is_rejected(env):
    add_offer("o1")
    assert apply(env, "o1")[0] == 201
    status, body = apply(env, "o1")
    assert status == 409
    assert body["error"]["code"] == "ALREADY_APPLIED"
    assert active_count() == 1


def test_apply_to_closed_offer_fails(env):
    add_offer("o1", status="CLOSED")
    status, body = apply(env, "o1")
    assert status == 409
    assert body["error"]["code"] == "OFFER_NOT_OPEN"
    assert active_count() == 0


def test_apply_to_unknown_offer_is_404(env):
    assert apply(env, "nope")[0] == 404


def test_company_cannot_apply(env):
    add_offer("o1")
    status, _ = call(env, "POST /v1/offers/{id}/applications", COMPANY, "ENT", {"id": "o1"})
    assert status == 403


# ------------------------------------------------------------------- status
def test_company_rejects_and_active_count_decrements(env):
    add_offer("o1")
    apply(env, "o1")
    status, body = patch(env, "o1", STUDENT, "reject", COMPANY, "ENT")
    assert status == 200 and body["status"] == "REJECTED"
    assert active_count() == 0


def test_student_withdraws(env):
    add_offer("o1")
    apply(env, "o1")
    status, body = patch(env, "o1", STUDENT, "withdraw", STUDENT, "ETU")
    assert status == 200 and body["status"] == "WITHDRAWN"
    assert active_count() == 0


def test_student_declines_accepted_application(env):
    add_offer("o1")
    seed_application("o1", "ACCEPTED", active_count=1)
    status, body = patch(env, "o1", STUDENT, "decline", STUDENT, "ETU")
    assert status == 200 and body["status"] == "DECLINED"
    assert active_count() == 0


def test_another_company_gets_403(env):
    add_offer("o1")
    apply(env, "o1")
    status, _ = patch(env, "o1", STUDENT, "reject", OTHER_COMPANY, "ENT")
    assert status == 403
    assert stored_status("o1") == "PENDING" and active_count() == 1
    status, _ = call(env, "GET /v1/offers/{id}/applications", OTHER_COMPANY, "ENT", {"id": "o1"})
    assert status == 403


def test_student_cannot_touch_another_students_application(env):
    add_offer("o1")
    apply(env, "o1")
    status, _ = patch(env, "o1", STUDENT, "withdraw", STUDENT2, "ETU")
    assert status == 403
    assert stored_status("o1") == "PENDING"


def test_wrong_role_for_action_is_403(env):
    add_offer("o1")
    apply(env, "o1")
    assert patch(env, "o1", STUDENT, "withdraw", COMPANY, "ENT")[0] == 403
    assert patch(env, "o1", STUDENT, "accept", STUDENT, "ETU")[0] == 403


def test_invalid_transition_is_409(env):
    add_offer("o1")
    apply(env, "o1")
    # PENDING cannot go straight to IN_PROGRESS
    status, body = patch(env, "o1", STUDENT, "in_progress", COMPANY, "ENT")
    assert status == 409 and body["error"]["code"] == "INVALID_TRANSITION"
    # a rejected application is final and must not decrement twice
    assert patch(env, "o1", STUDENT, "reject", COMPANY, "ENT")[0] == 200
    assert patch(env, "o1", STUDENT, "accept", COMPANY, "ENT")[0] == 409
    assert patch(env, "o1", STUDENT, "withdraw", STUDENT, "ETU")[0] == 409
    assert active_count() == 0
    # a student cannot decline before acceptance
    add_offer("o2")
    apply(env, "o2")
    assert patch(env, "o2", STUDENT, "decline", STUDENT, "ETU")[0] == 409
    assert active_count() == 1


def test_company_progression_and_confirm_not_handled(env):
    add_offer("o1")
    seed_application("o1", "VIEWED", active_count=1)
    status, body = patch(env, "o1", STUDENT, "in_progress", COMPANY, "ENT")
    assert status == 200 and body["status"] == "IN_PROGRESS"
    status, body = patch(env, "o1", STUDENT, "accept", COMPANY, "ENT")
    assert status == 200 and body["status"] == "ACCEPTED"
    assert active_count() == 1  # still active
    assert patch(env, "o1", STUDENT, "confirm", STUDENT, "ETU")[0] == 400
    assert stored_status("o1") == "ACCEPTED"


def test_bad_action_and_unknown_field_are_400(env):
    add_offer("o1")
    apply(env, "o1")
    assert patch(env, "o1", STUDENT, "explode", COMPANY, "ENT")[0] == 400
    status, _ = call(env, "PATCH /v1/applications/{offerId}/{studentId}", COMPANY, "ENT",
                     {"offerId": "o1", "studentId": STUDENT},
                     {"action": "reject", "status": "ACCEPTED"})
    assert status == 400


# -------------------------------------------------------------------- lists
def test_list_mine_with_pagination(env):
    for i in range(3):
        add_offer(f"o{i}")
        apply(env, f"o{i}")
    status, page = call(env, "GET /v1/students/me/applications", STUDENT, "ETU",
                        query={"limit": "2"})
    assert status == 200 and len(page["items"]) == 2 and page["nextCursor"]
    status, page2 = call(env, "GET /v1/students/me/applications", STUDENT, "ETU",
                         query={"limit": "2", "cursor": page["nextCursor"]})
    assert status == 200 and len(page2["items"]) == 1
    seen = {i["offerId"] for i in page["items"] + page2["items"]}
    assert seen == {"o0", "o1", "o2"}


def test_list_for_offer_marks_pending_as_viewed(env):
    add_offer("o1")
    apply(env, "o1", STUDENT)
    apply(env, "o1", STUDENT2)
    status, page = call(env, "GET /v1/offers/{id}/applications", COMPANY, "ENT", {"id": "o1"})
    assert status == 200 and len(page["items"]) == 2
    assert all(i["status"] == "VIEWED" and "viewedAt" in i for i in page["items"])
    assert stored_status("o1") == "VIEWED"
    assert active_count() == 1  # VIEWED is still active


def test_forged_cursor_is_rejected(env):
    import base64
    cursor = base64.urlsafe_b64encode(
        json.dumps({"studentId": STUDENT2, "offerId": "o1"}).encode()).decode()
    status, _ = call(env, "GET /v1/students/me/applications", STUDENT, "ETU",
                     query={"cursor": cursor})
    assert status == 400


# ======================================== snapshot, summary, candidate CV and profile
applications = _load_handler()
CO = ("co1", "ENT")
STU = ("s1", "ETU")
SNAPSHOT = {"offerTitle", "companyName", "studentName", "specialty", "skills", "gouvernorat",
            "etab", "cvAvailable"}


def setup_basic(**student):
    store_user("co1", "ENT", companyName="Acme", email="hr@acme.tn")
    store_offer("o1", "co1", title="Chatbot santé", companyName="Acme")
    return store_student("s1", email="sara@secret.tn", phone="+21620000000", **student)


# ------------------------------------------------------------------- apply
def test_apply_copies_the_snapshot_and_never_email_or_phone(stack):
    setup_basic(cvUploadedAt="2026-10-01T00:00:00Z", cvFileName="cv.pdf", cvSize=10)
    status, body = invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "o1"})
    assert status == 201
    assert body["offerTitle"] == "Chatbot santé" and body["companyName"] == "Acme"
    assert body["studentName"] == "Sara Ben Ali" and body["specialty"] == "genie-logiciel"
    assert body["skills"] == ["aws", "python"] and body["gouvernorat"] == "Tunis"
    assert body["etab"] == "ETAB1" and body["cvAvailable"] is True
    stored = read_item("applications", studentId="s1", offerId="o1")
    assert SNAPSHOT <= set(stored)
    dump = json.dumps(stored, default=str) + json.dumps(body)
    assert "sara@secret.tn" not in dump and "+2162" not in dump
    assert not {"email", "phone", "passwordHash"} & set(stored)
    assert read_item("users", userId="s1")["activeCount"] == 1  # same transaction


def test_apply_cv_available_false_without_cv_and_skills_omitted_when_none(stack):
    setup_basic()
    table_of("users").update_item(Key={"userId": "s1"}, UpdateExpression="REMOVE skills")
    body = invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "o1"})[1]
    assert body["cvAvailable"] is False and body["skills"] == []
    assert "skills" not in read_item("applications", studentId="s1", offerId="o1")


def test_apply_company_name_falls_back_to_company_profile_for_legacy_offer(stack):
    store_user("co1", "ENT", companyName="Acme")
    store_offer("o1", "co1")  # legacy: no companyName
    store_student("s1")
    body = invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "o1"})[1]
    assert body["companyName"] == "Acme"


def test_apply_conflicts_are_unchanged(stack):
    setup_basic()
    path = {"id": "o1"}
    assert invoke(applications, "POST /v1/offers/{id}/applications", STU, path=path)[0] == 201
    status, err = invoke(applications, "POST /v1/offers/{id}/applications", STU, path=path)
    assert status == 409 and err["error"]["code"] == "ALREADY_APPLIED"
    table_of("users").update_item(Key={"userId": "s1"}, UpdateExpression="SET activeCount = :n",
                             ExpressionAttributeValues={":n": 5})
    store_offer("o2", "co1")
    status, err = invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "o2"})
    assert status == 409 and err["error"]["code"] == "APPLICATION_LIMIT"
    assert read_item("applications", studentId="s1", offerId="o2") is None


def test_unknown_offer_is_404_with_reason(stack):
    setup_basic()
    status, err = invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "nope"})
    assert status == 404 and err["error"]["details"]["reason"] == "OFFER_NOT_FOUND"


# -------------------------------------------------------------------- lists
def test_student_and_company_lists_and_update_carry_the_snapshot(stack):
    setup_basic()
    invoke(applications, "POST /v1/offers/{id}/applications", STU, path={"id": "o1"})
    mine = invoke(applications, "GET /v1/students/me/applications", STU)[1]["items"][0]
    assert SNAPSHOT <= set(mine) and mine["offerTitle"] == "Chatbot santé"
    received = invoke(applications, "GET /v1/offers/{id}/applications", CO, path={"id": "o1"})[1]["items"][0]
    assert SNAPSHOT <= set(received) and received["status"] == "VIEWED"
    assert "email" not in received and "phone" not in received
    status, updated = invoke(applications, "PATCH /v1/applications/{offerId}/{studentId}", CO,
                           {"action": "accept"}, path={"offerId": "o1", "studentId": "s1"})
    assert status == 200 and updated["status"] == "ACCEPTED" and SNAPSHOT <= set(updated)


def test_legacy_application_without_snapshot_still_serializes(stack):
    store_application("s1", "o1", "co1")
    item = invoke(applications, "GET /v1/students/me/applications", STU)[1]["items"][0]
    assert item["cvAvailable"] is False and item["skills"] == []


# ------------------------------------------------------------------ summary
def test_summary_counts_per_offer_without_side_effect(stack):
    store_offer("oA", "co1", createdAt="2026-09-01T00:00:00Z")
    store_offer("oB", "co1", createdAt="2026-09-02T00:00:00Z")  # no application
    store_offer("oC", "co1", createdAt="2026-09-03T00:00:00Z", status="CLOSED")
    store_offer("oX", "co2")  # another company
    for sid, st in (("s1", "PENDING"), ("s2", "VIEWED"), ("s3", "ACCEPTED"), ("s4", "REJECTED")):
        store_application(sid, "oA", "co1", st)
    store_application("s1", "oC", "co1", "PENDING")
    store_application("s1", "oX", "co2", "PENDING")
    before = table_of("applications").scan()["Items"]
    status, body = invoke(applications, "GET /v1/applications/summary", CO)
    assert status == 200
    assert body["perOffer"] == [  # newest first, every offer listed
        {"offerId": "oC", "total": 1, "toProcess": 1},
        {"offerId": "oB", "total": 0, "toProcess": 0},
        {"offerId": "oA", "total": 4, "toProcess": 2}]
    assert body["toProcessTotal"] == 3
    assert table_of("applications").scan()["Items"] == before  # nothing changed, no VIEWED


def test_summary_is_for_companies_only_and_empty_without_offers(stack):
    assert invoke(applications, "GET /v1/applications/summary", STU)[0] == 403
    assert invoke(applications, "GET /v1/applications/summary", ("none", "ENT"))[1] == {
        "toProcessTotal": 0, "perOffer": []}


# ------------------------------------------------------------------- cv-url
CV_ROUTE = "GET /v1/applications/{offerId}/{studentId}/cv-url"
PATH = {"offerId": "o1", "studentId": "s1"}


@pytest.mark.parametrize("status", ["PENDING", "ACCEPTED", "WITHDRAWN", "REJECTED", "DECLINED"])
def test_cv_url_any_application_status_gives_access(stack, status):
    setup_basic(cvUploadedAt="2026-10-01T00:00:00Z")
    store_application("s1", "o1", "co1", status)
    code, body = invoke(applications, CV_ROUTE, CO, path=PATH)
    assert code == 200 and body["expiresIn"] == 300
    assert "cvs/s1/cv.pdf" in body["url"] and "X-Amz-Expires=300" in body["url"]
    assert read_item("applications", studentId="s1", offerId="o1")["status"] == status  # no VIEWED


def test_cv_url_error_rules(stack):
    setup_basic()
    store_application("s1", "o1", "co1")
    code, err = invoke(applications, CV_ROUTE, CO, path=PATH)  # no cvUploadedAt
    assert code == 404 and err["error"]["code"] == "CV_NOT_FOUND"
    assert err["error"]["details"]["reason"] == "CV_NOT_FOUND"
    code, err = invoke(applications, CV_ROUTE, CO, path={"offerId": "zz", "studentId": "s1"})
    assert code == 404 and err["error"]["code"] == "NOT_FOUND"
    assert err["error"]["details"]["reason"] == "OFFER_NOT_FOUND"
    code, err = invoke(applications, CV_ROUTE, CO, path={"offerId": "o1", "studentId": "other"})
    assert code == 404 and err["error"]["details"]["reason"] == "APPLICATION_NOT_FOUND"
    assert invoke(applications, CV_ROUTE, ("co2", "ENT"), path=PATH)[0] == 403  # not the owner
    assert invoke(applications, CV_ROUTE, STU, path=PATH)[0] == 403  # not a company


def test_cv_url_is_live_deleted_cv_is_404(stack):
    setup_basic(cvUploadedAt="2026-10-01T00:00:00Z")
    store_application("s1", "o1", "co1")
    assert invoke(applications, CV_ROUTE, CO, path=PATH)[0] == 200
    table_of("users").update_item(Key={"userId": "s1"}, UpdateExpression="REMOVE cvUploadedAt")
    assert invoke(applications, CV_ROUTE, CO, path=PATH)[0] == 404


# ---------------------------------------------------------------- profile
PROFILE = "GET /v1/applications/{offerId}/{studentId}/profile"
ALLOWED_TOP = {"studentId", "firstName", "lastName", "etab", "institutionName", "department",
               "specialty", "gouvernorat", "skills", "bio", "links", "cv", "application"}
FORBIDDEN = {"email", "passwordHash", "createdAt_user", "cvKey", "activeCount", "conventionId",
             "phone", "gsiAll", "sansStageEtab", "role", "userId", "cvFileName", "cvSize",
             "cvUploadedAt", "stageEtab", "lastJournal", "expertise", "companyId", "offerId"}


def full_student():
    store_user("co1", "ENT", companyName="Acme")
    store_offer("o1", "co1")
    table_of("reference").put_item(Item={"type": "ETAB", "id": "ETAB1", "name": "Institut A"})
    return store_student(
        "s1", email="sara@secret.tn", phone="+21620000000", cvKey="cvs/s1/legacy.pdf",
        cvFileName="Sara CV.pdf", cvSize=1234, cvUploadedAt="2026-10-01T00:00:00Z",
        conventionId="conv-1", stageEtab="ETAB1", lastJournal="2026-10-02",
        bio="Hello", links={"linkedin": "https://www.linkedin.com/in/sara", "twitter": "https://x.com/s"})


@pytest.mark.parametrize("status", ["PENDING", "VIEWED", "IN_PROGRESS", "ACCEPTED", "CONFIRMED"])
def test_profile_allowed_statuses(stack, status):
    full_student()
    store_application("s1", "o1", "co1", status)
    code, body = invoke(applications, PROFILE, CO, path=PATH)
    assert code == 200
    assert body["application"] == {"status": status, "createdAt": "2026-09-11T10:00:00Z"}
    assert body["firstName"] == "Sara" and body["institutionName"] == "Institut A"
    assert body["cv"] == {"fileName": "Sara CV.pdf", "size": 1234,
                          "uploadedAt": "2026-10-01T00:00:00Z"}
    assert body["links"] == {"linkedin": "https://www.linkedin.com/in/sara"}  # whitelist of keys
    assert body["skills"] == ["aws", "python"] and body["bio"] == "Hello"


@pytest.mark.parametrize("status", ["REJECTED", "DECLINED", "WITHDRAWN"])
def test_profile_refused_when_application_ended(stack, status):
    full_student()
    store_application("s1", "o1", "co1", status)
    code, err = invoke(applications, PROFILE, CO, path=PATH)
    assert code == 403 and err["error"]["code"] == "PROFILE_ACCESS_ENDED"
    assert err["error"]["details"] == {"status": status}


def test_profile_never_leaks_forbidden_keys_or_values(stack):
    user = full_student()
    store_application("s1", "o1", "co1")
    body = invoke(applications, PROFILE, CO, path=PATH)[1]
    assert set(body) <= ALLOWED_TOP
    keys = set(walk_keys(body))
    assert not keys & (FORBIDDEN - {"createdAt_user"})
    assert keys <= ALLOWED_TOP | {"status", "createdAt", "fileName", "size", "uploadedAt",
                                  "linkedin", "github", "portfolio"}
    dump = json.dumps(body)
    for secret in (user["email"], user["passwordHash"], "+21620000000", "cvs/", "legacy.pdf",
                   "conv-1", "twitter", "2026-09-01T00:00:00Z"):
        assert secret not in dump, secret


def test_profile_has_no_side_effect(stack):
    full_student()
    store_application("s1", "o1", "co1")
    before = {n: table_of(n).scan()["Items"] for n in ("applications", "users", "offers", "reference")}
    assert invoke(applications, PROFILE, CO, path=PATH)[0] == 200
    assert {n: table_of(n).scan()["Items"] for n in before} == before
    stored = read_item("applications", studentId="s1", offerId="o1")
    assert stored["status"] == "PENDING" and "viewedAt" not in stored


def test_profile_access_rules_and_404s(stack):
    full_student()
    store_application("s1", "o1", "co1")
    assert invoke(applications, PROFILE, ("co2", "ENT"), path=PATH)[0] == 403  # non-owner
    assert invoke(applications, PROFILE, STU, path=PATH)[0] == 403  # not a company
    code, err = invoke(applications, PROFILE, CO, path={"offerId": "o1", "studentId": "ghost"})
    assert code == 404 and err["error"]["details"]["reason"] == "APPLICATION_NOT_FOUND"
    code, err = invoke(applications, PROFILE, ("co2", "ENT"), path={"offerId": "o1", "studentId": "ghost"})
    assert code == 404  # a missing application is 404 even for another company
    store_application("gone", "o1", "co1")
    code, err = invoke(applications, PROFILE, CO, path={"offerId": "o1", "studentId": "gone"})
    assert code == 404 and err["error"]["details"]["reason"] == "STUDENT_NOT_FOUND"


def test_profile_defaults_live_values_and_missing_institution(stack):
    store_user("co1", "ENT", companyName="Acme")
    store_offer("o1", "co1")
    store_student("s1")
    table_of("users").update_item(Key={"userId": "s1"}, UpdateExpression="REMOVE skills")
    store_application("s1", "o1", "co1", studentName="Old Name")
    body = invoke(applications, PROFILE, CO, path=PATH)[1]
    assert (body["skills"], body["bio"], body["links"], body["cv"]) == ([], "", {}, None)
    assert "institutionName" not in body  # no ETAB item
    assert body["firstName"] == "Sara"  # live, not the application snapshot

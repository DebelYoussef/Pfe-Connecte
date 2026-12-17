import importlib.util
import json
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

LAMBDAS = Path(__file__).resolve().parents[2] / "lambdas"
sys.path.insert(0, str(LAMBDAS))

from common import db  # noqa: E402
from support import claims_event, ensure_profile, token_for  # noqa: E402

_spec = importlib.util.spec_from_file_location("offers_handler", LAMBDAS / "offers" / "handler.py")
offers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(offers)

OFFER = {
    "title": "Stage IA",
    "description": "Build a RAG pipeline for legal documents",
    "skills": ["Python", "Machine Learning"],
    "keywords": ["Données", "IA"],
    "gouvernorat": "Tunis",
    "durationWeeks": 12,
}


@pytest.fixture
def ddb(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("TABLE_OFFERS", "pfe-connect-Offers")
    monkeypatch.setenv("TABLE_USERS", "pfe-connect-Users")  # create reads the caller's companyName
    monkeypatch.setenv("TABLE_REFERENCE", "pfe-connect-Reference")  # identity resolution (ALIAS, EMAIL)
    db._resource = None
    db._client = None
    with mock_aws():
        def gsi(name, pk, sk):
            return {"IndexName": name,
                    "KeySchema": [{"AttributeName": pk, "KeyType": "HASH"},
                                  {"AttributeName": sk, "KeyType": "RANGE"}],
                    "Projection": {"ProjectionType": "ALL"}}

        boto3.client("dynamodb").create_table(
            TableName="pfe-connect-Offers",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "offerId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in
                                  ("offerId", "companyId", "createdAt", "status", "gouvernoratCreatedAt")],
            GlobalSecondaryIndexes=[gsi("byCompany", "companyId", "createdAt"),
                                    gsi("openByRegion", "status", "gouvernoratCreatedAt")],
        )
        boto3.client("dynamodb").create_table(
            TableName="pfe-connect-Users",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}],
        )
        boto3.client("dynamodb").create_table(
            TableName="pfe-connect-Reference",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "type", "KeyType": "HASH"},
                       {"AttributeName": "id", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "type", "AttributeType": "S"},
                                  {"AttributeName": "id", "AttributeType": "S"}],
        )
        users = boto3.resource("dynamodb").Table("pfe-connect-Users")
        users.put_item(Item={"userId": "ent-1", "role": "ENT", "companyName": "Acme"})
        users.put_item(Item={"userId": "ent-2", "role": "ENT", "companyName": "Beta"})
        yield boto3.resource("dynamodb").Table("pfe-connect-Offers")
    db._resource = None
    db._client = None


def tok(role, sub):
    return token_for(sub, role)


def call(route, token=None, body=None, path=None, query=None, profile=True):
    if profile:
        ensure_profile(token)
    event = {
        "routeKey": route,
        "headers": {},
        "pathParameters": path,
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"requestId": "test-request", **claims_event(token)},
    }
    res = offers.handler(event, None)
    return res["statusCode"], json.loads(res["body"])


def make_offer(token, **overrides):
    status, body = call("POST /v1/offers", token, {**OFFER, **overrides})
    assert status == 201, body
    return body


def patch(token, offer_id, body):
    return call("PATCH /v1/offers/{id}", token, body, path={"id": offer_id})


def test_create_offer_success(ddb):
    status, body = call("POST /v1/offers", tok("ENT", "ent-1"), OFFER)
    assert status == 201
    assert body["companyId"] == "ent-1"
    assert body["status"] == "OPEN"
    assert body["similar"] == []
    assert body["skills"] == ["machine learning", "python"]
    assert body["keywords"] == ["donnees", "ia"]
    assert body["durationWeeks"] == 12
    assert "gouvernoratCreatedAt" not in body

    item = ddb.get_item(Key={"offerId": body["offerId"]})["Item"]
    assert item["skills"] == {"machine learning", "python"}
    assert item["gouvernoratCreatedAt"] == f"Tunis#{body['createdAt']}"


def test_student_cannot_create(ddb):
    status, body = call("POST /v1/offers", tok("ETU", "stu-1"), OFFER)
    assert status == 403
    assert body["error"]["code"] == "FORBIDDEN"
    assert ddb.scan()["Items"] == []


def test_list_open_offers(ddb):
    ent, stu = tok("ENT", "ent-1"), tok("ETU", "stu-1")
    tunis = make_offer(ent, gouvernorat="Tunis")
    sfax = make_offer(ent, gouvernorat="Sfax")
    closed = make_offer(ent, gouvernorat="Tunis")
    assert patch(ent, closed["offerId"], {"status": "CLOSED"})[0] == 200

    status, page = call("GET /v1/offers", stu)
    assert status == 200
    assert {o["offerId"] for o in page["items"]} == {tunis["offerId"], sfax["offerId"]}
    assert page["nextCursor"] is None

    status, page = call("GET /v1/offers", stu, query={"gouvernorat": "Tunis"})
    assert [o["offerId"] for o in page["items"]] == [tunis["offerId"]]


def test_list_pagination(ddb):
    ent, stu = tok("ENT", "ent-1"), tok("ETU", "stu-1")
    a = make_offer(ent, gouvernorat="Tunis")
    b = make_offer(ent, gouvernorat="Sfax")

    status, first = call("GET /v1/offers", stu, query={"limit": "1"})
    assert status == 200 and len(first["items"]) == 1 and first["nextCursor"]
    status, second = call("GET /v1/offers", stu, query={"limit": "1", "cursor": first["nextCursor"]})
    assert status == 200 and len(second["items"]) == 1
    assert {first["items"][0]["offerId"], second["items"][0]["offerId"]} == {a["offerId"], b["offerId"]}

    assert call("GET /v1/offers", stu, query={"cursor": "%%%"})[0] == 400
    assert call("GET /v1/offers", stu, query={"limit": "abc"})[0] == 400


def test_company_lists_own_offers_with_mine(ddb):
    ent1, ent2 = tok("ENT", "ent-1"), tok("ENT", "ent-2")
    open_offer = make_offer(ent1)
    closed = make_offer(ent1, gouvernorat="Sfax")
    make_offer(ent2)
    patch(ent1, closed["offerId"], {"status": "CLOSED"})

    status, page = call("GET /v1/offers", ent1, query={"mine": "true"})
    assert status == 200
    assert {o["offerId"] for o in page["items"]} == {open_offer["offerId"], closed["offerId"]}


def test_patch_by_owner(ddb):
    ent = tok("ENT", "ent-1")
    offer = make_offer(ent)

    status, body = patch(ent, offer["offerId"], {
        "title": "Stage IA v2", "skills": ["Docker"], "gouvernorat": "Sfax", "status": "CLOSED"})
    assert status == 200
    assert body["title"] == "Stage IA v2"
    assert body["status"] == "CLOSED"
    assert body["skills"] == ["docker"]
    assert body["gouvernorat"] == "Sfax"

    item = ddb.get_item(Key={"offerId": offer["offerId"]})["Item"]
    assert item["gouvernoratCreatedAt"] == f"Sfax#{offer['createdAt']}"
    assert call("GET /v1/offers/{id}", tok("ETU", "stu-1"), path={"id": offer["offerId"]})[1]["title"] == "Stage IA v2"


def test_patch_by_another_company_is_forbidden(ddb):
    offer = make_offer(tok("ENT", "ent-1"))
    status, body = patch(tok("ENT", "ent-2"), offer["offerId"], {"title": "Hijacked"})
    assert status == 403
    assert body["error"]["code"] == "FORBIDDEN"
    assert ddb.get_item(Key={"offerId": offer["offerId"]})["Item"]["title"] == OFFER["title"]


def test_invalid_status_change_is_conflict(ddb):
    ent = tok("ENT", "ent-1")
    offer = make_offer(ent)
    assert patch(ent, offer["offerId"], {"status": "FILLED"})[0] == 200

    status, body = patch(ent, offer["offerId"], {"status": "OPEN"})  # FILLED is final
    assert status == 409
    assert body["error"]["code"] == "CONFLICT"
    assert ddb.get_item(Key={"offerId": offer["offerId"]})["Item"]["status"] == "FILLED"

    assert patch(ent, offer["offerId"], {"status": "DONE"})[0] == 400


def test_unknown_offer_is_404(ddb):
    missing = "00000000-0000-4000-8000-000000000000"
    assert call("GET /v1/offers/{id}", tok("ETU", "stu-1"), path={"id": missing})[0] == 404
    status, body = patch(tok("ENT", "ent-1"), missing, {"title": "x"})
    assert status == 404
    assert body["error"]["code"] == "NOT_FOUND"


def test_recommendations_stub(ddb):
    assert call("GET /v1/students/me/recommendations", tok("ETU", "stu-1")) == (200, {"items": []})
    assert call("GET /v1/students/me/recommendations", tok("ENT", "ent-1"))[0] == 403


# ======================================== workMode, companyName snapshot, legacy offers
def users_table():
    return boto3.resource("dynamodb").Table("pfe-connect-Users")


def raw_offer(table, offer_id, company_id, created="2026-09-10T10:00:00Z", gouvernorat="Tunis", **attrs):
    """An offer written straight into the table (legacy shapes, fixed dates)."""
    table.put_item(Item={
        "offerId": offer_id, "companyId": company_id, "title": offer_id, "description": "d",
        "skills": {"python"}, "keywords": {"python"}, "gouvernorat": gouvernorat, "durationWeeks": 12,
        "status": "OPEN", "similar": [], "createdAt": created,
        "gouvernoratCreatedAt": f"{gouvernorat}#{created}", **attrs})


def offer_ids(page):
    return [o["offerId"] for o in page["items"]]


def test_create_defaults_to_onsite_and_copies_company_name(ddb):
    offer = make_offer(tok("ENT", "ent-1"))
    assert offer["workMode"] == "ONSITE" and offer["companyName"] == "Acme"
    stored = ddb.get_item(Key={"offerId": offer["offerId"]})["Item"]
    assert stored["workMode"] == "ONSITE" and stored["companyName"] == "Acme"


def test_create_accepts_work_mode_and_rejects_unknown_value(ddb):
    ent = tok("ENT", "ent-1")
    assert make_offer(ent, workMode="REMOTE")["workMode"] == "REMOTE"
    status, body = call("POST /v1/offers", ent, {**OFFER, "workMode": "MOON"})
    assert status == 400 and body["error"]["details"]["field"] == "workMode"


def test_company_name_falls_back_to_full_name_then_email(ddb):
    users_table().put_item(Item={"userId": "ent-3", "role": "ENT", "firstName": "Jane",
                                 "lastName": "Doe", "email": "jane@acme.tn"})
    users_table().put_item(Item={"userId": "ent-4", "role": "ENT", "firstName": "", "lastName": "",
                                 "email": "x@y.tn"})
    assert make_offer(tok("ENT", "ent-3"))["companyName"] == "Jane Doe"
    assert make_offer(tok("ENT", "ent-4"))["companyName"] == "x@y.tn"


def test_create_without_a_users_item_is_profile_required(ddb):
    status, body = call("POST /v1/offers", tok("ENT", "ghost"), OFFER, profile=False)
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED"
    assert [i for i in ddb.scan()["Items"] if i["userId"] == "ghost"] == []


def test_company_name_is_a_snapshot(ddb):
    offer = make_offer(tok("ENT", "ent-1"))
    users_table().update_item(Key={"userId": "ent-1"}, UpdateExpression="SET companyName = :n",
                              ExpressionAttributeValues={":n": "Renamed"})
    got = call("GET /v1/offers/{id}", tok("ETU", "stu-1"), path={"id": offer["offerId"]})[1]
    assert got["companyName"] == "Acme"


def test_patch_changes_work_mode_and_validates(ddb):
    ent = tok("ENT", "ent-1")
    offer = make_offer(ent)
    status, body = patch(ent, offer["offerId"], {"workMode": "HYBRID"})
    assert status == 200 and body["workMode"] == "HYBRID" and body["companyName"] == "Acme"
    assert ddb.get_item(Key={"offerId": offer["offerId"]})["Item"]["workMode"] == "HYBRID"
    assert patch(ent, offer["offerId"], {"workMode": "x"})[0] == 400


def test_legacy_offer_reads_as_onsite_everywhere(ddb):
    raw_offer(ddb, "old", "ent-1")  # no workMode, no companyName
    stu = tok("ETU", "stu-1")
    got = call("GET /v1/offers/{id}", stu, path={"id": "old"})[1]
    assert got["workMode"] == "ONSITE" and "companyName" not in got
    assert call("GET /v1/offers", stu)[1]["items"][0]["workMode"] == "ONSITE"


def seed_work_modes(ddb):
    raw_offer(ddb, "a", "ent-1", "2026-09-01T00:00:00Z", workMode="REMOTE")
    raw_offer(ddb, "b", "ent-1", "2026-09-02T00:00:00Z", workMode="HYBRID")
    raw_offer(ddb, "c", "ent-1", "2026-09-03T00:00:00Z")  # legacy: ONSITE
    raw_offer(ddb, "d", "ent-1", "2026-09-04T00:00:00Z", gouvernorat="Sfax", workMode="ONSITE")
    raw_offer(ddb, "e", "ent-2", "2026-09-05T00:00:00Z", workMode="HYBRID", status="CLOSED")


def test_list_filters_by_work_mode_on_open_offers(ddb):
    seed_work_modes(ddb)
    stu = tok("ETU", "stu-1")
    # the index sorts by "<gouvernorat>#<createdAt>" descending: Tunis before Sfax
    assert offer_ids(call("GET /v1/offers", stu, query={"workMode": "ONSITE"})[1]) == ["c", "d"]
    assert offer_ids(call("GET /v1/offers", stu, query={"workMode": "HYBRID"})[1]) == ["b"]
    assert offer_ids(call("GET /v1/offers", stu, query={"workMode": "REMOTE"})[1]) == ["a"]
    both = call("GET /v1/offers", stu, query={"workMode": "ONSITE", "gouvernorat": "Tunis"})[1]
    assert offer_ids(both) == ["c"]
    status, body = call("GET /v1/offers", stu, query={"workMode": "MOON"})
    assert status == 400 and body["error"]["details"]["field"] == "workMode"


def test_list_filters_company_own_offers_of_any_status(ddb):
    seed_work_modes(ddb)
    ent2 = tok("ENT", "ent-2")
    assert offer_ids(call("GET /v1/offers", ent2, query={"mine": "true", "workMode": "HYBRID"})[1]) == ["e"]
    ent1 = tok("ENT", "ent-1")
    page = call("GET /v1/offers", ent1, query={"mine": "true", "workMode": "ONSITE",
                                               "gouvernorat": "Tunis"})[1]
    assert offer_ids(page) == ["c"]


def test_filtered_pages_are_filled_up_to_limit(ddb):
    for n in range(10):  # only every 4th offer matches: a naive page of 2 would often come back short
        raw_offer(ddb, f"o{n}", "ent-1", f"2026-09-{n + 1:02d}T00:00:00Z",
                  workMode="REMOTE" if n % 4 == 0 else "HYBRID")
    stu, got, cursor = tok("ETU", "stu-1"), [], None
    for _ in range(5):
        query = {"workMode": "REMOTE", "limit": "2", **({"cursor": cursor} if cursor else {})}
        page = call("GET /v1/offers", stu, query=query)[1]
        got += offer_ids(page)
        cursor = page["nextCursor"]
        if not cursor:
            break
        assert len(page["items"]) == 2
    assert sorted(got) == ["o0", "o4", "o8"]

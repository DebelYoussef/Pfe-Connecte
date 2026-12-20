"""Recommendations and similar subjects on DynamoDB (moto): common/matching.py, the recommender
Lambda, and their wiring in the offers and auth Lambdas."""
import datetime
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from support import claims_event, ensure_profile, token_for

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lambdas", ROOT / "infra", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import config as C  # noqa: E402  (infra/config.py: the real keys and indexes)
from common import db, matching  # noqa: E402

THIS_YEAR = datetime.date.today().year


def load(name, directory):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lambdas" / directory / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ----------------------------------------------------------------- fixtures
def _create_tables(client):
    for logical, spec in C.TABLES.items():
        attrs = {}

        def key_schema(h, r):
            attrs[h[0]] = h[1]
            schema = [{"AttributeName": h[0], "KeyType": "HASH"}]
            if r:
                attrs[r[0]] = r[1]
                schema.append({"AttributeName": r[0], "KeyType": "RANGE"})
            return schema

        kwargs = {"TableName": C.table_name(logical), "BillingMode": "PAY_PER_REQUEST",
                  "KeySchema": key_schema(spec["hash"], spec["range"])}
        if spec["gsis"]:
            kwargs["GlobalSecondaryIndexes"] = [
                {"IndexName": g["name"], "KeySchema": key_schema(g["hash"], g["range"]),
                 "Projection": {"ProjectionType": "ALL"}} for g in spec["gsis"]]
        kwargs["AttributeDefinitions"] = [{"AttributeName": n, "AttributeType": t}
                                          for n, t in attrs.items()]
        client.create_table(**kwargs)


class Spy:
    """Wraps the DynamoDB resource (Scan forbidden, Queries recorded) and the client
    (transact_write_items recorded or made to fail)."""

    def __init__(self):
        self.queries = []
        self.transactions = []
        self.fail_transaction = False


class _Table:
    def __init__(self, real, spy):
        self._real, self._spy = real, spy

    def scan(self, **kwargs):
        raise AssertionError("Scan is forbidden")

    def query(self, **kwargs):
        self._spy.queries.append((self._real.name, kwargs.get("IndexName")))
        return self._real.query(**kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _Resource:
    def __init__(self, real, spy):
        self._real, self._spy = real, spy

    def Table(self, name):
        return _Table(self._real.Table(name), self._spy)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _Client:
    def __init__(self, real, spy):
        self._real, self._spy = real, spy

    def transact_write_items(self, **kwargs):
        if self._spy.fail_transaction:
            raise ClientError({"Error": {"Code": "TransactionCanceledException",
                                         "Message": "boom"}}, "TransactWriteItems")
        self._spy.transactions.append(kwargs["TransactItems"])
        return self._real.transact_write_items(**kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    for logical in C.TABLES:
        monkeypatch.setenv(f"TABLE_{logical.upper()}", C.table_name(logical))
    db._resource = db._client = None
    with mock_aws():
        _create_tables(boto3.client("dynamodb"))
        spy = Spy()
        db._resource = _Resource(boto3.resource("dynamodb"), spy)
        db._client = _Client(boto3.client("dynamodb"), spy)
        spy.raw = boto3.resource("dynamodb")  # for assertions and set-up, no spy
        yield spy
    db._resource = db._client = None


def put_user(world, user_id, skills, role="ETU", gouvernorat="Tunis"):
    item = {"userId": user_id, "role": role, "gouvernorat": gouvernorat, "email": f"{user_id}@x.t"}
    if skills:
        item["skills"] = set(skills)
    world.raw.Table(C.table_name("Users")).put_item(Item=item)


def put_offer(world, offer_id, skills, status="OPEN", created="2026-09-01T00:00:00Z",
              gouvernorat="Tunis"):
    world.raw.Table(C.table_name("Offers")).put_item(Item={
        "offerId": offer_id, "companyId": "ent-1", "title": f"Offre {offer_id}",
        "description": "d", "skills": set(skills), "keywords": set(skills[:1]),
        "gouvernorat": gouvernorat, "durationWeeks": 12, "status": status,
        "gouvernoratCreatedAt": f"{gouvernorat}#{created}", "similar": [], "createdAt": created})


def stored(world, student_id):
    items = world.raw.Table(C.table_name("Recommendations")).query(
        KeyConditionExpression="studentId = :s",
        ExpressionAttributeValues={":s": student_id})["Items"]
    return sorted(items, key=lambda i: i["rank"])


# ------------------------------------------------------ recompute (recommender)
def test_recompute_stores_the_top_five_in_rank_order(world):
    put_user(world, "stu-1", ["python", "aws"])
    for i in range(8):
        put_offer(world, f"o{i}", ["python", "aws"] if i < 2 else ["python", f"x{i}", f"y{i}"])
    ranked = matching.recompute_recommendations("stu-1")
    rows = stored(world, "stu-1")
    assert [r["rank"] for r in rows] == [1, 2, 3, 4, 5]
    assert [r["offerId"] for r in rows] == [r["offerId"] for r in ranked]
    assert {rows[0]["offerId"], rows[1]["offerId"]} == {"o0", "o1"}
    assert rows[0]["score"] == Decimal("100") and isinstance(rows[0]["score"], Decimal)
    assert rows[0]["computedAt"].endswith("Z")


def test_recompute_replaces_previous_items_in_one_transaction(world):
    put_user(world, "stu-1", ["python"])
    for i in range(6):
        put_offer(world, f"o{i}", ["python"])
    matching.recompute_recommendations("stu-1")
    assert len(world.transactions) == 1 and len(world.transactions[0]) == 5
    assert all("Put" in a for a in world.transactions[0])

    # the profile changes: only 2 offers match now, ranks 3..5 must disappear in the same call
    put_user(world, "stu-1", ["rust"])
    for i in range(2):
        put_offer(world, f"r{i}", ["rust"])
    matching.recompute_recommendations("stu-1")
    assert len(world.transactions) == 2
    kinds = sorted(("Put" if "Put" in a else "Delete") for a in world.transactions[1])
    assert kinds == ["Delete", "Delete", "Delete", "Put", "Put"]
    rows = stored(world, "stu-1")
    assert [r["rank"] for r in rows] == [1, 2]
    assert {r["offerId"] for r in rows} == {"r0", "r1"}


def test_failed_transaction_keeps_the_previous_recommendations(world):
    put_user(world, "stu-1", ["python"])
    put_offer(world, "old", ["python"])
    matching.recompute_recommendations("stu-1")
    before = stored(world, "stu-1")
    put_offer(world, "new", ["python"], created="2026-10-01T00:00:00Z")
    world.fail_transaction = True
    with pytest.raises(ClientError):
        matching.recompute_recommendations("stu-1")
    assert stored(world, "stu-1") == before


def test_recompute_excludes_offers_already_applied_to(world):
    put_user(world, "stu-1", ["python"])
    put_offer(world, "a", ["python"])
    put_offer(world, "b", ["python"])
    world.raw.Table(C.table_name("Applications")).put_item(
        Item={"studentId": "stu-1", "offerId": "a", "status": "PENDING"})
    matching.recompute_recommendations("stu-1")
    assert [r["offerId"] for r in stored(world, "stu-1")] == ["b"]


def test_recompute_never_recommends_closed_offers(world):
    put_user(world, "stu-1", ["python"])
    put_offer(world, "open", ["python"])
    put_offer(world, "closed", ["python"], status="CLOSED")
    matching.recompute_recommendations("stu-1")
    assert [r["offerId"] for r in stored(world, "stu-1")] == ["open"]


def test_recompute_without_skills_clears_the_recommendations(world):
    put_user(world, "stu-1", ["python"])
    put_offer(world, "a", ["python"])
    matching.recompute_recommendations("stu-1")
    assert stored(world, "stu-1")
    put_user(world, "stu-1", [])  # skills removed from the profile
    assert matching.recompute_recommendations("stu-1") == []
    assert stored(world, "stu-1") == []


def test_recompute_ignores_unknown_users_and_non_students(world):
    put_user(world, "ent-9", ["python"], role="ENT")
    put_offer(world, "a", ["python"])
    assert matching.recompute_recommendations("nobody") is None
    assert matching.recompute_recommendations("ent-9") is None
    assert world.transactions == [] and stored(world, "ent-9") == []


def test_recompute_reads_through_keys_and_indexes_only(world):
    put_user(world, "stu-1", ["python"])
    put_offer(world, "a", ["python"])
    matching.recompute_recommendations("stu-1")  # a Scan would raise AssertionError
    assert ("pfe-connect-Offers", "openByRegion") in world.queries
    assert ("pfe-connect-Applications", None) in world.queries


def test_recompute_reads_every_page_of_open_offers(world):
    put_user(world, "stu-1", ["rare"])
    for i in range(130):  # more than two pages of 50
        put_offer(world, f"o{i:03d}", ["common"], created=f"2026-09-{1 + i % 28:02d}T{i % 24:02d}:00:00Z")
    put_offer(world, "target", ["rare"], created="2020-01-01T00:00:00Z")  # the oldest: last page
    matching.recompute_recommendations("stu-1")
    assert [r["offerId"] for r in stored(world, "stu-1")] == ["target"]


# ------------------------------------------------------------- recommender Lambda
def test_recommender_handler_recomputes_for_a_student(world):
    handler = load("recommender_handler", "recommender").handler
    put_user(world, "stu-1", ["python"])
    put_offer(world, "a", ["python"])
    assert handler({"studentId": "stu-1"}, None) == {"updated": True, "count": 1}
    assert [r["offerId"] for r in stored(world, "stu-1")] == ["a"]


@pytest.mark.parametrize("event", [{}, {"studentId": ""}, {"studentId": 5}, None, "x"])
def test_recommender_handler_rejects_a_bad_event_without_raising(world, event):
    handler = load("recommender_handler", "recommender").handler
    assert handler(event, None)["updated"] is False


def test_recommender_handler_skips_non_students(world):
    handler = load("recommender_handler", "recommender").handler
    put_user(world, "ent-9", ["python"], role="ENT")
    assert handler({"studentId": "ent-9"}, None) == {"updated": False, "reason": "not a student"}


def test_recommender_handler_raises_on_aws_errors_so_the_async_call_retries(world):
    handler = load("recommender_handler", "recommender").handler
    put_user(world, "stu-1", ["python"])
    put_offer(world, "a", ["python"])
    world.fail_transaction = True
    with pytest.raises(ClientError):
        handler({"studentId": "stu-1"}, None)


# ----------------------------------------------------------- stored recommendations
def test_stored_recommendations_ordered_with_offer_and_no_forbidden_field(world):
    offers = load("offers_handler", "offers")
    put_user(world, "stu-1", ["python", "aws"])
    put_offer(world, "half", ["python", "docker"])
    put_offer(world, "full", ["python", "aws"])
    matching.recompute_recommendations("stu-1")
    page = matching.stored_recommendations("stu-1", offers.public_offer)
    assert page["nextCursor"] is None
    assert [i["offerId"] for i in page["items"]] == ["full", "half"]
    assert [i["rank"] for i in page["items"]] == [1, 2]
    first = page["items"][0]
    assert set(first) == {"rank", "offerId", "score", "computedAt", "offer"}
    assert first["score"] == 100.0 and isinstance(first["score"], float)
    assert first["offer"]["offerId"] == "full"
    assert "gouvernoratCreatedAt" not in first["offer"]
    json.dumps(page)  # no Decimal or set left: the response must be serializable


def test_stored_recommendations_hide_offers_closed_or_deleted_since(world):
    offers = load("offers_handler", "offers")
    put_user(world, "stu-1", ["python"])
    for oid in ("a", "b", "c"):
        put_offer(world, oid, ["python"])
    matching.recompute_recommendations("stu-1")
    world.raw.Table(C.table_name("Offers")).update_item(
        Key={"offerId": "a"}, UpdateExpression="SET #s = :c",
        ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":c": "CLOSED"})
    world.raw.Table(C.table_name("Offers")).delete_item(Key={"offerId": "b"})
    page = matching.stored_recommendations("stu-1", offers.public_offer)
    assert [i["offerId"] for i in page["items"]] == ["c"]


def test_stored_recommendations_empty_when_nothing_was_computed(world):
    offers = load("offers_handler", "offers")
    assert matching.stored_recommendations("stu-1", offers.public_offer) == {
        "items": [], "nextCursor": None}


def test_stored_recommendations_are_per_student(world):
    offers = load("offers_handler", "offers")
    put_user(world, "stu-1", ["python"])
    put_user(world, "stu-2", ["java"])
    put_offer(world, "py", ["python"])
    put_offer(world, "jv", ["java"])
    matching.recompute_recommendations("stu-1")
    matching.recompute_recommendations("stu-2")
    assert [i["offerId"] for i in matching.stored_recommendations("stu-1", offers.public_offer)["items"]] == ["py"]
    assert [i["offerId"] for i in matching.stored_recommendations("stu-2", offers.public_offer)["items"]] == ["jv"]


# ------------------------------------------------------------- similar subjects
def put_subject(world, year, subject_id, title, description="", **extra):
    world.raw.Table(C.table_name("SubjectsArchive")).put_item(
        Item={"year": year, "subjectId": subject_id, "title": title, "description": description,
              **extra})


NEW_OFFER = {"title": "Chatbot de support client",
             "description": "Assistant conversationnel pour répondre aux clients",
             "skills": ["python"], "keywords": ["chatbot"]}


def test_similar_subjects_finds_archived_subjects_of_the_five_previous_years(world):
    put_subject(world, THIS_YEAR - 1, "recent", "Chatbot pour le support client",
                "Assistant conversationnel pour répondre aux clients")
    put_subject(world, THIS_YEAR - 5, "oldest", "Chatbot du support client",
                "Assistant conversationnel pour répondre aux clients")
    put_subject(world, THIS_YEAR - 6, "too-old", "Chatbot du support client",
                "Assistant conversationnel pour répondre aux clients")
    put_subject(world, THIS_YEAR, "current-year", "Chatbot du support client",
                "Assistant conversationnel pour répondre aux clients")
    put_subject(world, THIS_YEAR - 2, "other", "Supervision réseau", "Zabbix")
    found = matching.similar_subjects(NEW_OFFER)
    assert {f["subjectId"] for f in found} == {"recent", "oldest"}
    assert all(isinstance(f["score"], Decimal) and 0 < f["score"] <= 1 for f in found)
    assert world.queries.count(("pfe-connect-SubjectsArchive", None)) == 5  # one Query per year


def test_similar_subjects_empty_archive_or_empty_offer(world):
    assert matching.similar_subjects(NEW_OFFER) == []
    put_subject(world, THIS_YEAR - 1, "s", "Chatbot", "")
    assert matching.similar_subjects({}) == []


def test_similar_subjects_never_raises_when_the_archive_is_unreadable(world, monkeypatch):
    logged = []

    class Log:
        def warn(self, message, **fields):
            logged.append((message, fields))

    monkeypatch.delenv("TABLE_SUBJECTSARCHIVE")
    assert matching.similar_subjects(NEW_OFFER, Log()) == []
    assert logged and logged[0][0] == "similar_subjects_failed"
    assert matching.similar_subjects(NEW_OFFER) == []  # and without a logger


# ------------------------------------------------- wiring in the offers Lambda
def _token(role, sub):
    return token_for(sub, role)


def _call(module, route, token, body=None, path=None):
    ensure_profile(token)
    event = {"routeKey": route, "headers": {},
             "pathParameters": path or {}, "queryStringParameters": None,
             "body": json.dumps(body) if body is not None else None,
             "requestContext": {"requestId": "test-request", **claims_event(token)}}
    res = module.handler(event, None)
    return res["statusCode"], json.loads(res["body"])


OFFER_BODY = {"title": "Chatbot de support client",
              "description": "Assistant conversationnel pour répondre aux clients",
              "skills": ["Python"], "keywords": ["IA"], "gouvernorat": "Tunis", "durationWeeks": 12}


def test_create_offer_returns_and_stores_the_similar_warning(world):
    offers = load("offers_handler", "offers")
    world.raw.Table(C.table_name("Users")).put_item(
        Item={"userId": "ent-1", "role": "ENT", "email": "ent-1@pfe.test",
              "companyName": "Acme"})
    put_subject(world, THIS_YEAR - 1, "arch-1", "Chatbot pour le support client",
                "Assistant conversationnel pour répondre aux clients")
    status, body = _call(offers, "POST /v1/offers", _token("ENT", "ent-1"), OFFER_BODY)
    assert status == 201
    assert [s["subjectId"] for s in body["similar"]] == ["arch-1"]
    assert 0.3 <= body["similar"][0]["score"] <= 1
    saved = world.raw.Table(C.table_name("Offers")).get_item(Key={"offerId": body["offerId"]})["Item"]
    assert saved["similar"][0]["subjectId"] == "arch-1"


def test_create_offer_is_never_blocked_by_the_similarity_check(world, monkeypatch):
    offers = load("offers_handler", "offers")
    world.raw.Table(C.table_name("Users")).put_item(
        Item={"userId": "ent-1", "role": "ENT", "email": "ent-1@pfe.test",
              "companyName": "Acme"})
    put_subject(world, THIS_YEAR - 1, "arch-1", "Chatbot pour le support client", "")
    monkeypatch.delenv("TABLE_SUBJECTSARCHIVE")  # the archive cannot be read
    status, body = _call(offers, "POST /v1/offers", _token("ENT", "ent-1"), OFFER_BODY)
    assert status == 201 and body["similar"] == []


def test_create_offer_without_similar_subject_has_an_empty_list(world):
    offers = load("offers_handler", "offers")
    world.raw.Table(C.table_name("Users")).put_item(
        Item={"userId": "ent-1", "role": "ENT", "email": "ent-1@pfe.test",
              "companyName": "Acme"})
    put_subject(world, THIS_YEAR - 1, "far", "Supervision réseau", "Zabbix")
    status, body = _call(offers, "POST /v1/offers", _token("ENT", "ent-1"), OFFER_BODY)
    assert status == 201 and body["similar"] == []


def test_create_offer_validation_error_still_wins_over_similarity(world):
    offers = load("offers_handler", "offers")
    world.raw.Table(C.table_name("Users")).put_item(
        Item={"userId": "ent-1", "role": "ENT", "email": "ent-1@pfe.test",
              "companyName": "Acme"})
    status, body = _call(offers, "POST /v1/offers", _token("ENT", "ent-1"), {"title": ""})
    assert status == 400 and body["error"]["code"] == "BAD_REQUEST"


def test_recommendations_endpoint_returns_the_stored_top_five(world):
    offers = load("offers_handler", "offers")
    put_user(world, "stu-1", ["python"])
    world.raw.Table(C.table_name("Users")).update_item(
        Key={"userId": "stu-1"}, UpdateExpression="SET etab = :etab",
        ExpressionAttributeValues={":etab": "ETAB1"})
    put_offer(world, "a", ["python"])
    matching.recompute_recommendations("stu-1")
    status, body = _call(offers, "GET /v1/students/me/recommendations", _token("ETU", "stu-1"))
    assert status == 200
    assert [i["offerId"] for i in body["items"]] == ["a"] and body["nextCursor"] is None
    # another student sees only his own, an empty list when nothing was computed
    world.raw.Table(C.table_name("Users")).put_item(
        Item={"userId": "stu-2", "role": "ETU", "etab": "ETAB1", "email": "stu-2@x.t"})
    status, body = _call(offers, "GET /v1/students/me/recommendations", _token("ETU", "stu-2"))
    assert (status, body) == (200, {"items": [], "nextCursor": None})


def test_recommendations_endpoint_is_for_students_only(world):
    offers = load("offers_handler", "offers")
    for role in ("ENT", "ENS", "RESP", "ADM"):
        user_id = f"{role.lower()}-1"
        user = {"userId": user_id, "role": role, "email": f"{user_id}@pfe.test"}
        if role in ("ENS", "RESP"):
            user["etab"] = "ETAB1"
        if role == "ENT":
            user["companyName"] = "Acme"
        world.raw.Table(C.table_name("Users")).put_item(Item=user)
        status, body = _call(offers, "GET /v1/students/me/recommendations", _token(role, user_id))
        assert status == 403 and body["error"]["code"] == "FORBIDDEN"


# ------------------------------------------------- hook in the auth Lambda (PUT /v1/me)
class _Log:
    def __init__(self):
        self.warnings = []

    def warn(self, message, **fields):
        self.warnings.append(message)


class _Req:
    def __init__(self):
        self.log = _Log()


def test_profile_update_triggers_the_recommender_and_survives_its_failure(monkeypatch):
    handler = load("auth_handler", "auth")
    calls = []

    class FakeLambda:
        def __init__(self, fail):
            self.fail = fail

        def invoke(self, **kwargs):
            calls.append(kwargs)
            if self.fail:
                raise RuntimeError("function not found")

    monkeypatch.setenv("RECOMMENDER_FUNCTION", "pfe-connect-recommender")
    monkeypatch.setattr(handler.boto3, "client", lambda *a, **k: FakeLambda(False))
    handler._trigger_recommender(_Req(), "stu-1")
    assert calls[0]["FunctionName"] == "pfe-connect-recommender"
    assert calls[0]["InvocationType"] == "Event"
    assert json.loads(calls[0]["Payload"]) == {"studentId": "stu-1"}

    req = _Req()
    monkeypatch.setattr(handler.boto3, "client", lambda *a, **k: FakeLambda(True))
    handler._trigger_recommender(req, "stu-1")  # must not raise
    assert req.log.warnings == ["recommender_trigger_failed"]

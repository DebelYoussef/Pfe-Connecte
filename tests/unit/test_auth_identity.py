"""Identity from the API Gateway authorizer: claims, Users lookup and cache, PROFILE_REQUIRED,
GET /v1/me without a profile, complete-profile."""
import importlib.util
import json
from pathlib import Path

import pytest

from common import auth as authlib
from support import call, claims_event, fake_cognito, stack, store_user, table_of, token_for  # noqa: F401

LAMBDAS = Path(__file__).resolve().parents[2] / "lambdas"


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_identity", LAMBDAS / name / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


auth, offers = load("auth"), load("offers")
COMPLETE = "POST /v1/auth/complete-profile"
STUDENT = {"role": "ETU", "firstName": "Sara", "lastName": "Ben", "etab": "ETAB1",
           "department": "INFO", "specialty": "GL", "gouvernorat": "Tunis", "skills": ["Python"]}


def google(sub="g-1", **claims):
    return token_for(sub, **{"email": "Sara@Gmail.com", "given_name": "Sara", "family_name": "Ben", **claims})


def users():
    return table_of("users").scan()["Items"]


# ------------------------------------------------------------------- claims and Users
def test_request_claims_combine_token_and_users_item(stack):
    store_user("u1", "ETU", etab="ETAB1", email="u1@pfe.test")
    seen = {}

    def spy(req):
        seen.update(req.claims, user_id=req.user_id, role=req.role, etab=req.etab)
        return {}
    auth.router._routes["GET /spy"] = (spy, None, False, False)
    assert call(auth, "GET /spy", token=token_for("u1", "ETU", "ETAB1"))[0] == 200
    assert seen == {"sub": "u1", "email": "u1@pfe.test", "role": "ETU", "etab": "ETAB1",
                    "user_id": "u1"}


def test_call_that_bypassed_the_authorizer_is_401(stack):
    status, body = call(auth, "GET /v1/me")
    assert status == 401 and body["error"]["code"] == "UNAUTHORIZED"
    event = {"routeKey": "GET /v1/me", "requestContext": {"requestId": "r", "authorizer": {"jwt": {}}}}
    assert auth.handler(event, None)["statusCode"] == 401


def test_public_routes_never_need_claims(stack, fake_cognito):
    assert call(auth, "GET /v1/auth/config")[0] == 200


def test_roles_still_apply(stack):
    assert call(offers, "POST /v1/offers", {}, token_for("s1", "ETU"))[0] == 403


def test_profile_required_on_every_other_route(stack):
    token = token_for("nobody", "ETU")
    for module, route in ((offers, "GET /v1/offers"), (auth, "PUT /v1/me"), (auth, "GET /v1/me/cv-url")):
        status, body = call(module, route, {}, token, profile=False)
        assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED", route


def test_get_me_without_a_profile_returns_the_claims(stack):
    status, body = call(auth, "GET /v1/me", token=google(), profile=False)
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED"
    assert body["error"]["details"] == {"email": "Sara@Gmail.com", "firstName": "Sara", "lastName": "Ben"}


# ------------------------------------------------------------------------------ cache
def test_users_lookup_is_cached_then_expires_and_shows_a_role_change(stack, monkeypatch):
    store_user("u1", "ETU", etab="ETAB1")
    clock = [1000.0]
    monkeypatch.setattr(authlib, "_now", lambda: clock[0])
    reads = []
    real = authlib.table

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def get_item(self, **kw):
            reads.append(kw["Key"])
            return self.inner.get_item(**kw)
    monkeypatch.setattr(authlib, "table", lambda name: Spy(real(name)))
    token = token_for("u1")

    assert call(auth, "GET /v1/me", token=token, profile=False)[0] == 200
    assert call(auth, "GET /v1/me", token=token, profile=False)[0] == 200
    assert len(reads) == 1                                   # hit
    table_of("users").update_item(Key={"userId": "u1"}, UpdateExpression="SET #r = :r",
                                  ExpressionAttributeNames={"#r": "role"},
                                  ExpressionAttributeValues={":r": "ENT"})
    clock[0] += 30
    assert call(offers, "POST /v1/offers", {}, token, profile=False)[0] == 403  # still ETU
    clock[0] += 31                                                              # expired
    assert call(offers, "POST /v1/offers", {}, token, profile=False)[0] != 403  # now ENT
    assert len(reads) == 2


def test_a_missing_profile_is_never_cached(stack):
    token = token_for("late")
    assert call(auth, "GET /v1/me", token=token, profile=False)[0] == 403
    store_user("late", "ETU", etab="ETAB1")
    assert call(auth, "GET /v1/me", token=token, profile=False)[0] == 200
    authlib.clear_profile_cache()
    assert authlib._profiles == {}


# --------------------------------------------------------------------- complete-profile
@pytest.fixture
def world(stack):
    table_of("reference").put_item(Item={"type": "ETAB", "id": "ETAB1", "name": "Uni"})
    return stack


@pytest.mark.parametrize("body,extra", [
    (STUDENT, {"etab": "ETAB1", "activeCount": 0}),
    ({"role": "ENT", "firstName": "E", "lastName": "T", "companyName": "Acme"}, {"companyName": "Acme"}),
    ({"role": "ENS", "firstName": "O", "lastName": "J", "etab": "ETAB1", "expertise": ["Java"]},
     {"etab": "ETAB1"})])
def test_complete_profile_for_each_allowed_role(world, body, extra):
    status, res = call(auth, COMPLETE, body, google(), profile=False)
    assert status == 201 and res["user"]["role"] == body["role"] and res["user"]["userId"] == "g-1"
    assert res["user"]["email"] == "sara@gmail.com"
    (item,) = users()
    assert item["authProvider"] == "GOOGLE" and item["gsiAll"] == "ALL" and "password" not in item
    assert all(item[k] == v for k, v in extra.items())
    assert table_of("reference").get_item(Key={"type": "EMAIL", "id": "sara@gmail.com"})["Item"]["userId"] == "g-1"
    assert call(auth, "GET /v1/me", token=google(), profile=False)[0] == 200


@pytest.mark.parametrize("role", ["RESP", "ADM"])
def test_forbidden_roles_are_checked_first(world, role):
    status, body = call(auth, COMPLETE, {"role": role, "bogus": 1}, google(), profile=False)
    assert status == 403 and body["error"]["code"] == "ROLE_NOT_ALLOWED" and users() == []


@pytest.mark.parametrize("verified", ["false", None])
def test_unverified_email(world, verified):
    token = google(email_verified=verified)
    status, body = call(auth, COMPLETE, STUDENT, token, profile=False)
    assert status == 403 and body["error"]["code"] == "EMAIL_NOT_VERIFIED" and users() == []


def test_existing_profile(world):
    store_user("g-1", "ETU", etab="ETAB1")
    status, body = call(auth, COMPLETE, STUDENT, google())
    assert status == 409 and body["error"]["code"] == "PROFILE_EXISTS"


def test_email_used_by_another_sub(world):
    table_of("reference").put_item(Item={"type": "EMAIL", "id": "sara@gmail.com", "userId": "other"})
    status, body = call(auth, COMPLETE, STUDENT, google(), profile=False)
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN" and users() == []


def test_validation_errors_and_body_email_is_refused(world):
    status, body = call(auth, COMPLETE, {**STUDENT, "etab": "NOPE"}, google(), profile=False)
    assert status == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert "etab" in body["error"]["details"]["fields"]
    for extra in ({"email": "evil@x.tn"}, {"password": "whatever1"}):
        status, body = call(auth, COMPLETE, {**STUDENT, **extra}, google(), profile=False)
        assert status == 400 and list(extra)[0] in body["error"]["details"]["fields"]
    assert users() == []

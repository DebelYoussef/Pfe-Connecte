"""Account linking by verified e-mail: a Google sign-in of a person who already has a password account
resolves to the native Users item (userId = the sub of the FIRST account) through an ALIAS item."""
import json

import pytest

from common import auth as authlib
from support import (call, fake_cognito, handler_module, read_item, stack, store_offer,  # noqa: F401
                     store_student, store_user, table_of, token_for)

auth = handler_module("auth")
applications = handler_module("applications")
COMPLETE = "POST /v1/auth/complete-profile"
SIGNUP = "POST /v1/auth/signup"
NATIVE, GOOGLE_SUB = "native-A", "google-B"
EMAIL = "sara@gmail.com"
STUDENT = {"role": "ETU", "firstName": "Sara", "lastName": "Ben", "etab": "ETAB1",
           "department": "INFO", "specialty": "GL", "gouvernorat": "Tunis", "skills": ["Python"]}
IDENTITIES = json.dumps([{"userId": "1234", "providerName": "Google", "providerType": "Google",
                          "primary": "true"}])


def google(sub=GOOGLE_SUB, email="Sara@Gmail.com", **kw):
    """The ID token of a federated user: no email_verified claim, a signed identities claim."""
    extra = {"identities": IDENTITIES, "cognito:username": f"Google_{sub}"}
    return token_for(sub, **{"email": email, "email_verified": None, "extra": extra, **kw})


def native_account(role="ETU", **attrs):
    """A confirmed password account: Users item + Reference EMAIL item, both under NATIVE."""
    if role == "ETU":
        store_student(NATIVE, email=EMAIL, **attrs)
    else:
        store_user(NATIVE, role, email=EMAIL, **attrs)
    table_of("reference").put_item(Item={"type": "EMAIL", "id": EMAIL, "userId": NATIVE})


def alias_item(sub=GOOGLE_SUB):
    return read_item("reference", type="ALIAS", id=sub)


def me(token):
    return call(auth, "GET /v1/me", token=token, profile=False)


@pytest.fixture
def world(stack):
    table_of("reference").put_item(Item={"type": "ETAB", "id": "ETAB1", "name": "Uni"})
    return stack


# ---------------------------------------------------------------- linking
def test_google_sign_in_of_a_password_account_resolves_to_the_native_user(world, capsys):
    native_account()
    status, body = me(google())
    assert status == 200 and body["userId"] == NATIVE and body["email"] == EMAIL
    alias = alias_item()
    assert alias["userId"] == NATIVE and alias["email"] == EMAIL and alias["provider"] == "GOOGLE"
    assert alias["createdAt"]
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()
            if line.startswith("{") and "account_linked" in line]
    assert len(logs) == 1 and logs[0]["userId"] == NATIVE and logs[0]["sub"] == GOOGLE_SUB
    assert EMAIL not in json.dumps(logs[0]).lower()


def test_role_etab_and_user_id_come_from_the_native_users_item(world):
    native_account(etab="ETAB1")
    seen = {}

    def spy(req):
        seen.update(user_id=req.user_id, role=req.role, etab=req.etab, claims=req.claims)
        return {}
    auth.router._routes["GET /spy"] = (spy, None, False, False)
    assert call(auth, "GET /spy", token=google(role="ENT", etab="OTHER"), profile=False)[0] == 200
    assert (seen["user_id"], seen["role"], seen["etab"]) == (NATIVE, "ETU", "ETAB1")
    assert seen["claims"]["sub"] == NATIVE


def test_the_alias_is_created_once_and_later_requests_do_not_touch_the_email_item(world, monkeypatch):
    native_account()
    assert me(google())[0] == 200
    first = alias_item()
    authlib.clear_profile_cache()
    table_of("reference").delete_item(Key={"type": "EMAIL", "id": EMAIL})  # would break a re-link
    reads = []
    real = authlib.table

    class Spy:
        def __init__(self, inner, name):
            self.inner, self.name = inner, name

        def get_item(self, **kw):
            reads.append((self.name, kw["Key"]))
            return self.inner.get_item(**kw)

        def put_item(self, **kw):
            raise AssertionError("no second put")
    monkeypatch.setattr(authlib, "table", lambda name: Spy(real(name), name))
    status, body = me(google())
    assert status == 200 and body["userId"] == NATIVE
    assert ("reference", {"type": "EMAIL", "id": EMAIL}) not in reads
    assert alias_item() == first


def test_two_different_subs_resolve_to_the_same_user(world):
    native_account()
    other = google("google-C")
    assert me(google())[1]["userId"] == me(other)[1]["userId"] == NATIVE
    assert alias_item(GOOGLE_SUB)["userId"] == alias_item("google-C")["userId"] == NATIVE


def test_a_lost_race_resolves_through_the_alias_written_by_the_winner(world, monkeypatch):
    native_account()
    real_get, calls = authlib._get_alias, []

    def racing(sub):
        found = real_get(sub)
        calls.append(found)
        if len(calls) == 1:  # another request links between our empty read and our conditional put
            table_of("reference").put_item(Item={"type": "ALIAS", "id": sub, "userId": NATIVE})
        return found
    monkeypatch.setattr(authlib, "_get_alias", racing)
    status, body = me(google())
    assert status == 200 and body["userId"] == NATIVE
    assert calls[0] is None and calls[1]["userId"] == NATIVE


def test_email_match_is_case_insensitive(world):
    native_account()
    assert me(google(email="  SARA@GMAIL.COM "))[1]["userId"] == NATIVE
    assert alias_item()["email"] == EMAIL


# ---------------------------------------------------------------- what never links
def test_an_unverified_email_never_links(world):
    native_account()
    for sub, token in (("u-1", token_for("u-1", email=EMAIL, email_verified="false")),
                       ("u-2", token_for("u-2", email=EMAIL, email_verified=None)),
                       ("u-3", token_for("u-3", email=EMAIL, email_verified=None,
                                         extra={"identities": json.dumps([{"providerName": "Facebook",
                                                                           "providerType": "Facebook"}])}))):
        status, body = me(token)
        assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED", sub
        assert alias_item(sub) is None


def test_an_email_without_an_account_gives_profile_required(world):
    status, body = me(google(email="new@gmail.com"))
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED"
    assert body["error"]["details"]["email"] == "new@gmail.com"
    assert alias_item() is None


def test_an_email_item_whose_users_item_is_gone_does_not_link(world):
    table_of("reference").put_item(Item={"type": "EMAIL", "id": EMAIL, "userId": "ghost"})
    status, body = me(google())
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED" and alias_item() is None


def test_an_alias_whose_users_item_is_gone_gives_profile_required(world):
    native_account()
    assert me(google())[0] == 200
    table_of("users").delete_item(Key={"userId": NATIVE})
    authlib.clear_profile_cache()
    status, body = me(google())
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED"


def test_a_missing_profile_through_an_alias_is_never_cached(world):
    table_of("reference").put_item(Item={"type": "ALIAS", "id": GOOGLE_SUB, "userId": NATIVE})
    assert me(google())[0] == 403
    store_student(NATIVE, email=EMAIL)
    assert me(google())[0] == 200


# ---------------------------------------------------------------- complete-profile
def test_complete_profile_for_a_google_token_without_email_verified(world):
    status, body = call(auth, COMPLETE, STUDENT, google(email="new@gmail.com"), profile=False)
    assert status == 201 and body["user"]["userId"] == GOOGLE_SUB
    assert read_item("users", userId=GOOGLE_SUB)["authProvider"] == "GOOGLE"
    assert me(google(email="new@gmail.com"))[0] == 200
    assert me(google(email="new@gmail.com"))[1]["userId"] == GOOGLE_SUB  # signing in again: straight 200


def test_complete_profile_refuses_an_unverified_non_google_token(world):
    token = token_for("x-1", email="x@gmail.com", email_verified=None)
    status, body = call(auth, COMPLETE, STUDENT, token, profile=False)
    assert status == 403 and body["error"]["code"] == "EMAIL_NOT_VERIFIED"
    assert table_of("users").scan()["Items"] == []


def test_complete_profile_is_profile_exists_when_the_alias_resolves(world):
    native_account()
    status, body = call(auth, COMPLETE, STUDENT, google(), profile=False)
    assert status == 409 and body["error"]["code"] == "PROFILE_EXISTS"
    assert alias_item()["userId"] == NATIVE
    assert read_item("users", userId=GOOGLE_SUB) is None


def test_complete_profile_is_email_taken_when_the_email_cannot_be_linked(world):
    table_of("reference").put_item(Item={"type": "EMAIL", "id": EMAIL, "userId": "ghost"})
    status, body = call(auth, COMPLETE, STUDENT, google(), profile=False)
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN"


# ---------------------------------------------------------------- another Lambda
def test_a_request_through_the_alias_uses_the_native_user_id_everywhere(world):
    native_account(etab="ETAB1")
    store_user("comp-1", "ENT", companyName="Acme")
    store_offer("off-1", "comp-1", companyName="Acme")
    status, body = call(applications, "POST /v1/offers/{id}/applications", {}, google(),
                        path={"id": "off-1"}, profile=False)
    assert status in (200, 201), body
    stored = table_of("applications").scan()["Items"]
    assert [a["studentId"] for a in stored] == [NATIVE]
    assert read_item("applications", studentId=GOOGLE_SUB, offerId="off-1") is None
    assert int(read_item("users", userId=NATIVE)["activeCount"]) == 1
    assert read_item("users", userId=GOOGLE_SUB) is None


# ---------------------------------------------------------------- signup
def test_signup_with_the_email_of_a_google_account_says_google(world, fake_cognito):
    call(auth, COMPLETE, STUDENT, google(email="new@gmail.com"), profile=False)
    body = {"email": "new@gmail.com", "password": "Passw0rd!x", "role": "ETU", "firstName": "S",
            "lastName": "B", "etab": "ETAB1", "department": "INFO", "specialty": "GL",
            "gouvernorat": "Tunis"}
    status, res = call(auth, SIGNUP, body)
    assert status == 409 and res["error"]["code"] == "EMAIL_TAKEN"
    assert res["error"]["details"] == {"provider": "GOOGLE"}


def test_signup_with_the_email_of_a_password_account_says_password(world, fake_cognito):
    native_account()
    body = {"email": EMAIL, "password": "Passw0rd!x", "role": "ETU", "firstName": "S",
            "lastName": "B", "etab": "ETAB1", "department": "INFO", "specialty": "GL",
            "gouvernorat": "Tunis"}
    status, res = call(auth, SIGNUP, body)
    assert status == 409 and res["error"]["details"] == {"provider": "PASSWORD"}


def test_signup_against_a_confirmed_cognito_user_says_password(world, fake_cognito):
    fake_cognito.add_user("lone@pfe.test")
    body = {"email": "lone@pfe.test", "password": "Passw0rd!x", "role": "ENT", "firstName": "S",
            "lastName": "B", "companyName": "Acme"}
    status, res = call(auth, SIGNUP, body)
    assert status == 409 and res["error"]["details"] == {"provider": "PASSWORD"}

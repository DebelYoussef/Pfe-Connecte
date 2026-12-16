"""Signup, confirm, resend-code, login and auth config against a fake Cognito."""
import importlib.util
import json
import time
from pathlib import Path

import pytest

from common import cognito
from support import call, fake_cognito, make_id_token, stack, table_of  # noqa: F401

LAMBDAS = Path(__file__).resolve().parents[2] / "lambdas"
_spec = importlib.util.spec_from_file_location("auth_handler_signup", LAMBDAS / "auth" / "handler.py")
auth = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auth)

STUDENT = {"email": "Sami.Ben@Example.tn", "password": "s3cretpass", "role": "ETU",
           "firstName": "Sami", "lastName": "Ben Ali", "etab": "ETAB1", "department": "INFO",
           "specialty": "GL", "gouvernorat": "Tunis", "skills": ["Python", "Réseaux", "python"]}
EMAIL = "sami.ben@example.tn"
SIGNUP, CONFIRM, RESEND, LOGIN = ("POST /v1/auth/" + n for n in ("signup", "confirm", "resend-code", "login"))


@pytest.fixture
def world(stack, fake_cognito):
    table_of("reference").put_item(Item={"type": "ETAB", "id": "ETAB1", "name": "Uni 1"})
    return fake_cognito


def pending():
    return table_of("reference").get_item(Key={"type": "PENDING_SIGNUP", "id": EMAIL}).get("Item")


def ref(kind, key):
    return table_of("reference").get_item(Key={"type": kind, "id": key}).get("Item")


def users():
    return table_of("users").scan()["Items"]


def post(route, body):
    return call(auth, route, body)


def sign_and_confirm(payload=None, code="123456"):
    assert post(SIGNUP, payload or STUDENT)[0] == 202
    return post(CONFIRM, {"email": EMAIL, "code": code})


# ----------------------------------------------------------------------------- signup
def test_signup_stores_a_pending_record_and_no_user(world):
    status, body = post(SIGNUP, STUDENT)
    assert status == 202
    assert body == {"status": "CONFIRMATION_REQUIRED", "email": EMAIL,
                    "codeDelivery": {"medium": "EMAIL", "destination": "s***@example.tn"}}
    record = pending()
    assert record["role"] == "ETU" and record["payload"]["email"] == EMAIL
    assert record["payload"]["skills"] == ["python", "reseaux"]
    assert int(record["ttl"]) - time.time() == pytest.approx(86400, abs=60)
    assert "password" not in json.dumps(record, default=str) and "s3cretpass" not in str(record)
    assert users() == [] and ref("EMAIL", EMAIL) is None
    assert world.users[EMAIL]["status"] == "UNCONFIRMED"


def test_unconfirmed_resignup_replaces_the_previous_one(world):
    assert post(SIGNUP, STUDENT)[0] == 202
    first = world.users[EMAIL]["sub"]
    status, _ = post(SIGNUP, {**STUDENT, "firstName": "Samir", "password": "another-pass"})
    assert status == 202
    assert world.users[EMAIL]["sub"] != first and world.users[EMAIL]["password"] == "another-pass"
    assert pending()["payload"]["firstName"] == "Samir"


def test_signup_of_a_confirmed_account_is_409_and_keeps_the_old_pending(world):
    world.add_user(EMAIL)
    table_of("reference").put_item(Item={"type": "PENDING_SIGNUP", "id": EMAIL, "role": "ETU",
                                         "payload": {"role": "ETU", "email": EMAIL, "firstName": "Old"},
                                         "ttl": int(time.time()) + 100})
    status, body = post(SIGNUP, STUDENT)
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN"
    assert pending()["payload"]["firstName"] == "Old"
    assert world.users[EMAIL]["status"] == "CONFIRMED"


def test_signup_with_an_existing_profile_is_409(world):
    table_of("reference").put_item(Item={"type": "EMAIL", "id": EMAIL, "userId": "u1"})
    status, body = post(SIGNUP, STUDENT)
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN" and pending() is None
    assert ("sign_up", EMAIL) not in world.calls


@pytest.mark.parametrize("change", [
    {"role": "ADM"}, {"role": "RESP"}, {"email": "nope"}, {"password": "short"},
    {"firstName": ""}, {"etab": "NOPE"}, {"unknownField": 1}, {"department": None}])
def test_invalid_signup_payloads_are_validation_errors(world, change):
    status, body = post(SIGNUP, {**STUDENT, **change})
    assert status == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert "fields" in body["error"]["details"]
    assert pending() is None and world.users == {}


def test_missing_role_specific_field(world):
    payload = {k: v for k, v in STUDENT.items() if k != "specialty"}
    status, body = post(SIGNUP, payload)
    assert status == 400 and "specialty" in body["error"]["details"]["fields"]


def test_password_refused_by_cognito(world):
    world.fail["sign_up"] = cognito.InvalidPassword("policy")
    status, body = post(SIGNUP, STUDENT)
    assert status == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert "password" in body["error"]["details"]["fields"] and pending() is None


@pytest.mark.parametrize("error,status,code", [
    (cognito.TooManyRequests("x"), 429, "TOO_MANY_REQUESTS"),
    (cognito.Upstream("x"), 502, "UPSTREAM_ERROR")])
def test_throttling_and_upstream_failures_remove_the_pending_record(world, error, status, code):
    world.fail["sign_up"] = error
    got, body = post(SIGNUP, STUDENT)
    assert got == status and body["error"]["code"] == code and pending() is None


def test_signup_never_logs_the_password(world, capsys):
    post(SIGNUP, STUDENT)
    assert "s3cretpass" not in capsys.readouterr().out


# ----------------------------------------------------------------------------- confirm
def test_confirm_creates_the_profile_in_one_step(world):
    status, body = sign_and_confirm()
    assert status == 200 and body == {"status": "CONFIRMED"}
    (user,) = users()
    sub = world.users[EMAIL]["sub"]
    assert user["userId"] == sub and user["authProvider"] == "PASSWORD" and user["gsiAll"] == "ALL"
    assert user["email"] == EMAIL and user["role"] == "ETU" and user["activeCount"] == 0
    assert user["skills"] == {"python", "reseaux"} and "password" not in user
    assert ref("EMAIL", EMAIL)["userId"] == sub
    assert pending() is None


def test_confirm_with_a_wrong_or_expired_code(world):
    post(SIGNUP, STUDENT)
    status, body = post(CONFIRM, {"email": EMAIL, "code": "999999"})
    assert status == 400 and body["error"]["code"] == "INVALID_CODE"
    status, body = post(CONFIRM, {"email": EMAIL, "code": "000000"})
    assert status == 400 and body["error"]["code"] == "CODE_EXPIRED"
    assert pending() is not None and users() == []


def test_confirm_without_a_pending_record_is_signup_expired(world):
    status, body = post(CONFIRM, {"email": EMAIL, "code": "123456"})
    assert status == 409 and body["error"]["code"] == "SIGNUP_EXPIRED"
    assert world.calls == []


def test_confirm_with_an_expired_pending_record_is_signup_expired(world):
    post(SIGNUP, STUDENT)
    table_of("reference").update_item(Key={"type": "PENDING_SIGNUP", "id": EMAIL},
                                      UpdateExpression="SET #t = :t", ExpressionAttributeNames={"#t": "ttl"},
                                      ExpressionAttributeValues={":t": 1})
    assert post(CONFIRM, {"email": EMAIL, "code": "123456"})[1]["error"]["code"] == "SIGNUP_EXPIRED"


def test_confirm_validation(world):
    assert post(CONFIRM, {"email": EMAIL, "code": "12"})[1]["error"]["code"] == "VALIDATION_ERROR"
    assert post(CONFIRM, {"email": EMAIL})[0] == 400


def test_transaction_failure_keeps_pending_and_login_self_heals(world, monkeypatch):
    post(SIGNUP, STUDENT)

    def boom(item, pending_email=None):
        raise RuntimeError("dynamodb down")
    real = auth.write_profile
    monkeypatch.setattr(auth, "write_profile", boom)
    status, body = post(CONFIRM, {"email": EMAIL, "code": "123456"})
    assert status == 502 and body["error"]["code"] == "UPSTREAM_ERROR"
    assert pending() is not None and users() == [] and world.users[EMAIL]["status"] == "CONFIRMED"
    monkeypatch.setattr(auth, "write_profile", real)

    status, body = post(LOGIN, {"email": EMAIL, "password": STUDENT["password"]})
    assert status == 200 and body["user"]["role"] == "ETU"
    (user,) = users()
    assert user["userId"] == world.users[EMAIL]["sub"]
    assert pending() is None and ref("EMAIL", EMAIL)


def test_confirm_retry_after_a_failure_skips_the_already_confirmed_call(world, monkeypatch):
    post(SIGNUP, STUDENT)
    world.users[EMAIL]["status"] = "CONFIRMED"  # ConfirmSignUp succeeded earlier
    assert post(CONFIRM, {"email": EMAIL, "code": "123456"})[0] == 200
    assert len(users()) == 1


# ----------------------------------------------------------------------------- resend
def test_resend_is_identical_for_every_state(world):
    world.add_user("done@example.tn")
    post(SIGNUP, STUDENT)
    answers = [post(RESEND, {"email": e}) for e in (EMAIL, "unknown@example.tn", "done@example.tn")]
    assert answers == [(202, {"status": "SENT_IF_PENDING"})] * 3
    assert world.emails_sent == [(EMAIL, "123456"), (EMAIL, "123456")]


def test_resend_rate_limit_is_429(world):
    post(SIGNUP, STUDENT)
    world.fail["resend_code"] = cognito.TooManyRequests("x")
    assert post(RESEND, {"email": EMAIL})[0] == 429


def test_resend_hides_other_cognito_errors(world):
    post(SIGNUP, STUDENT)
    world.fail["resend_code"] = cognito.Upstream("x")
    assert post(RESEND, {"email": EMAIL}) == (202, {"status": "SENT_IF_PENDING"})


# ------------------------------------------------------------------------------ login
def test_login_success(world):
    sign_and_confirm()
    status, body = post(LOGIN, {"email": "SAMI.BEN@example.tn", "password": STUDENT["password"]})
    assert status == 200 and body["expiresIn"] == 3600
    assert body["token"] == make_id_token(world.users[EMAIL]["sub"], EMAIL)
    assert body["user"]["userId"] == world.users[EMAIL]["sub"] and body["user"]["role"] == "ETU"
    assert "authProvider" not in body["user"] and "password" not in body["user"]


def test_wrong_password_and_unknown_email_are_identical(world):
    sign_and_confirm()
    wrong = post(LOGIN, {"email": EMAIL, "password": "wrong-password"})
    unknown = post(LOGIN, {"email": "nobody@example.tn", "password": "wrong-password"})
    assert wrong[0] == unknown[0] == 401 and wrong[1] == unknown[1]
    assert wrong[1]["error"]["message"] == "Invalid credentials"


def test_login_of_an_unconfirmed_account(world):
    post(SIGNUP, STUDENT)
    status, body = post(LOGIN, {"email": EMAIL, "password": STUDENT["password"]})
    assert status == 403 and body["error"]["code"] == "EMAIL_NOT_CONFIRMED"
    assert body["error"]["details"] == {"email": EMAIL}


def test_login_of_a_locked_account_and_throttling(world):
    sign_and_confirm()
    world.lock_after = 1
    post(LOGIN, {"email": EMAIL, "password": "bad-password"})
    status, body = post(LOGIN, {"email": EMAIL, "password": STUDENT["password"]})
    assert status == 429 and body["error"]["code"] == "TOO_MANY_ATTEMPTS"
    world.lock_after = None
    world.fail["initiate_password_auth"] = cognito.TooManyRequests("x")
    assert post(LOGIN, {"email": EMAIL, "password": STUDENT["password"]})[1]["error"]["code"] == "TOO_MANY_ATTEMPTS"


def test_login_without_a_profile_is_profile_required(world):
    world.add_user("ghost@example.tn")
    status, body = post(LOGIN, {"email": "ghost@example.tn", "password": "Test1234!"})
    assert status == 403 and body["error"]["code"] == "PROFILE_REQUIRED"


def test_login_with_a_challenge_is_bad_credentials(world):
    world.add_user("new@example.tn", status="FORCE_CHANGE_PASSWORD")
    assert post(LOGIN, {"email": "new@example.tn", "password": "Test1234!"})[0] == 401


def test_login_upstream_failure(world):
    world.fail["initiate_password_auth"] = cognito.Upstream("x")
    assert post(LOGIN, {"email": EMAIL, "password": "whatever1"})[0] == 502


# ------------------------------------------------------------------------------ config
def test_auth_config(world, monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("HOSTED_UI_DOMAIN", "pfe-connect-1.auth.us-east-1.amazoncognito.com")
    monkeypatch.setenv("GOOGLE_ENABLED", "true")
    status, body = call(auth, "GET /v1/auth/config")
    assert status == 200 and body == {
        "region": "us-east-1", "clientId": "client-id", "callbackPath": "/auth/callback",
        "hostedUiDomain": "pfe-connect-1.auth.us-east-1.amazoncognito.com", "googleEnabled": True}
    monkeypatch.setenv("HOSTED_UI_DOMAIN", "")
    monkeypatch.setenv("GOOGLE_ENABLED", "false")
    body = call(auth, "GET /v1/auth/config")[1]
    assert body["hostedUiDomain"] is None and body["googleEnabled"] is False

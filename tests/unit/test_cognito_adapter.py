"""common/cognito.py: boto3 errors become domain exceptions; nothing else talks to cognito-idp."""
import pathlib

import pytest
from botocore.exceptions import ClientError

from common import cognito

LAMBDAS = pathlib.Path(__file__).resolve().parents[2] / "lambdas"


def err(code, message="m"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Op")


class Client:
    def __init__(self, **handlers):
        self.handlers = handlers

    def __getattr__(self, name):
        def call(**kwargs):
            result = self.handlers[name]
            if isinstance(result, Exception):
                raise result
            return result(kwargs) if callable(result) else result
        return call


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("COGNITO_USER_POOL_ID", "pool")
    monkeypatch.setenv("COGNITO_CLIENT_ID", "client")


def adapter(**handlers):
    return cognito.CognitoAdapter(Client(**handlers))


@pytest.mark.parametrize("code,exc", [
    ("UsernameExistsException", cognito.UserExists), ("InvalidPasswordException", cognito.InvalidPassword),
    ("TooManyRequestsException", cognito.TooManyRequests), ("LimitExceededException", cognito.TooManyRequests),
    ("InternalErrorException", cognito.Upstream)])
def test_sign_up_errors(code, exc):
    with pytest.raises(exc):
        adapter(sign_up=err(code)).sign_up("a@b.tn", "password1")


def test_sign_up_returns_the_masked_destination():
    a = adapter(sign_up={"CodeDeliveryDetails": {"Destination": "a***@b.tn", "DeliveryMedium": "EMAIL"}})
    assert a.sign_up("a@b.tn", "password1") == {"destination": "a***@b.tn", "medium": "EMAIL"}


@pytest.mark.parametrize("code,message,exc", [
    ("CodeMismatchException", "", cognito.CodeMismatch), ("ExpiredCodeException", "", cognito.CodeExpired),
    ("UserNotFoundException", "", cognito.UserNotFound),
    ("NotAuthorizedException", "User cannot be confirmed. Current status is CONFIRMED", cognito.AlreadyConfirmed),
    ("TooManyFailedAttemptsException", "", cognito.TooManyRequests)])
def test_confirm_errors(code, message, exc):
    with pytest.raises(exc):
        adapter(confirm_sign_up=err(code, message)).confirm_sign_up("a@b.tn", "123456")


@pytest.mark.parametrize("code,message,exc", [
    ("NotAuthorizedException", "Incorrect username or password.", cognito.BadCredentials),
    ("NotAuthorizedException", "Password attempts exceeded", cognito.AttemptsExceeded),
    ("UserNotFoundException", "", cognito.UserNotFound), ("UserNotConfirmedException", "", cognito.UserNotConfirmed),
    ("PasswordResetRequiredException", "", cognito.BadCredentials),
    ("TooManyRequestsException", "", cognito.TooManyRequests)])
def test_initiate_auth_errors(code, message, exc):
    with pytest.raises(exc):
        adapter(initiate_auth=err(code, message)).initiate_password_auth("a@b.tn", "x")


def test_attempts_exceeded_is_a_too_many_requests():
    assert issubclass(cognito.AttemptsExceeded, cognito.TooManyRequests)


def test_a_challenge_is_bad_credentials():
    a = adapter(initiate_auth={"ChallengeName": "NEW_PASSWORD_REQUIRED", "Session": "s"})
    with pytest.raises(cognito.BadCredentials):
        a.initiate_password_auth("a@b.tn", "x")


def test_initiate_auth_success():
    a = adapter(initiate_auth={"AuthenticationResult": {"IdToken": "t", "ExpiresIn": 3600}})
    assert a.initiate_password_auth("a@b.tn", "x") == {"id_token": "t", "expires_in": 3600}


def test_admin_get_user():
    found = adapter(admin_get_user={"UserStatus": "UNCONFIRMED", "UserAttributes": [
        {"Name": "sub", "Value": "s1"}, {"Name": "email", "Value": "a@b.tn"},
        {"Name": "email_verified", "Value": "false"}]})
    assert found.admin_get_user("a@b.tn") == {"sub": "s1", "status": "UNCONFIRMED",
                                              "email": "a@b.tn", "email_verified": False}
    assert adapter(admin_get_user=err("UserNotFoundException")).admin_get_user("a@b.tn") is None


def test_admin_delete_user_is_idempotent():
    adapter(admin_delete_user=err("UserNotFoundException")).admin_delete_user("a@b.tn")
    with pytest.raises(cognito.Upstream):
        adapter(admin_delete_user=err("InternalErrorException")).admin_delete_user("a@b.tn")


def test_create_confirmed_user_flow_and_cleanup():
    sent = {}
    a = adapter(admin_create_user=lambda kw: sent.update(create=kw) or {"User": {"Attributes": [
        {"Name": "sub", "Value": "s1"}]}},
        admin_set_user_password=lambda kw: sent.update(password=kw))
    assert a.admin_create_confirmed_user("a@b.tn", "Pass1234!") == "s1"
    assert sent["create"]["MessageAction"] == "SUPPRESS"
    assert {"Name": "email_verified", "Value": "true"} in sent["create"]["UserAttributes"]
    assert sent["password"]["Permanent"] is True

    deleted = []
    broken = adapter(admin_create_user={"User": {"Attributes": [{"Name": "sub", "Value": "s"}]}},
                     admin_set_user_password=err("InvalidPasswordException"),
                     admin_delete_user=lambda kw: deleted.append(kw["Username"]))
    with pytest.raises(cognito.InvalidPassword):
        broken.admin_create_confirmed_user("a@b.tn", "x")
    assert deleted == ["a@b.tn"]
    with pytest.raises(cognito.UserExists):
        adapter(admin_create_user=err("UsernameExistsException")).admin_create_confirmed_user("a@b.tn", "x")


def test_missing_configuration_is_upstream(monkeypatch):
    monkeypatch.delenv("COGNITO_CLIENT_ID")
    with pytest.raises(cognito.Upstream):
        adapter(sign_up={}).sign_up("a@b.tn", "password1")


def test_backend_can_be_replaced_and_restored():
    class Fake:
        def resend_code(self, email):
            return "fake"
    previous = cognito.use_backend(Fake())
    try:
        assert cognito.resend_code("a@b.tn") == "fake"
    finally:
        cognito.use_backend(previous)


def test_only_the_adapter_calls_cognito_idp():
    offenders = [str(p.relative_to(LAMBDAS)) for p in LAMBDAS.rglob("*.py")
                 if "cognito-idp" in p.read_text() and p.name != "cognito.py"]
    assert offenders == []

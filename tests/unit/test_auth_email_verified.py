"""is_email_verified (common/auth.py) and the infra/debug_token.py helper."""
import base64
import json
import sys

import pytest

from common.auth import identity_provider, is_email_verified
from support import INFRA

GOOGLE_IDENTITY = {"userId": "1234", "providerName": "Google", "providerType": "Google",
                   "issuer": None, "primary": "true", "dateCreated": "1700000000000"}


@pytest.mark.parametrize("claims", [
    {"email_verified": True},
    {"email_verified": "true"},
    {"email_verified": "True"},
    {"identities": json.dumps([GOOGLE_IDENTITY])},
    {"identities": [GOOGLE_IDENTITY]},
    {"email_verified": "false", "identities": [GOOGLE_IDENTITY]},
    {"identities": "[map[userId:1234 providerName:Google providerType:Google primary:true]]"},
])
def test_verified_tokens(claims):
    assert is_email_verified(claims) is True


@pytest.mark.parametrize("claims", [
    {},
    {"email": "a@b.tn"},
    {"email_verified": "false"},
    {"email_verified": False},
    {"email_verified": ""},
    {"identities": "not json"},
    {"identities": json.dumps([{"providerName": "Facebook", "providerType": "Facebook"}])},
    {"identities": json.dumps([{"providerName": "Google", "providerType": "SAML"}])},
    {"identities": [{"providerName": "Google"}]},
    {"identities": []},
    {"identities": 12},
])
def test_unverified_tokens(claims):
    assert is_email_verified(claims) is False


def test_identity_provider_comes_from_the_identities_claim():
    assert identity_provider({"identities": [GOOGLE_IDENTITY]}) == "GOOGLE"
    assert identity_provider({"identities": json.dumps([GOOGLE_IDENTITY])}) == "GOOGLE"
    assert identity_provider({}) == "COGNITO"


# ------------------------------------------------------------------ infra/debug_token.py
def _token(payload):
    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'RS256'})}.{part(payload)}.signature"


@pytest.fixture
def debug_token():
    sys.path.insert(0, str(INFRA))
    import debug_token as module
    return module


def test_debug_token_prints_only_the_listed_claims(debug_token, capsys):
    payload = {"sub": "s1", "email": "a@gmail.com", "email_verified": False,
               "cognito:username": "Google_1", "identities": [GOOGLE_IDENTITY], "token_use": "id",
               "iss": "https://cognito-idp.us-east-1.amazonaws.com/pool", "aud": "client", "exp": 1,
               "given_name": "SECRET-NAME", "custom:x": "SECRET"}
    assert debug_token.main(["debug_token.py", _token(payload)]) == 0
    out = capsys.readouterr().out
    assert [line.split(":")[0] for line in out.splitlines()] == [
        "sub", "email", "email_verified", "cognito", "identities", "token_use", "iss", "aud", "exp"]
    assert "Google" in out and "SECRET" not in out


def test_debug_token_marks_missing_claims_and_rejects_garbage(debug_token, capsys):
    assert debug_token.main(["debug_token.py", _token({"sub": "s1"})]) == 0
    assert "email_verified: (absent)" in capsys.readouterr().out
    assert debug_token.main(["debug_token.py", "garbage"]) == 1
    assert debug_token.main(["debug_token.py"]) == 2

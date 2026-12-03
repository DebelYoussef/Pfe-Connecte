import json
import time

import pytest

from common import auth, cv, response, users, validate
from common.errors import BadRequest, Forbidden, Unauthorized
from common.response import Router


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret")


def test_token_roundtrip():
    token = auth.sign_token({"sub": "u1", "role": "ETU"})
    assert auth.verify_token(token)["sub"] == "u1"


def test_token_expired():
    with pytest.raises(Unauthorized):
        auth.verify_token(auth.sign_token({"sub": "u1"}, ttl_seconds=-1))


def test_token_tampered():
    head, payload, sig = auth.sign_token({"sub": "u1", "role": "ETU"}).split(".")
    forged = auth._b64e(json.dumps({"sub": "u1", "role": "ADM", "exp": time.time() + 99}).encode())
    with pytest.raises(Unauthorized):
        auth.verify_token(f"{head}.{forged}.{sig}")


def test_password():
    stored = auth.hash_password("Test1234!", iterations=1000)
    assert auth.check_password("Test1234!", stored)
    assert not auth.check_password("wrong", stored)


def test_role_check():
    with pytest.raises(Forbidden):
        auth.check_role({"role": "ETU"}, ("ENT",))
    auth.check_role({"role": "ENT"}, ("ENT",))


def test_validate():
    with pytest.raises(BadRequest):
        validate.require({"a": 1}, "a", "b")
    with pytest.raises(BadRequest):
        validate.as_enum("X", "role", ("ETU", "ENT"))
    assert validate.normalize("  Génie Logiciel ") == "genie logiciel"


def _event(route, token=None):
    headers = {"authorization": f"Bearer {token}"} if token else {}
    return {"routeKey": route, "headers": headers, "requestContext": {"requestId": "r1"}}


def test_router():
    router = Router()

    @router.route("GET /pub", public=True)
    def pub(req):
        return {"ok": True}

    @router.route("GET /ent", roles=("ENT",))
    def ent(req):
        return 201, {"user": req.user_id}

    assert router.handle(_event("GET /pub"), None)["statusCode"] == 200
    assert router.handle(_event("GET /ent"), None)["statusCode"] == 401
    student = auth.sign_token({"sub": "u1", "role": "ETU"})
    assert router.handle(_event("GET /ent", student), None)["statusCode"] == 403
    company = auth.sign_token({"sub": "c1", "role": "ENT"})
    res = router.handle(_event("GET /ent", company), None)
    assert res["statusCode"] == 201 and json.loads(res["body"])["user"] == "c1"
    res = router.handle(_event("GET /nope"), None)
    body = json.loads(res["body"])
    assert res["statusCode"] == 404 and body["error"]["requestId"] == "r1"


def test_204_has_an_empty_body_and_other_statuses_keep_json():
    assert response.respond(204)["body"] == ""
    assert response.respond(204, None)["statusCode"] == 204
    assert json.loads(response.respond(200, {"a": 1})["body"]) == {"a": 1}
    assert json.loads(response.respond(200)["body"]) == {}


def test_router_returns_204_without_body():
    router = Router()

    @router.route("DELETE /thing", public=True)
    def delete(req):
        return 204, None

    res = router.handle({"routeKey": "DELETE /thing", "headers": {}, "requestContext": {}}, None)
    assert res["statusCode"] == 204 and res["body"] == ""


def test_public_user_is_an_allow_list_with_bio_links_and_cv():
    from decimal import Decimal
    item = {"userId": "s1", "email": "s@pfe.test", "role": "ETU", "firstName": "S", "lastName": "B",
            "passwordHash": "x", "gsiAll": "ALL", "sansStageEtab": "ETAB1", "cvKey": "cvs/s1/cv.pdf",
            "skills": {"b", "a"}, "activeCount": Decimal(2), "bio": "Hi",
            "links": {"github": "https://github.com/x", "twitter": "https://x.com/y"},
            "cvFileName": "cv.pdf", "cvSize": Decimal(10), "cvUploadedAt": "2026-10-01T00:00:00Z"}
    out = users.public_user(item)
    assert out["skills"] == ["a", "b"] and out["activeCount"] == 2
    assert out["bio"] == "Hi" and out["links"] == {"github": "https://github.com/x"}
    assert out["cv"] == {"fileName": "cv.pdf", "size": 10, "uploadedAt": "2026-10-01T00:00:00Z"}
    assert not {"passwordHash", "gsiAll", "sansStageEtab", "cvKey", "cvFileName", "cvSize",
                "cvUploadedAt"} & set(out)
    assert "cvs/" not in json.dumps(out)


def test_public_user_defaults_and_cv_only_for_students():
    student = users.public_user({"userId": "s1", "role": "ETU"})
    assert student["bio"] == "" and student["links"] == {} and student["cv"] is None
    company = users.public_user({"userId": "co1", "role": "ENT", "cvUploadedAt": "x"})
    assert company["bio"] == "" and company["links"] == {} and "cv" not in company
    assert users.cv_info({"cvFileName": "a.pdf"}) is None  # cvUploadedAt decides


def test_cv_conventions(monkeypatch):
    assert cv.cv_key("u-1") == "cvs/u-1/cv.pdf"
    assert (cv.CV_MAX_BYTES, cv.CV_EXPIRES_IN) == (5 * 1024 * 1024, 300)
    monkeypatch.delenv("CV_BUCKET", raising=False)
    monkeypatch.delenv("BUCKET_CONVENTIONS", raising=False)
    with pytest.raises(RuntimeError):
        cv.cv_bucket()
    monkeypatch.setenv("BUCKET_CONVENTIONS", "docs")
    assert cv.cv_bucket() == "docs"
    monkeypatch.setenv("CV_BUCKET", "override")
    assert cv.cv_bucket() == "override"

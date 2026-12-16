import base64
import json
import importlib.util
from pathlib import Path

from support import (PDF_BYTES, cv_object_exists, invoke, put_cv_object,  # noqa: F401
                     read_item, stack, store_application, store_student, store_user, table_of)

import pytest

LAMBDAS = Path(__file__).resolve().parents[2] / "lambdas"
_spec = importlib.util.spec_from_file_location("auth_handler", LAMBDAS / "auth" / "handler.py")
auth_handler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auth_handler)


def test_me_update(stack):
    store_student("s1", etab="ETAB1", skills={"python"})
    status, body = invoke(auth_handler, "PUT /v1/me", ("s1", "ETU", "ETAB1"), {
        "firstName": "Samir", "gouvernorat": "Sfax", "skills": ["Docker", "Java"]})
    assert status == 200
    assert body["firstName"] == "Samir" and body["gouvernorat"] == "Sfax"
    assert body["skills"] == ["docker", "java"] and body["role"] == "ETU"

    status, me = invoke(auth_handler, "GET /v1/me", ("s1", "ETU", "ETAB1"))
    assert status == 200 and me["skills"] == ["docker", "java"]

    assert invoke(auth_handler, "PUT /v1/me", ("s1", "ETU", "ETAB1"), {"role": "ADM"})[0] == 400
    assert invoke(auth_handler, "GET /v1/me", ("s1", "ETU", "ETAB1"))[1]["role"] == "ETU"


# ============================================================ profile: bio, links, CV
STU = ("s1", "ETU")
ME = "PUT /v1/me"


def fields(err):
    return err["error"]["details"]["fields"]


# ------------------------------------------------------------- bio, links
def test_get_me_always_returns_bio_links_and_cv_for_students(stack):
    store_student("s1")
    me = invoke(auth_handler, "GET /v1/me", STU)[1]
    assert me["bio"] == "" and me["links"] == {} and me["cv"] is None
    assert not {"cvKey", "authProvider", "gsiAll", "sansStageEtab"} & set(me)
    store_user("co1", "ENT", companyName="Acme")
    ent = invoke(auth_handler, "GET /v1/me", ("co1", "ENT"))[1]
    assert ent["bio"] == "" and ent["links"] == {} and "cv" not in ent


def test_bio_is_normalized_stored_and_cleared(stack):
    store_student("s1")
    body = invoke(auth_handler, ME, STU, {"bio": "  Line one\r\nLine two\r  "})[1]
    assert body["bio"] == "Line one\nLine two"
    assert read_item("users", userId="s1")["bio"] == "Line one\nLine two"
    assert invoke(auth_handler, ME, STU, {"bio": ""})[1]["bio"] == ""
    assert "bio" not in read_item("users", userId="s1")  # attribute omitted when empty


def test_bio_limits(stack):
    store_student("s1")
    assert invoke(auth_handler, ME, STU, {"bio": "é" * 500})[0] == 200
    code, err = invoke(auth_handler, ME, STU, {"bio": "x" * 501})
    assert code == 400 and fields(err) == ["bio"]
    assert fields(invoke(auth_handler, ME, STU, {"bio": 12})[1]) == ["bio"]


def test_links_are_normalized_merged_and_removed_key_by_key(stack):
    store_student("s1")
    body = invoke(auth_handler, ME, STU, {"links": {"linkedin": "HTTPS://WWW.LinkedIn.COM/in/Sara"}})[1]
    assert body["links"] == {"linkedin": "https://www.linkedin.com/in/Sara"}
    body = invoke(auth_handler, ME, STU, {"links": {"github": "https://github.com/sara",
                                          "portfolio": "https://Sara.dev:8443/x?y=1#z"}})[1]
    assert body["links"] == {"linkedin": "https://www.linkedin.com/in/Sara",
                             "github": "https://github.com/sara",
                             "portfolio": "https://sara.dev:8443/x?y=1#z"}
    body = invoke(auth_handler, ME, STU, {"links": {"linkedin": ""}})[1]  # "" removes, unsent keys unchanged
    assert body["links"] == {"github": "https://github.com/sara",
                             "portfolio": "https://sara.dev:8443/x?y=1#z"}
    body = invoke(auth_handler, ME, STU, {"links": {"github": "", "portfolio": ""}})[1]
    assert body["links"] == {}
    assert "links" not in read_item("users", userId="s1")  # empty map omitted


def test_removing_links_that_do_not_exist_is_a_noop(stack):
    store_student("s1")
    code, body = invoke(auth_handler, ME, STU, {"links": {"github": ""}})
    assert code == 200 and body["links"] == {}


@pytest.mark.parametrize("key,value", [
    ("linkedin", "http://www.linkedin.com/in/x"),
    ("linkedin", "https://evil.com/linkedin.com"),
    ("linkedin", "https://linkedin.com.evil.com/in/x"),
    ("linkedin", "https://www.linkedin.com:8443/in/x"),
    ("github", "https://gitlab.com/x"),
    ("github", "https://user:pass@github.com/x"),
    ("github", "https://github.com@evil.com/x"),
    ("portfolio", "javascript:alert(1)"),
    ("portfolio", "JavaScript://x.com/%0aalert(1)"),
    ("portfolio", "data:text/html,<script>alert(1)</script>"),
    ("portfolio", "ftp://example.com"),
    ("portfolio", "//example.com"),
    ("portfolio", "example.com"),
    ("portfolio", "https://exa mple.com"),
    ("portfolio", "https://example.com/a\nb"),
    ("portfolio", "https://example.com:99999"),
    ("portfolio", "https://-bad-.com."),
    ("portfolio", "https://" + "a" * 195 + ".com"),
    ("portfolio", 42),
])
def test_rejected_links(stack, key, value):
    store_student("s1")
    code, err = invoke(auth_handler, ME, STU, {"links": {key: value}})
    assert code == 400 and fields(err) == [f"links.{key}"]
    assert "links" not in read_item("users", userId="s1")


def test_link_shape_errors_report_every_bad_field(stack):
    store_student("s1")
    code, err = invoke(auth_handler, ME, STU, {"bio": "x" * 600, "links": {"twitter": "https://x.com/a",
                                                                  "github": "http://github.com/a"}})
    assert code == 400 and fields(err) == ["bio", "links.github", "links.twitter"]
    assert fields(invoke(auth_handler, ME, STU, {"links": ["https://a.com"]})[1]) == ["links"]


def test_whitelist_per_role(stack):
    store_student("s1")
    store_user("co1", "ENT", companyName="Acme")
    store_user("t1", "ENS", etab="ETAB1")
    store_user("r1", "RESP", etab="ETAB1")
    store_user("a1", "ADM")
    for user in (("co1", "ENT"), ("t1", "ENS"), ("r1", "RESP"), ("a1", "ADM"), STU):
        assert invoke(auth_handler, ME, user, {"bio": "hi", "links": {"github": "https://github.com/x"}})[0] == 200
    # outside the role's whitelist: 400 with details.fields (an array)
    code, err = invoke(auth_handler, ME, ("co1", "ENT"), {"skills": ["a"], "bio": "ok"})
    assert code == 400 and fields(err) == ["skills"]
    assert fields(invoke(auth_handler, ME, ("t1", "ENS"), {"companyName": "x"})[1]) == ["companyName"]
    assert fields(invoke(auth_handler, ME, STU, {"etab": "ETAB2", "role": "ADM"})[1]) == ["etab", "role"]
    assert fields(invoke(auth_handler, ME, ("a1", "ADM"), {"department": "x"})[1]) == ["department"]
    assert invoke(auth_handler, ME, STU, {})[0] == 400


def test_skills_rule_is_kept_and_limited_to_ten(stack):
    store_student("s1")
    assert invoke(auth_handler, ME, STU, {"skills": ["Python", "ÉCOLE"]})[1]["skills"] == ["ecole", "python"]
    assert invoke(auth_handler, ME, STU, {"skills": [f"s{i}" for i in range(11)]})[0] == 400


def test_recommender_only_triggered_by_matching_fields(stack, monkeypatch):
    store_student("s1")
    calls = []
    monkeypatch.setattr(auth_handler, "_trigger_recommender", lambda req, sid: calls.append(sid))
    invoke(auth_handler, ME, STU, {"bio": "x", "links": {"github": "https://github.com/x"}, "firstName": "A"})
    assert calls == []
    invoke(auth_handler, ME, STU, {"gouvernorat": "Sfax"})
    invoke(auth_handler, ME, STU, {"skills": ["go"]})
    assert calls == ["s1", "s1"]


# ------------------------------------------------------------ upload URL
def test_cv_upload_url_is_a_presigned_post_for_the_fixed_key(stack):
    store_student("s1")
    code, body = invoke(auth_handler, "POST /v1/me/cv-upload-url", STU)
    assert code == 200 and body["key"] == "cvs/s1/cv.pdf" and body["expiresIn"] == 300
    assert body["fields"]["Content-Type"] == "application/pdf"
    policy = json.loads(base64.b64decode(body["fields"]["policy"]))
    conditions = policy["conditions"]
    assert ["content-length-range", 1, 5242880] in conditions
    assert {"Content-Type": "application/pdf"} in conditions
    assert {"key": "cvs/s1/cv.pdf"} in conditions
    assert read_item("users", userId="s1").get("cvKey") is None  # nothing written, nothing visible
    assert invoke(auth_handler, "POST /v1/me/cv-upload-url", ("co1", "ENT"))[0] == 403


# --------------------------------------------------------------- confirm
CONFIRM = "POST /v1/me/cv/confirm"


def active_apps():
    for offer, status in (("o1", "PENDING"), ("o2", "ACCEPTED"), ("o3", "REJECTED"),
                          ("o4", "WITHDRAWN")):
        store_application("s1", offer, "co1", status, cvAvailable=False,
                        updatedAt="2026-09-11T10:00:00Z")


def test_confirm_without_upload_is_409(stack):
    store_student("s1")
    code, err = invoke(auth_handler, CONFIRM, STU, {"fileName": "cv.pdf"})
    assert code == 409 and err["error"]["code"] == "CV_NOT_UPLOADED"


def test_confirm_valid_pdf_stores_metadata_and_flags_active_applications(stack):
    store_student("s1", cvKey="cvs/s1/legacy.pdf")
    active_apps()
    put_cv_object(stack, "s1")
    code, body = invoke(auth_handler, CONFIRM, STU, {"fileName": "C:\\docs\\..\\My CV.pdf"})
    assert code == 200
    assert body["fileName"] == "My CV.pdf" and body["size"] == len(PDF_BYTES)
    assert body["uploadedAt"].endswith("Z") and set(body) == {"fileName", "size", "uploadedAt"}
    user = read_item("users", userId="s1")
    assert user["cvFileName"] == "My CV.pdf" and user["cvSize"] == len(PDF_BYTES)
    assert user["cvUploadedAt"] == body["uploadedAt"] and "cvKey" not in user
    flags = {o: read_item("applications", studentId="s1", offerId=o) for o in ("o1", "o2", "o3", "o4")}
    assert flags["o1"]["cvAvailable"] is True and flags["o2"]["cvAvailable"] is True
    assert flags["o3"]["cvAvailable"] is False and flags["o4"]["cvAvailable"] is False
    assert flags["o1"]["updatedAt"] == "2026-09-11T10:00:00Z"  # untouched
    me = invoke(auth_handler, "GET /v1/me", STU)[1]
    assert me["cv"] == body and "cvs/" not in json.dumps(me)


def test_confirm_replaces_a_previous_cv(stack):
    store_student("s1", cvFileName="old.pdf", cvSize=1, cvUploadedAt="2026-01-01T00:00:00Z")
    put_cv_object(stack, "s1")
    assert invoke(auth_handler, CONFIRM, STU, {"fileName": "new.pdf"})[1]["fileName"] == "new.pdf"


def test_confirm_oversized_file_is_400_and_clears_everything(stack):
    store_student("s1", cvFileName="old.pdf", cvSize=1, cvUploadedAt="2026-01-01T00:00:00Z")
    active_apps()
    table_of("applications").update_item(Key={"studentId": "s1", "offerId": "o1"},
                                    UpdateExpression="SET cvAvailable = :t",
                                    ExpressionAttributeValues={":t": True})
    put_cv_object(stack, "s1", body=b"%PDF-" + b"0" * (5 * 1024 * 1024))
    code, err = invoke(auth_handler, CONFIRM, STU, {"fileName": "big.pdf"})
    assert code == 400 and err["error"]["details"]["reason"] == "FILE_TOO_LARGE"
    assert not cv_object_exists(stack, "s1")
    user = read_item("users", userId="s1")
    assert not {"cvFileName", "cvSize", "cvUploadedAt"} & set(user)
    assert read_item("applications", studentId="s1", offerId="o1")["cvAvailable"] is False


@pytest.mark.parametrize("body,ctype", [(b"hello world", "application/pdf"),
                                         (PDF_BYTES, "text/plain"), (b"", "application/pdf")])
def test_confirm_not_a_pdf_is_400(stack, body, ctype):
    store_student("s1")
    put_cv_object(stack, "s1", body=body, content_type=ctype)
    code, err = invoke(auth_handler, CONFIRM, STU, {"fileName": "x.pdf"})
    assert code == 400 and err["error"]["details"]["reason"] == "NOT_A_PDF"
    assert not cv_object_exists(stack, "s1") and "cvUploadedAt" not in read_item("users", userId="s1")


@pytest.mark.parametrize("payload", [{}, {"fileName": ""}, {"fileName": "   "}, {"fileName": "x" * 151},
                                      {"fileName": 3}, {"fileName": "a/.."}, {"fileName": "ok.pdf", "x": 1}])
def test_confirm_file_name_validation(stack, payload):
    store_student("s1")
    put_cv_object(stack, "s1")
    code, err = invoke(auth_handler, CONFIRM, STU, payload)
    assert code == 400 and err["error"]["details"]["fields"]
    assert "cvUploadedAt" not in read_item("users", userId="s1")


def test_confirm_tolerates_application_update_failures(stack, monkeypatch):
    store_student("s1")
    active_apps()
    put_cv_object(stack, "s1")
    real = auth_handler._active_application_keys
    # one listed application left the active set meanwhile: its conditional update fails
    table_of("applications").update_item(Key={"studentId": "s1", "offerId": "o2"},
                                    UpdateExpression="SET #s = :r", ExpressionAttributeNames={"#s": "status"},
                                    ExpressionAttributeValues={":r": "REJECTED"})
    monkeypatch.setattr(auth_handler, "_active_application_keys",
                        lambda sid: [{"studentId": "s1", "offerId": "o2"}] + real(sid))
    code, _ = invoke(auth_handler, CONFIRM, STU, {"fileName": "cv.pdf"})
    assert code == 200
    assert read_item("applications", studentId="s1", offerId="o1")["cvAvailable"] is True
    assert read_item("applications", studentId="s1", offerId="o2")["cvAvailable"] is False


def test_confirm_never_fails_after_the_users_update(stack, monkeypatch):
    store_student("s1")
    put_cv_object(stack, "s1")
    monkeypatch.setattr(auth_handler, "_active_application_keys",
                        lambda sid: (_ for _ in ()).throw(RuntimeError("boom")))
    assert invoke(auth_handler, CONFIRM, STU, {"fileName": "cv.pdf"})[0] == 200
    assert read_item("users", userId="s1")["cvFileName"] == "cv.pdf"


def test_cv_routes_are_student_only(stack):
    store_user("co1", "ENT", companyName="Acme")
    ent = ("co1", "ENT")
    assert invoke(auth_handler, CONFIRM, ent, {"fileName": "x"})[0] == 403
    assert invoke(auth_handler, "GET /v1/me/cv-url", ent)[0] == 403
    assert invoke(auth_handler, "DELETE /v1/me/cv", ent)[0] == 403
    assert invoke(auth_handler, CONFIRM, None, {"fileName": "x"})[0] == 401


# ----------------------------------------------------------------- cv-url
def test_my_cv_url(stack):
    store_student("s1")
    code, err = invoke(auth_handler, "GET /v1/me/cv-url", STU)
    assert code == 404 and err["error"]["code"] == "CV_NOT_FOUND"
    put_cv_object(stack, "s1")
    invoke(auth_handler, CONFIRM, STU, {"fileName": "cv.pdf"})
    code, body = invoke(auth_handler, "GET /v1/me/cv-url", STU)
    assert code == 200 and body["expiresIn"] == 300
    assert "cvs/s1/cv.pdf" in body["url"] and "X-Amz-Expires=300" in body["url"]
    assert "inline" in body["url"]


# ----------------------------------------------------------------- delete
def test_delete_clears_profile_flags_and_object(stack):
    store_student("s1")
    active_apps()
    put_cv_object(stack, "s1")
    invoke(auth_handler, CONFIRM, STU, {"fileName": "cv.pdf"})
    assert read_item("applications", studentId="s1", offerId="o1")["cvAvailable"] is True
    # a rejected application keeps its last value
    table_of("applications").update_item(Key={"studentId": "s1", "offerId": "o3"},
                                    UpdateExpression="SET cvAvailable = :t",
                                    ExpressionAttributeValues={":t": True})
    code, body = invoke(auth_handler, "DELETE /v1/me/cv", STU)
    assert code == 204 and body is None
    user = read_item("users", userId="s1")
    assert not {"cvFileName", "cvSize", "cvUploadedAt", "cvKey"} & set(user)
    assert read_item("applications", studentId="s1", offerId="o1")["cvAvailable"] is False
    assert read_item("applications", studentId="s1", offerId="o2")["cvAvailable"] is False
    assert read_item("applications", studentId="s1", offerId="o3")["cvAvailable"] is True
    assert not cv_object_exists(stack, "s1")
    assert invoke(auth_handler, "GET /v1/me", STU)[1]["cv"] is None
    assert invoke(auth_handler, "GET /v1/me/cv-url", STU)[0] == 404


def test_delete_is_idempotent_and_removes_unconfirmed_uploads(stack):
    store_student("s1")
    assert invoke(auth_handler, "DELETE /v1/me/cv", STU)[0] == 204
    put_cv_object(stack, "s1")  # uploaded, never confirmed
    assert invoke(auth_handler, "DELETE /v1/me/cv", STU)[0] == 204
    assert not cv_object_exists(stack, "s1")
    assert invoke(auth_handler, "DELETE /v1/me/cv", STU)[0] == 204

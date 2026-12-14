"""GET /v1/conventions/{id}/pdf-url and the final PDF written at approval."""
import urllib.parse

import pytest

from common import convention_pdf
from support import (COMPANY, COMPANY_VALUES, RESP, STUDENT, approved_convention, conventions_call,
                     fill_convention, handler_module, new_filled_convention, read_item,
                     sign_as, stack, store_user, table_of)  # noqa: F401

CONTRACT_URL = "GET /v1/conventions/{id}/pdf-url"


def pdf_url(user, cid):
    return conventions_call(CONTRACT_URL, user, None, cid)


def objects(stack, prefix):
    listing = stack["s3"].list_objects_v2(Bucket=stack["bucket"], Prefix=prefix)
    return [o["Key"] for o in listing.get("Contents", [])]


def final_key_of(cid):
    item = read_item("conventions", conventionId=cid)
    return convention_pdf.final_key(cid, item["finalSha256"])


@pytest.fixture
def renders(monkeypatch):
    """Every call of the renderer as (kind, public_url), the real renderer still runs."""
    real, seen = convention_pdf.render_convention_pdf, []

    def spy(convention, kind, public_url, compress=True):
        seen.append((kind, public_url))
        return real(convention, kind, public_url, compress)

    monkeypatch.setattr(convention_pdf, "render_convention_pdf", spy)
    return seen


# ------------------------------------------------------------------------ FINAL
def test_approval_uploads_the_final_pdf_under_the_hash_key(stack, renders):
    cid = approved_convention()
    item = read_item("conventions", conventionId=cid)
    key = f"conventions/{cid}/final-{item['finalSha256'][:16]}.pdf"
    assert item["finalSha256"] == item["frozenHash"] == item["documentHash"]  # the DOCUMENT hash
    assert objects(stack, "conventions/") == [key]
    head = stack["s3"].head_object(Bucket=stack["bucket"], Key=key)
    assert head["ContentType"] == "application/pdf"
    assert stack["s3"].get_object(Bucket=stack["bucket"], Key=key)["Body"].read().startswith(b"%PDF")
    assert [kind for kind, _ in renders] == ["FINAL"]


@pytest.mark.parametrize("user", [STUDENT, COMPANY, RESP], ids=["student", "company", "resp"])
def test_every_signatory_gets_the_final_pdf_url(stack, renders, user):
    cid = approved_convention()
    status, body = pdf_url(user, cid)
    assert status == 200 and body["kind"] == "FINAL" and body["expiresIn"] == 300
    assert set(body) == {"url", "expiresIn", "kind"}
    assert len(renders) == 1  # generated at approval, only fetched here
    assert urllib.parse.urlparse(body["url"]).path.endswith(final_key_of(cid))


def test_the_presigned_url_carries_the_content_type_and_the_disposition(stack):
    cid = approved_convention()
    _, body = pdf_url(STUDENT, cid)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(body["url"]).query)
    assert query["response-content-type"] == ["application/pdf"]
    ref = read_item("conventions", conventionId=cid)["shortRef"]
    assert query["response-content-disposition"] == [f'inline; filename="Convention-{ref}.pdf"']
    assert query["X-Amz-Expires"] == ["300"]


def test_a_missing_final_file_is_regenerated_and_then_cached(stack, renders):
    cid = approved_convention()
    key = final_key_of(cid)
    stack["s3"].delete_object(Bucket=stack["bucket"], Key=key)
    assert pdf_url(RESP, cid)[0] == 200
    assert objects(stack, "conventions/") == [key]
    assert pdf_url(RESP, cid)[0] == 200
    assert [kind for kind, _ in renders] == ["FINAL", "FINAL"]  # approval + regeneration, not the 3rd


def test_the_qr_base_url_is_public_app_url(stack, renders, monkeypatch):
    monkeypatch.setenv("PUBLIC_APP_URL", "https://demo.example.test")
    approved_convention()
    assert renders == [("FINAL", "https://demo.example.test")]


def test_a_renderer_failure_at_approval_does_not_fail_the_approval(stack, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("renderer down")

    cid = new_filled_convention()
    sign_as(STUDENT, cid)
    sign_as(COMPANY, cid)
    real = convention_pdf.render_convention_pdf
    monkeypatch.setattr(convention_pdf, "render_convention_pdf", boom)
    body = sign_as(RESP, cid)
    assert body["state"] == "APPROVED" and body["finalSha256"] == body["documentHash"]
    assert objects(stack, "conventions/") == []
    assert '"final_pdf_failed"' in capsys.readouterr().out
    monkeypatch.setattr(convention_pdf, "render_convention_pdf", real)  # back: generated lazily
    assert pdf_url(STUDENT, cid)[1]["kind"] == "FINAL"
    assert len(objects(stack, "conventions/")) == 1


def test_an_s3_failure_at_approval_does_not_fail_it_either(stack, monkeypatch):
    cid = new_filled_convention()
    sign_as(STUDENT, cid)
    sign_as(COMPANY, cid)
    monkeypatch.delenv("BUCKET_CONVENTIONS")
    assert sign_as(RESP, cid)["state"] == "APPROVED"


def test_a_modification_and_a_new_approval_use_a_new_final_file(stack):
    cid = approved_convention()
    first = final_key_of(cid)
    status, _ = conventions_call("POST /v1/conventions/{id}/request-modification", STUDENT,
                                 {"reason": "erreur"}, cid)
    assert status == 200
    assert read_item("conventions", conventionId=cid).get("finalSha256") is None
    assert pdf_url(STUDENT, cid)[1]["kind"] == "PREVIEW"  # no longer approved
    fill_convention(cid, company={**COMPANY_VALUES, "company_address": "Nouvelle adresse"})
    assert conventions_call("POST /v1/conventions/{id}/submit", RESP, None, cid)[0] == 200
    for user in (STUDENT, COMPANY, RESP):
        sign_as(user, cid)
    second = final_key_of(cid)
    assert second != first
    assert set(objects(stack, "conventions/")) == {first, second}
    status, body = pdf_url(COMPANY, cid)
    assert body["kind"] == "FINAL" and urllib.parse.urlparse(body["url"]).path.endswith(second)


def test_a_reapproval_without_any_change_reuses_the_same_final_file(stack, renders):
    cid = approved_convention()
    first = final_key_of(cid)
    conventions_call("POST /v1/conventions/{id}/request-modification", STUDENT, None, cid)
    conventions_call("POST /v1/conventions/{id}/submit", RESP, None, cid)
    for user in (STUDENT, COMPANY, RESP):
        sign_as(user, cid)
    assert final_key_of(cid) == first and objects(stack, "conventions/") == [first]
    assert [kind for kind, _ in renders] == ["FINAL"]


def test_a_final_pdf_is_refused_when_the_stored_values_no_longer_match_the_hash(stack):
    cid = approved_convention()
    table_of("conventions").update_item(
        Key={"conventionId": cid}, UpdateExpression="SET #v.#k = :x",
        ExpressionAttributeNames={"#v": "values", "#k": "student_level"},
        ExpressionAttributeValues={":x": "falsifié"})
    status, body = pdf_url(STUDENT, cid)
    assert status == 500 and "falsifi" not in str(body)


# ---------------------------------------------------------------------- PREVIEW
def test_a_preview_is_generated_on_demand_and_cached_by_hash(stack, renders):
    cid = new_filled_convention()
    item = read_item("conventions", conventionId=cid)
    key = convention_pdf.preview_key(cid, item["documentHash"])
    status, body = pdf_url(STUDENT, cid)
    assert status == 200 and body["kind"] == "PREVIEW" and body["expiresIn"] == 300
    assert objects(stack, "previews/") == [key]
    assert stack["s3"].head_object(Bucket=stack["bucket"], Key=key)["ContentType"] == "application/pdf"
    assert pdf_url(COMPANY, cid)[1]["kind"] == "PREVIEW"
    assert [kind for kind, _ in renders] == ["PREVIEW"]  # the second call hit the cache
    # a new document gives a new key
    fill_convention(cid, student={"student_level": "4e année"})
    pdf_url(STUDENT, cid)
    assert len(objects(stack, "previews/")) == 2
    assert [kind for kind, _ in renders] == ["PREVIEW", "PREVIEW"]


def test_a_preview_exists_in_every_state_but_approved(stack):
    cid = new_filled_convention()
    assert pdf_url(RESP, cid)[1]["kind"] == "PREVIEW"                     # SUBMITTED
    sign_as(STUDENT, cid)
    assert pdf_url(RESP, cid)[1]["kind"] == "PREVIEW"                     # SIGNED_STUDENT
    sign_as(COMPANY, cid)
    assert pdf_url(RESP, cid)[1]["kind"] == "PREVIEW"                     # SIGNED_COMPANY
    sign_as(RESP, cid)
    assert pdf_url(RESP, cid)[1]["kind"] == "FINAL"


def test_an_incomplete_draft_can_be_previewed(stack):
    from support import open_convention
    cid = open_convention()["conventionId"]
    status, body = pdf_url(STUDENT, cid)
    assert (status, body["kind"]) == (200, "PREVIEW")


def test_the_preview_has_the_watermark_and_the_final_has_none(stack, monkeypatch):
    real, texts = convention_pdf.render_convention_pdf, {}

    def spy(convention, kind, public_url, compress=True):
        texts[kind] = real(convention, kind, public_url, compress=False)
        return real(convention, kind, public_url, compress)

    monkeypatch.setattr(convention_pdf, "render_convention_pdf", spy)
    cid = new_filled_convention()
    pdf_url(STUDENT, cid)
    for user in (STUDENT, COMPANY, RESP):
        sign_as(user, cid)
    from support import pdf_text
    assert "DOCUMENT NON SIGNÉ" in pdf_text(texts["PREVIEW"])
    assert "DOCUMENT NON SIGNÉ" not in pdf_text(texts["FINAL"])


# --------------------------------------------------------------- authorization
OTHERS = {"another student": ("stu-2", "ETU", "ETAB1"), "another company": ("comp-2", "ENT"),
          "a responsable of another institution": ("resp-9", "RESP", "ETAB2"),
          "an administrator": ("adm-1", "ADM"), "a teacher": ("ens-1", "ENS", "ETAB1")}


@pytest.mark.parametrize("who", list(OTHERS))
@pytest.mark.parametrize("state", ["preview", "final"])
def test_only_the_signatories_get_a_pdf_url(stack, who, state):
    cid = approved_convention() if state == "final" else new_filled_convention()
    status, body = pdf_url(OTHERS[who], cid)
    assert status == 403 and "url" not in body
    assert not [k for k in objects(stack, "previews/") if state == "preview"]  # nothing rendered


def test_an_unknown_convention_is_404_and_no_token_is_401(stack):
    assert pdf_url(STUDENT, "00000000-0000-4000-8000-000000000000")[0] == 404
    status, _ = conventions_call(CONTRACT_URL, None, None, "x")
    assert status == 401


def test_a_responsable_of_the_same_institution_who_is_not_the_first_one_is_a_signatory(stack):
    cid = approved_convention()
    store_user("resp-2", "RESP", etab="ETAB1")
    assert pdf_url(("resp-2", "RESP", "ETAB1"), cid)[0] == 200


def test_no_not_implemented_route_is_left_in_the_conventions_lambda(stack):
    module = handler_module("conventions")
    assert "NOT_IMPLEMENTED" not in open(module.__file__, encoding="utf-8").read()
    assert not hasattr(module, "_not_implemented")

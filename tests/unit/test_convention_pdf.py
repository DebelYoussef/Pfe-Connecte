"""common/convention_pdf.py: the rendering of a convention (no AWS except the logo test)."""
import hashlib
import io
import json
import re
import subprocess
import sys

import pytest

import seed
from common import convention_doc, convention_pdf
from support import ROOT, pdf_text, stack  # noqa: F401

CID = "11111111-2222-3333-4444-555555555555"
APP = "https://app.example.test"


def snapshot(**changes):
    template = {**seed.default_template(), "etab": "ETAB1", "version": 1, "createdAt": "2026-09-01"}
    template.update(changes)
    return template


def convention(values=None, signatures=(), short_ref="PFE-2026-0007", **changes):
    snap = changes.pop("snap", None) or snapshot()
    values = {"student_level": "3e année", "student_birth_date": "2002-05-04",
              "student_cin": "SENTINEL-cin-0123", **(values or {})}
    return {"conventionId": CID, "templateSnapshot": snap, "values": values,
            "shortRef": short_ref, "signatures": list(signatures), **changes}


def doc_hash(conv):
    return convention_doc.hash_convention(conv["templateSnapshot"], conv["values"])


def text_of(conv, kind, compress=False):
    return pdf_text(convention_pdf.render_convention_pdf(conv, kind, APP, compress=compress))


def pages(data):
    return len(re.findall(rb"/Type /Page[^s]", data))


# ------------------------------------------------------------------------- output
@pytest.mark.parametrize("kind", ["FINAL", "PREVIEW"])
def test_rendering_is_deterministic_and_is_a_pdf(kind):
    conv = convention()
    first = convention_pdf.render_convention_pdf(conv, kind, APP)
    second = convention_pdf.render_convention_pdf(conv, kind, APP)
    assert first == second
    assert first.startswith(b"%PDF")


def test_uncompressed_output_is_deterministic_too():
    conv = convention()
    assert (convention_pdf.render_convention_pdf(conv, "FINAL", APP, compress=False)
            == convention_pdf.render_convention_pdf(conv, "FINAL", APP, compress=False))


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        convention_pdf.render_convention_pdf(convention(), "DRAFT", APP)


def test_the_module_does_not_import_reportlab_or_pillow():
    code = ("import sys; sys.path[:0] = [%r]; from common import convention_pdf; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('reportlab', 'PIL')))"
            % str(ROOT / "lambdas"))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# ------------------------------------------------------------------------ content
def test_the_text_of_a_final_pdf():
    conv = convention(signatures=[{"role": "ETU", "signedAt": "2026-10-01T10:00:00Z",
                                   "hash": "ab" * 32}])
    text = text_of(conv, "FINAL")
    flat = " ".join(text.split())  # a long line is wrapped in several strings
    for expected in ("Convention de stage", "Établissement d'accueil", "Raison sociale",
                     "Article 1 — [titre à remplacer]", "PFE-2026-0007", "FO-PFE-01",
                     "Rév. 00", "Édition 2026", doc_hash(conv), "Empreinte SHA-256",
                     "Page 1 / ", "République Tunisienne", "L'élève stagiaire",
                     "Signature et cachet de l'entreprise",
                     "Signé électroniquement le 01/10/2026 · " + "ab" * 6,
                     "Vérifiez l'authenticité de ce document en scannant le code."):
        assert expected in flat, expected
    assert "DOCUMENT NON SIGNÉ" not in text
    assert text.count("Signé électroniquement") == 1  # only the signatures that exist


def test_the_text_of_a_preview_has_the_watermark_and_no_signature_or_qr_line():
    conv = convention(signatures=[{"role": "ETU", "signedAt": "2026-10-01T10:00:00Z",
                                   "hash": "ab" * 32}])
    text = text_of(conv, "PREVIEW")
    assert "DOCUMENT NON SIGNÉ" in text
    assert "Signé électroniquement" not in text and "Vérifiez" not in text
    assert doc_hash(conv) in text and "Convention de stage" in text


def test_sensitive_values_are_printed_and_missing_required_values_are_dotted():
    text = text_of(convention(), "FINAL")
    assert "SENTINEL-cin-0123" in text            # sensitive, printed for the signatories
    assert "02/05/2002" not in text and "04/05/2002" in text  # dates in the French order
    assert "." * 60 in text                       # required and empty: dotted line


def test_the_watermark_is_on_every_page():
    snap = snapshot()
    snap["articles"][0]["text"] = "Texte de l'article. " * 1500
    text = text_of(convention(snap=snap), "PREVIEW")
    data = convention_pdf.render_convention_pdf(convention(snap=snap), "PREVIEW", APP,
                                                compress=False)
    assert pages(data) >= 2
    assert text.count("DOCUMENT NON SIGNÉ") == pages(data)
    assert text.count("Empreinte SHA-256") == pages(data)


def test_qr_code_encodes_the_verification_url_for_final_only(monkeypatch):
    from reportlab.graphics.barcode import qr
    seen = []
    real = qr.QrCodeWidget

    def spy(value, *args, **kwargs):
        seen.append(value)
        return real(value, *args, **kwargs)

    monkeypatch.setattr(qr, "QrCodeWidget", spy)
    convention_pdf.render_convention_pdf(convention(), "PREVIEW", APP)
    assert seen == []
    convention_pdf.render_convention_pdf(convention(), "FINAL", APP + "/")
    assert seen == [f"{APP}/verify/{CID}"]


# ----------------------------------------------------------------- long and odd input
def test_long_values_and_many_articles_make_several_pages():
    snap = snapshot()
    snap["sections"][0]["fields"][1]["value"] = "MOT" * 1700           # one 5000-character word
    snap["sections"][2]["fields"][9]["value"] = "ligne\n" * 300
    snap["articles"] = [{"id": f"a{n}", "title": f"Article {n}", "text": ("Clause. " * 900 + "\n\n") * 2}
                        for n in range(30)]
    conv = convention(values={"subject_objective": "Objectif " * 220}, snap=snap)
    data = convention_pdf.render_convention_pdf(conv, "FINAL", APP, compress=False)
    assert pages(data) >= 6
    text = pdf_text(data)
    assert "Article 29" in text and "Page 6 / " in text


def test_characters_outside_cp1252_do_not_crash_and_become_a_question_mark(capsys):
    conv = convention(values={"student_level": "Niveau ✓ 日本語 ‘ok’ œ"})
    text = text_of(conv, "FINAL")
    assert "Niveau ? ???" in text and "œ" in text
    warnings = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    assert any(w["message"] == "pdf_characters_replaced" and w["count"] >= 4 for w in warnings)
    assert "日本語" not in json.dumps(warnings, ensure_ascii=False)  # counts only, never values


def test_arabic_header_lines_are_skipped_with_a_warning(capsys):
    snap = snapshot()
    snap["header"]["lines"] = ["République Tunisienne", "الجمهورية التونسية", "Université"]
    text = text_of(convention(snap=snap), "FINAL")
    assert "République Tunisienne" in text and "Université" in text
    assert "?" not in text.split("Convention de stage")[0]       # nothing garbled in the header
    warnings = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    assert [w["count"] for w in warnings if w["message"] == "pdf_header_lines_skipped"] == [1]


def test_text_that_looks_like_markup_is_printed_as_text():
    conv = convention(values={"student_level": "<b>& </para> <br/>"})
    # reportlab shows a "<" or ">" as a string of its own: compare without the whitespace
    assert "<b>&</para><br/>" in "".join(text_of(conv, "FINAL").split())


def test_the_hash_printed_is_the_one_of_the_stored_document():
    conv = convention()
    other = convention(values={"student_level": "autre"})
    assert doc_hash(conv) in text_of(conv, "FINAL")
    assert doc_hash(conv) != doc_hash(other) and doc_hash(conv) not in text_of(other, "FINAL")
    assert hashlib.sha256(b"").hexdigest() not in text_of(conv, "FINAL")


# ------------------------------------------------------------------------- logo
def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def test_the_logo_is_read_from_s3_and_drawn(stack):
    stack["s3"].put_object(Bucket=stack["bucket"], Key="logos/etab1.png", Body=_png())
    snap = snapshot()
    snap["header"]["logoKey"] = "logos/etab1.png"
    with_logo = convention_pdf.render_convention_pdf(convention(snap=snap), "FINAL", APP,
                                                     compress=False)
    without = convention_pdf.render_convention_pdf(convention(), "FINAL", APP, compress=False)
    assert b"/Subtype /Image" in with_logo and b"/Subtype /Image" not in without


@pytest.mark.parametrize("key", ["cvs/stu-1/cv.pdf", "previews/x/y.pdf", "logos/missing.png",
                                 "../x.png"])
def test_a_forbidden_or_missing_logo_is_skipped_without_failing(stack, key):
    stack["s3"].put_object(Bucket=stack["bucket"], Key="cvs/stu-1/cv.pdf", Body=_png())
    snap = snapshot()
    snap["header"]["logoKey"] = key
    data = convention_pdf.render_convention_pdf(convention(snap=snap), "FINAL", APP, compress=False)
    assert data.startswith(b"%PDF") and b"/Subtype /Image" not in data


def test_a_logo_that_is_not_an_image_is_skipped(stack):
    stack["s3"].put_object(Bucket=stack["bucket"], Key="logos/bad.png", Body=b"not an image")
    snap = snapshot()
    snap["header"]["logoKey"] = "logos/bad.png"
    assert convention_pdf.render_convention_pdf(convention(snap=snap), "FINAL", APP).startswith(b"%PDF")


# --------------------------------------------------------------------------- keys
def test_keys_are_built_from_the_hash_prefix():
    h = "ab" * 32
    assert convention_pdf.final_key(CID, h) == f"conventions/{CID}/final-{'ab' * 8}.pdf"
    assert convention_pdf.preview_key(CID, h) == f"previews/{CID}/{'ab' * 8}.pdf"
    assert convention_pdf.file_name({"shortRef": "PFE-2026-0007"}) == "Convention-PFE-2026-0007.pdf"
    assert convention_pdf.file_name({"conventionId": CID}) == "Convention-11111111.pdf"

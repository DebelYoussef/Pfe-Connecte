"""Convention PDF (docs/openapi.yaml getConventionPdfUrl): A4, French, laid out like the paper original.

`render_convention_pdf(convention, kind, public_url, compress=True) -> bytes`

reportlab and Pillow are imported INSIDE the function: they live in the PDF layer, which only the
`conventions` Lambda has, and every other Lambda (and every cold start that never renders a PDF)
must stay light. Nothing at module level imports them.

The content is the document that is hashed (convention_doc.build_document) plus the `required`
flags of the snapshot, so the PDF shows exactly what documentHash covers. Sensitive values ARE
printed: the PDF is only reachable by the three signatories. Nothing is logged but counts.

Deterministic: reportlab invariant mode (fixed dates and document id), no clock, no random. The
same convention gives the same bytes.

Fonts: the Helvetica family (standard PDF fonts, WinAnsi). A character outside cp1252 is replaced by
"?" (one warning with the count). Arabic and other right-to-left text cannot be shaped by reportlab:
header lines that contain some are skipped with a warning (values and articles get the "?" rule).
"""
import io
import os
import re
from xml.sax.saxutils import escape

from . import convention_doc
from .log import get_logger

KINDS = ("FINAL", "PREVIEW")
WATERMARK = "DOCUMENT NON SIGNÉ"
VERIFY_LINE = "Vérifiez l'authenticité de ce document en scannant le code."
DOTS = "." * 60
CHUNK = 1200                      # a long value is split in rows of at most this many characters
LOGO_MAX_BYTES = 2 * 1024 * 1024
# Prefixes written by the application itself: never read as a logo.
LOGO_FORBIDDEN_PREFIXES = ("cvs/", "previews/", "conventions/", "final/")

# Typographic spaces and invisible marks that cp1252 lacks: mapped instead of printed as "?".
_MAP = {"\u202f": "\u00a0", "\u2009": " ", "\u200a": " ", "\u2007": "\u00a0", "\u2008": " ",
        "\u2002": " ", "\u2003": " ", "\u2004": " ", "\u2005": " ", "\u2006": " ",
        "\u200b": "", "\u200c": "", "\u200d": "", "\u200e": "", "\u2060": "", "\ufeff": "",
        "\u00ad": "", "\u2011": "-", "\u2212": "-"}
_CONTROL = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f]")
# Hebrew, Arabic, Syriac, Thaana, NKo... (0590-08FF) and the presentation forms.
_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")


# ------------------------------------------------------------------------------- keys
def final_key(convention_id, final_sha256):
    """Hash-based: a modified convention can never be served a stale file."""
    return f"conventions/{convention_id}/final-{final_sha256[:16]}.pdf"


def preview_key(convention_id, document_hash):
    return f"previews/{convention_id}/{document_hash[:16]}.pdf"


def file_name(convention):
    ref = re.sub(r"[^A-Za-z0-9._-]", "", str(convention.get("shortRef") or ""))
    return f"Convention-{ref or str(convention.get('conventionId', ''))[:8]}.pdf"


# --------------------------------------------------------------------------- text cleaning
class _Clean:
    """cp1252 filter that counts what it replaced (never what it saw)."""

    def __init__(self):
        self.replaced = 0

    def __call__(self, value):
        text = "" if value is None else str(value)
        out = []
        for ch in _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")):
            ch = _MAP.get(ch, ch)
            for c in ch:
                try:
                    c.encode("cp1252")
                    out.append(c)
                except UnicodeEncodeError:
                    out.append("?")
                    self.replaced += 1
        return "".join(out)


def _markup(text):
    return escape(text).replace("\n", "<br/>")


def _fr_date(value):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else (value or "")


def _chunks(text, size=CHUNK):
    """Cut a long text at a newline or a space so that no table row can exceed a page."""
    parts = []
    while len(text) > size:
        cut = max(text.rfind("\n", 0, size), text.rfind(" ", 0, size))
        cut = cut if cut > size // 2 else size
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n ")
    parts.append(text)
    return parts


# ----------------------------------------------------------------------------------- logo
def _load_logo(key, log):
    """Image bytes of the template logo, or None (best effort: a missing logo never blocks)."""
    if not key:
        return None
    if key.startswith(LOGO_FORBIDDEN_PREFIXES) or ".." in key:
        log.warn("pdf_logo_refused")
        return None
    bucket = os.environ.get("BUCKET_CONVENTIONS")
    if not bucket:
        log.warn("pdf_logo_skipped", reason="no bucket")
        return None
    try:
        import boto3
        res = boto3.client("s3").get_object(Bucket=bucket, Key=key)
        if res.get("ContentLength", 0) > LOGO_MAX_BYTES:
            log.warn("pdf_logo_skipped", reason="too large")
            return None
        return res["Body"].read(LOGO_MAX_BYTES + 1)[:LOGO_MAX_BYTES]
    except Exception as err:
        log.warn("pdf_logo_skipped", reason=type(err).__name__)
        return None


# -------------------------------------------------------------------------------- render
def render_convention_pdf(convention, kind, public_url, compress=True):
    """PDF bytes of a convention item (templateSnapshot, values, signatures, shortRef...).

    kind FINAL: no watermark, signatures, QR code `{public_url}/verify/{conventionId}` with the
    shortRef under it. kind PREVIEW: diagonal watermark on every page, no QR and no signature
    line (a preview is cached by documentHash, which does not change when someone signs).
    `public_url` is the base URL of the web app (PUBLIC_APP_URL).
    """
    if kind not in KINDS:
        raise ValueError(f"Unknown PDF kind: {kind}")
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (BaseDocTemplate, BalancedColumns, Frame, Image, KeepTogether,
                                    PageTemplate, Paragraph, Spacer, Table, TableStyle)
    from reportlab.lib.utils import ImageReader

    log = get_logger("pdf", component="convention_pdf")
    clean = _Clean()
    snapshot = convention.get("templateSnapshot") or {}
    snapshot = convention_doc._plain(snapshot)
    values = convention_doc._plain(convention.get("values") or {})
    doc = convention_doc.build_document(snapshot, values)
    doc_hash = convention_doc.document_hash(doc)
    convention_id = convention.get("conventionId", "")
    short_ref = clean(convention.get("shortRef") or "")
    final = kind == "FINAL"
    signatures = {s.get("role"): s for s in convention_doc._plain(convention.get("signatures") or [])}
    footer = doc["footer"]

    # ---- styles
    base = dict(fontName="Helvetica", fontSize=9, leading=11.5)
    s_head = ParagraphStyle("head", alignment=TA_CENTER, **base)
    s_head_b = ParagraphStyle("headb", parent=s_head, fontName="Helvetica-Bold")
    s_title = ParagraphStyle("title", alignment=TA_CENTER, fontName="Helvetica-Bold", fontSize=16,
                             leading=20)
    s_sec = ParagraphStyle("sec", fontName="Helvetica-Bold", fontSize=10, leading=13)
    s_label = ParagraphStyle("label", fontName="Helvetica-Bold", fontSize=8.5, leading=11)
    s_value = ParagraphStyle("value", **{**base, "fontSize": 8.5, "leading": 11})
    s_art_t = ParagraphStyle("art_t", fontName="Helvetica-Bold", fontSize=8.5, leading=10.5,
                             spaceBefore=5, keepWithNext=1)
    s_art = ParagraphStyle("art", alignment=TA_JUSTIFY, fontName="Helvetica", fontSize=8,
                           leading=10)
    s_sig_l = ParagraphStyle("sigl", alignment=TA_CENTER, fontName="Helvetica-Bold", fontSize=9,
                             leading=11)
    s_sig_h = ParagraphStyle("sigh", alignment=TA_CENTER, fontName="Helvetica-Oblique",
                             fontSize=7.5, leading=9, textColor=colors.HexColor("#555555"))
    s_sig_s = ParagraphStyle("sigs", alignment=TA_CENTER, fontName="Helvetica", fontSize=7.5,
                             leading=9)
    s_qr = ParagraphStyle("qr", alignment=TA_CENTER, fontName="Helvetica", fontSize=8, leading=10)
    s_qr_b = ParagraphStyle("qrb", parent=s_qr, fontName="Helvetica-Bold", fontSize=10, leading=12)

    page_w, page_h = A4
    margin = 15 * mm
    width = page_w - 2 * margin
    grey = colors.HexColor("#EDEDED")
    line = colors.HexColor("#999999")

    def para(text, style):
        return Paragraph(_markup(clean(text)), style)

    story = []

    # ---- header block: centered lines, logo on the left when there is one
    lines, skipped = [], 0
    for text in doc["header"]["lines"]:
        if _RTL.search(text):
            skipped += 1
            continue
        if convention_doc.norm(text):
            lines.append(para(text, s_head_b if not lines else s_head))
    if skipped:
        log.warn("pdf_header_lines_skipped", count=skipped, reason="right-to-left text")
    logo = None
    data = _load_logo(doc["header"]["logoKey"], log)
    if data:
        try:
            iw, ih = ImageReader(io.BytesIO(data)).getSize()
            scale = min(28 * mm / iw, 22 * mm / ih)
            logo = Image(io.BytesIO(data), width=iw * scale, height=ih * scale)
        except Exception as err:
            log.warn("pdf_logo_skipped", reason=type(err).__name__)
    if logo is not None:
        head = Table([[logo, lines, ""]], colWidths=[32 * mm, width - 64 * mm, 32 * mm])
        head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                  ("ALIGN", (0, 0), (0, 0), "LEFT")]))
        story.append(head)
    else:
        story.extend(lines)
    story.append(Spacer(1, 5 * mm))

    # ---- title box
    title = Table([[para(doc["title"], s_title)]], colWidths=[width])
    title.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.2, colors.black),
                               ("TOPPADDING", (0, 0), (-1, -1), 7),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story += [title, Spacer(1, 4 * mm)]

    # ---- sections: a bordered box, bold labels, two-column grid
    for section, source in zip(doc["sections"], snapshot.get("sections") or []):
        rows = [[para(section["title"], s_sec), ""]]
        for field, definition in zip(section["fields"], source.get("fields") or []):
            value = convention_doc.norm(field["value"])
            if field["type"] == "date":
                value = _fr_date(value)
            if not value:
                value = DOTS if definition.get("required") else ""
            for i, part in enumerate(_chunks(value)):
                rows.append([para(field["label"], s_label) if i == 0 else "",
                             para(part, s_value)])
        table = Table(rows, colWidths=[width * 0.36, width * 0.64], repeatRows=1)
        table.setStyle(TableStyle([
            ("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), grey),
            ("BOX", (0, 0), (-1, -1), 1, colors.black),
            ("LINEBELOW", (0, 1), (-1, -2), 0.25, line),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        # Kept in one piece when it fits on a page; a taller section starts where it is and splits.
        _, height = table.wrap(width, page_h)
        story += [KeepTogether([table]) if height < page_h - 2 * margin - 22 * mm else table,
                  Spacer(1, 4 * mm)]

    # ---- articles in two columns
    articles = []
    for article in doc["articles"]:
        articles.append(para(article["title"], s_art_t))
        for block in convention_doc.norm(article["text"]).split("\n\n"):
            if block.strip():
                articles.append(para(block, s_art))
    if articles:
        story.append(BalancedColumns(articles, nCols=2, needed=60, innerPadding=6 * mm,
                                     spaceAfter=4 * mm))

    # ---- signature table
    sig_head, sig_hint, sig_body = [], [], []
    for signatory in doc["signatories"]:
        sig_head.append(para(signatory["label"], s_sig_l))
        sig_hint.append(para(signatory["hint"], s_sig_h))
        mark = signatures.get(signatory["role"]) if final else None
        sig_body.append(para(
            f"Signé électroniquement le {_fr_date(mark.get('signedAt'))} · "
            f"{str(mark.get('hash', ''))[:12]}", s_sig_s) if mark else "")
    block = []
    if sig_head:
        sigs = Table([sig_head, sig_hint, sig_body], colWidths=[width / len(sig_head)] * len(sig_head),
                     rowHeights=[None, None, 24 * mm])
        sigs.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, colors.black),
                                  ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.black),
                                  ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                  ("VALIGN", (0, 2), (-1, 2), "MIDDLE")]))
        block.append(sigs)
    if final:
        url = f"{public_url.rstrip('/')}/verify/{convention_id}"
        widget = QrCodeWidget(url)
        x0, y0, x1, y1 = widget.getBounds()
        size = 32 * mm
        qr = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
        qr.add(widget)
        cells = [[qr]]
        if short_ref:
            cells.append([para(short_ref, s_qr_b)])
        cells.append([para(VERIFY_LINE, s_qr)])
        qr_table = Table(cells, colWidths=[width], hAlign="CENTER")
        qr_table.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                      ("TOPPADDING", (0, 0), (-1, -1), 1),
                                      ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        block += [Spacer(1, 5 * mm), qr_table]
    if block:
        story.append(KeepTogether(block))

    # ---- page decorations: watermark under the content, footer with "Page n / N"
    def on_page(canvas, _doc):
        if final:
            return
        canvas.saveState()
        canvas.setFillColor(colors.Color(0.88, 0.88, 0.88))
        canvas.translate(page_w / 2, page_h / 2)
        canvas.rotate(55)
        size = 64
        size = size * 640 / max(stringWidth(WATERMARK, "Helvetica-Bold", size), 1)
        canvas.setFont("Helvetica-Bold", size)
        canvas.drawCentredString(0, -size / 3, WATERMARK)
        canvas.restoreState()

    meta = clean(f"{footer['code']} · Rév. {footer['revision']} · Édition {footer['edition']}")

    def draw_footer(canvas, number, total):
        canvas.saveState()
        canvas.setStrokeColor(line)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 17 * mm, page_w - margin, 17 * mm)
        canvas.setFont("Helvetica", 7.5)
        canvas.drawString(margin, 13 * mm, meta)
        canvas.drawCentredString(page_w / 2, 13 * mm, short_ref)
        canvas.drawRightString(page_w - margin, 13 * mm, f"Page {number} / {total}")
        canvas.setFont("Helvetica", 6)
        label = "Empreinte SHA-256 : "
        canvas.drawString(margin, 9 * mm, label)
        canvas.setFont("Courier", 6.2)
        canvas.drawString(margin + stringWidth(label, "Helvetica", 6), 9 * mm, doc_hash)
        canvas.restoreState()

    class NumberedCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                draw_footer(self, self._pageNumber, total)
                super().showPage()
            super().save()

    buf = io.BytesIO()
    document = BaseDocTemplate(
        buf, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin,
        bottomMargin=22 * mm, invariant=1, pageCompression=1 if compress else 0,
        title=clean(f"{doc['title']} {short_ref}".strip()), author="PFE Connect",
        creator="PFE Connect", subject="Convention de stage")
    document.addPageTemplates([PageTemplate(
        id="main", onPage=on_page,
        frames=[Frame(margin, 22 * mm, width, page_h - margin - 22 * mm, id="body",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)])])
    document.build(story, canvasmaker=NumberedCanvas)
    if clean.replaced:
        log.warn("pdf_characters_replaced", count=clean.replaced, encoding="cp1252")
    return buf.getvalue()

from __future__ import annotations

import logging
import os
from io import BytesIO
from typing import Optional

from django.http import HttpResponse
from django.utils.translation import gettext as _
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm, cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

logger = logging.getLogger(__name__)


def _register_arabic_font() -> bool:
    """Register an Arabic-capable TTF with ReportLab under two names.

    Idempotent: the second and subsequent calls return the cached result
    without re-scanning the filesystem. Returns True if a font was found
    and registered, False otherwise.
    """
    if hasattr(_register_arabic_font, "_registered"):
        return _register_arabic_font._registered

    candidates = [
        "/System/Library/Fonts/SFArabic.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
        "/Library/Fonts/NotoSansArabic-Regular.ttf",
    ]
    try:
        from django.conf import settings
        static_root = str(settings.STATIC_ROOT) if settings.STATIC_ROOT else ""
        if static_root:
            candidates.append(os.path.join(static_root, "fonts", "arabic", "NotoSansArabic-Regular.ttf"))
        # The source tree as well: STATIC_ROOT only exists after a
        # collectstatic, so on a development machine the Arabic text
        # came out as boxes.
        base_dir = str(getattr(settings, "BASE_DIR", "") or "")
        if base_dir:
            candidates.append(os.path.join(base_dir, "static", "fonts", "arabic", "NotoSansArabic-Regular.ttf"))
    except Exception:
        pass

    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            pdfmetrics.registerFont(TTFont("Arabic", path))
            pdfmetrics.registerFont(TTFont("Arabic-Bold", path))
            _register_arabic_font._registered = True
            return True
        except Exception as e:
            logger.warning(f"Failed to register Arabic font {path}: {e}")
            continue

    _register_arabic_font._registered = False
    logger.warning(
        "No Arabic font found. Install fonts-noto (Linux) or drop a TTF in static/fonts/arabic/. "
        "Arabic text in PDFs will show as boxes until then."
    )
    return False


def _shape_text(text: str) -> str:
    """Reshape + reorder Arabic text for ReportLab rendering.

    Latin-only text is passed through unchanged. Mixed text is reshaped
    (Arabic letters get contextual forms) and reordered via the Unicode
    Bidirectional Algorithm so ReportLab can render it correctly in a
    left-to-right paragraph.
    """
    if not text:
        return text
    has_arabic = any("\u0600" <= c <= "\u06FF" for c in text)
    if not has_arabic:
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        try:
            reshaper = arabic_reshaper.ArabicReshaper()
        except TypeError:
            # Older API took a config arg; keep as fallback.
            reshaper = arabic_reshaper.ArabicReshaper(
                arabic_reshaper.config_for_default_arabic_languages()
            )
        reshaped = reshaper.reshape(text)
        return get_display(reshaped)
    except Exception as e:
        logger.warning(f"Arabic shaping failed for {text!r}: {e}")
        return text


def _safe_paragraph(text: str, style):
    """Render a Paragraph with Arabic font auto-detection.

    Latin text: standard Paragraph. Arabic text: reshape + bidi + <font>
    tag pointing at the registered Arabic font. If no Arabic font has
    been registered, the <font> tag references a missing font and
    ReportLab falls back to Helvetica (which renders Arabic as boxes,
    but does not crash).
    """
    if text is None:
        return Paragraph("", style)
    text_str = str(text)
    if not text_str:
        return Paragraph("", style)
    has_arabic = any("\u0600" <= c <= "\u06FF" for c in text_str)
    if has_arabic:
        _register_arabic_font()
        shaped = _shape_text(text_str)
        shaped_xml = (shaped.replace("&", "&amp;")
                          .replace("<", "&lt;")
                          .replace(">", "&gt;"))
        return Paragraph(f'<font name="Arabic">{shaped_xml}</font>', style)
    safe = (text_str.replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;"))
    return Paragraph(safe, style)


def build_pdf_response(filename: str) -> BytesIO:
    buf = BytesIO()
    doc = BaseDocTemplate(
        buf,
        pagesize=A4,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        title=filename,
    )
    frame = Frame(
        doc.leftMargin,
        doc.bottomMargin,
        doc.width,
        doc.height,
        id="main",
    )
    doc.addPageTemplates([PageTemplate(id="main", frames=[frame])])
    return buf, doc


def _header_table(brand: str = _("Bawazir Maintenance")) -> Table:
    return Table(
        [[brand, _("Maintenance & Spare Parts Management")]],
        colWidths=[80 * mm, 90 * mm],
        style=TableStyle([
            ("FONTNAME", (0, 0), (0, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (0, 0), 14),
            ("FONTNAME", (1, 0), (1, 0), "Helvetica"),
            ("FONTSIZE", (1, 0), (1, 0), 8),
            ("TEXTCOLOR", (1, 0), (1, 0), colors.gray),
            ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]),
    )


def _section(title: str) -> list:
    """A titled band.

    The title used to be black on the navy bar: a Paragraph carries its
    own colour, so the table style could not make it white. The style
    below does.
    """
    styles = getSampleStyleSheet()
    section_style = ParagraphStyle(
        "MmsSection", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=9.5,
        textColor=colors.white, leading=12,
    )
    return [
        Spacer(1, 4 * mm),
        Table(
            [[Paragraph(str(title), section_style)]],
            colWidths=[170 * mm],
            style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#2a3f83")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]),
        ),
        Spacer(1, 2.5 * mm),
    ]


def _field_table(rows: list[tuple[str, str]]) -> Table:
    """Render a key-value pair table for document fields."""
    normal_style = getSampleStyleSheet()["Normal"]
    processed = []
    for k, v in rows:
        if v is None or v == "":
            v = "—"
        processed.append([
            Paragraph(f"<b>{k}</b>", normal_style),
            _safe_paragraph(v, normal_style),
        ])
    t = Table(
        processed,
        colWidths=[52 * mm, 118 * mm],
        style=TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            # The text used to sit on the grid lines.
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5dce2")),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f7f9fb")),
        ]),
    )
    return t


def signature_block(labels: Optional[list] = None) -> Table:
    """Two signature lines, each with a name under it."""
    labels = labels or [_("Signature"), _("Date")]
    styles = getSampleStyleSheet()
    small = ParagraphStyle("MmsSigLabel", parent=styles["Normal"], fontSize=8,
                            textColor=colors.HexColor("#5b6873"))
    cells = []
    for _ in range(2):
        cells.append([Paragraph("", styles["Normal"]),
                      Paragraph("", styles["Normal"])])
    row_labels = []
    for label in labels[:2]:
        row_labels.append(Paragraph(str(label), small))
    while len(row_labels) < 2:
        row_labels.append(Paragraph("", small))
    return Table(
        [cells[0], row_labels],
        colWidths=[85 * mm, 85 * mm],
        style=TableStyle([
            ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.HexColor("#12181c")),
            ("TOPPADDING", (0, 0), (-1, 0), 22),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
            ("TOPPADDING", (0, 1), (-1, 1), 1),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
        ]),
    )


# ---------------------------------------------------------------------------
# The document frame: a header with the company mark, a footer with the
# page numbers, and the type of document on every page.
#
# The mark is drawn as vectors rather than as a picture: a drawing stays
# sharp at any zoom and prints cleanly, and the company's own file can
# be put in later through MMS_PDF_LOGO without touching the code.
# ---------------------------------------------------------------------------

BRAND_TEAL = "#57b8d4"   # the cyan of the company's mark
BRAND_INK = "#2a3f83"   # the navy of the company's mark
BRAND_MUTED = "#5b6873"
BRAND_RULE = "#d5dce2"
BRAND_PAPER = "#ffffff"


def company_name() -> str:
    from django.conf import settings
    return getattr(settings, "MMS_COMPANY_NAME", "Bawazir Maintenance")


def company_tagline() -> str:
    from django.conf import settings
    return getattr(settings, "MMS_COMPANY_TAGLINE", "Maintenance & Spare Parts Management")


def site_currency() -> str:
    """The currency of the plant. A document prints its own."""
    from django.conf import settings
    return getattr(settings, "MMS_SITE_CURRENCY", "SAR")


def money(value, currency: Optional[str] = None) -> str:
    """Format an amount: two decimals, more only when the price has more.

    A purchase order used to print "140.0000"; "140.00" is what a
    reader expects, and a negotiated price with four decimals keeps
    them.
    """
    from decimal import Decimal, InvalidOperation

    if value is None:
        value = Decimal("0")
    if isinstance(value, str):
        try:
            value = Decimal(value)
        except (InvalidOperation, ValueError):
            value = Decimal("0")
    value = Decimal(value)
    quantized = value.quantize(Decimal("0.01"))
    if quantized == value:
        text = f"{quantized:,.2f}"
    else:
        text = f"{value:,.4f}".rstrip("0")
        if text.endswith("."):
            text += "00"
    if currency:
        text = f"{text} {currency}"
    return text


def logo_drawing(size: float = 46, gear_color: str = BRAND_TEAL,
                 bolt_color: str = "#ffffff"):
    """The company mark: a gear with a bolt, drawn as vectors.

    On the teal plate of the header the gear is white and the bolt
    teal; on white paper it is the other way round.
    """
    import math

    from reportlab.graphics.shapes import Circle, Drawing, Polygon

    d = Drawing(size, size)
    cx = cy = size / 2.0
    body_r = size * 0.29
    tooth_r = size * 0.082

    d.add(Circle(cx, cy, body_r, fillColor=colors.HexColor(gear_color), strokeColor=None))
    for i in range(8):
        angle = math.radians(i * 45)
        d.add(Circle(
            cx + math.cos(angle) * body_r * 0.94,
            cy + math.sin(angle) * body_r * 0.94,
            tooth_r,
            fillColor=colors.HexColor(gear_color),
            strokeColor=None,
        ))

    # The bolt in the middle.
    w = size * 0.30
    h = size * 0.48
    x0 = cx - w / 2.0
    y0 = cy - h / 2.0
    d.add(Polygon(
        [
            x0 + w * 0.58, y0 + h,
            x0 + w * 0.08, y0 + h * 0.52,
            x0 + w * 0.42, y0 + h * 0.52,
            x0 + w * 0.30, y0,
            x0 + w * 0.96, y0 + h * 0.56,
            x0 + w * 0.54, y0 + h * 0.56,
        ],
        fillColor=colors.HexColor(bolt_color),
        strokeColor=None,
    ))
    return d


def _logo_flowable(size: float = 46):
    """The mark, or the company's own file when one is configured."""
    from django.conf import settings
    path = (getattr(settings, "MMS_PDF_LOGO", "") or "").strip()
    if path:
        try:
            from reportlab.platypus import Image
            img = Image(path)
            ratio = size / max(img.imageWidth, 1)
            img.drawWidth = img.imageWidth * ratio
            img.drawHeight = img.imageHeight * ratio
            img.hAlign = "LEFT"
            return img
        except Exception as exc:
            logger.warning("The configured logo %s could not be used: %s", path, exc)
    return logo_drawing(size)


def _company_logo():
    """The company's mark, ready for the page.

    The small print variant when the mark comes with the project (the
    PDF embeds the bitmap as it is, so a big file makes a big
    document); the uploaded one whatever its size.
    """
    from mms.company import print_logo

    try:
        mark = print_logo()
        if mark.is_empty:
            return None
        return mark
    except Exception as exc:  # a missing logo must not break a document
        logger.warning("The company logo could not be used: %s", exc)
        return None


def _make_canvas_class():
    """A canvas that knows how many pages the document has.

    The footer carries "page 2 of 5", and the total is only known once
    the document is finished — so the pages are kept and the footer is
    drawn at the end.
    """
    from reportlab.pdfgen import canvas as _canvas

    class NumberedCanvas(_canvas.Canvas):
        def __init__(self, *args, **kwargs):
            self._footer = kwargs.pop("footer", None)
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                if self._footer:
                    self._footer(self, total)
                super().showPage()
            super().save()

    return NumberedCanvas


def _paint_page_start(canvas, doc, *, doc_type, doc_number, site_name):
    """The white paper and the header band, drawn when the page starts.

    The paper has to be painted first: a PDF without a background is
    transparent, and some viewers print it grey. The header goes on the
    page before the content, not after it — a footer painted at the end
    would cover the content instead.
    """
    width, height = doc.pagesize
    canvas.saveState()

    canvas.setFillColor(colors.HexColor(BRAND_PAPER))
    canvas.rect(0, 0, width, height, stroke=0, fill=1)

    left = doc.leftMargin
    right = width - doc.rightMargin
    band_top = height - 11 * mm

    # --- the mark ----------------------------------------------------------
    mark_height = 12.5 * mm
    mark_width = mark_height
    mark_bottom = band_top - mark_height

    logo = _company_logo()
    if logo is not None:
        # The company's own mark, drawn from the file.
        from reportlab.lib.utils import ImageReader

        reader = ImageReader(BytesIO(logo.data))
        image_width, image_height = reader.getSize()
        if image_height:
            mark_width = mark_height * image_width / image_height
        canvas.drawImage(
            reader, left, mark_bottom, width=mark_width, height=mark_height,
            preserveAspectRatio=True, anchor="sw", mask="auto",
        )
    else:
        # No mark on file: the drawn one, on a plate of the brand teal.
        plate = 12.5 * mm
        mark_width = plate
        canvas.setFillColor(colors.HexColor(BRAND_TEAL))
        canvas.roundRect(left, band_top - plate, plate, plate, 2.5 * mm, stroke=0, fill=1)
        mark = logo_drawing(plate * 0.80, gear_color="#ffffff", bolt_color=BRAND_TEAL)
        # The transform is (scale, skew, scale, translate x, translate y).
        mark.transform = (
            0.80, 0, 0, 0.80,
            left + plate * 0.10, band_top - plate + plate * 0.10,
        )
        mark.drawOn(canvas, 0, 0)

    # --- the company -------------------------------------------------------
    text_x = left + mark_width + 4 * mm
    canvas.setFillColor(colors.HexColor(BRAND_INK))
    canvas.setFont("Helvetica-Bold", 13)
    canvas.drawString(text_x, band_top - 5.0 * mm, company_name())
    canvas.setFillColor(colors.HexColor(BRAND_MUTED))
    canvas.setFont("Helvetica", 7.6)
    canvas.drawString(text_x, band_top - 9.0 * mm, company_tagline())

    # --- the document ------------------------------------------------------
    canvas.setFillColor(colors.HexColor(BRAND_INK))
    canvas.setFont("Helvetica-Bold", 12.5)
    canvas.drawRightString(right, band_top - 5.0 * mm, doc_type)
    canvas.setFillColor(colors.HexColor(BRAND_MUTED))
    canvas.setFont("Helvetica", 8.4)
    canvas.drawRightString(right, band_top - 9.0 * mm, doc_number)
    if site_name:
        canvas.setFont("Helvetica", 8.4)
        canvas.drawRightString(right, band_top - 12.8 * mm, site_name)

    # The rule under the band.
    canvas.setStrokeColor(colors.HexColor(BRAND_RULE))
    canvas.setLineWidth(0.9)
    canvas.line(left, band_top - 16.0 * mm, right, band_top - 16.0 * mm)
    canvas.restoreState()


def _draw_page_footer(canvas, doc, total, *, reference, doc_number,
                       site_name, currency_note):
    """The footer, drawn when the page is finished."""
    width = doc.pagesize[0]
    canvas.saveState()
    left = doc.leftMargin
    right = width - doc.rightMargin
    foot = doc.bottomMargin - 6 * mm
    canvas.setStrokeColor(colors.HexColor(BRAND_RULE))
    canvas.setLineWidth(0.6)
    canvas.line(left, foot + 4.2 * mm, right, foot + 4.2 * mm)

    canvas.setFillColor(colors.HexColor(BRAND_MUTED))
    canvas.setFont("Helvetica", 7.2)
    left_text = reference or doc_number
    if site_name:
        left_text = f"{left_text} · {site_name}"
    canvas.drawString(left, foot, left_text)
    if currency_note:
        canvas.drawCentredString(width / 2.0, foot, currency_note)
    canvas.drawRightString(right, foot, f"Page {canvas.getPageNumber()} of {total}")
    canvas.restoreState()


def build_document(*, filename, doc_type, doc_number, elements,
                   reference="", site_name="", currency_note="", title=None):
    """Build a document and return it as an HTTP response.

    The same header, footer, mark and rules for every document, so the
    purchase order and the purchase request read as two pages of the
    same book.
    """
    from django.http import HttpResponse

    # The document is built here rather than through build_pdf_response,
    # because the page template carries the header: a second template
    # would be ignored (the first one wins) and the header with it.
    buf = BytesIO()
    doc = BaseDocTemplate(
        buf,
        pagesize=A4,
        # The header band takes the top of the page; the content starts
        # below it.
        topMargin=32 * mm,
        bottomMargin=18 * mm,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        title=filename,
    )
    frame = Frame(
        doc.leftMargin,
        doc.bottomMargin,
        doc.width,
        doc.height,
        id="main",
    )

    def page_start(canvas, doc):
        _paint_page_start(
            canvas, doc,
            doc_type=doc_type, doc_number=doc_number, site_name=site_name,
        )

    doc.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=page_start)])

    if title:
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "MmsDocTitle", parent=styles["Normal"],
            fontName="Helvetica-Bold", fontSize=14,
            textColor=colors.HexColor(BRAND_INK),
            spaceAfter=1.5 * mm, leading=17,
        )
        elements = [Paragraph(title, title_style), Spacer(1, 2.5 * mm)] + list(elements)

    def footer(canvas, total):
        _draw_page_footer(
            canvas, doc, total,
            reference=reference, doc_number=doc_number,
            site_name=site_name, currency_note=currency_note,
        )

    canvas_class = _make_canvas_class()
    doc.build(
        list(elements),
        canvasmaker=lambda *a, **kw: canvas_class(*a, footer=footer, **kw),
    )

    response = HttpResponse(buf.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response

"""The PDF report of a batch (specification 9.10, FR-DA-6), built from ``ExportContent`` alone."""

import io
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Direction, ExceptionStatus, ReconciliationStatus
from app.services.export_content import ExportContent, money

_MARGIN = 15 * mm
_WIDTH = A4[0] - 2 * _MARGIN
# Column widths in points, with 12 points of padding: "2026-01-05", "Currency",
# "-123,456,789.00", "Not matched" in 8-point DejaVu Sans.
_DATE = 60
_CURRENCY = 54
_AMOUNT = 78
_STATUS = 66
# A cell taller than a page cannot be laid out; nobody reads that much in a table cell anyway.
_MAX_CELL_TEXT = 1000

# DejaVu Sans (free licence, in the folder) covers Latin, Greek and Cyrillic; the standard PDF
# fonts cover only Latin-1. Characters it has no glyph for are shown as _MISSING (see _Text).
_FONT_DIR = Path(__file__).resolve().parents[1] / "static" / "fonts"
_FONT = "DejaVuSans"
_BOLD = "DejaVuSans-Bold"
_MISSING = "\u25a1"  # □
MISSING_NOTE = "Some characters cannot be shown in this PDF; the Excel export has the full text."

_STYLES = getSampleStyleSheet()
_BODY = ParagraphStyle("body", parent=_STYLES["BodyText"], fontName=_FONT)
_TITLE = ParagraphStyle("title", parent=_STYLES["Title"], fontName=_BOLD)
# A heading and its counts stay on the page of their table.
_HEADING = ParagraphStyle("heading", parent=_STYLES["Heading2"], fontName=_BOLD, keepWithNext=1)
_LEAD = ParagraphStyle("lead", parent=_BODY, keepWithNext=1, spaceAfter=6)
_CELL = ParagraphStyle("cell", parent=_BODY, fontSize=8, leading=10)
_HEAD = ParagraphStyle("head", parent=_CELL, fontName=_BOLD)
_NUMBER = ParagraphStyle("number", parent=_CELL, alignment=TA_RIGHT)
_TILE_LABEL = ParagraphStyle("tile-label", parent=_CELL, textColor=colors.HexColor("#4b5563"))
_TILE_VALUE = ParagraphStyle("tile-value", parent=_CELL, fontSize=14, leading=18)
_NOTICE = ParagraphStyle("notice", parent=_BODY, textColor=colors.HexColor("#9a3412"))
_GRID = TableStyle(
    [
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9ca3af")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
)


# Words instead of the stored values, as the application shows them.
_INVOICE_STATUS = {
    ReconciliationStatus.UNMATCHED: "Unmatched",
    ReconciliationStatus.SUGGESTED: "Suggested",
    ReconciliationStatus.PARTIALLY_MATCHED: "Partly paid",
    ReconciliationStatus.RECONCILED: "Reconciled",
    ReconciliationStatus.EXCLUDED: "Not matched",
}
_LINE_STATUS = _INVOICE_STATUS | {ReconciliationStatus.PARTIALLY_MATCHED: "Partly used"}
_DIRECTION = {Direction.DEBIT: "Debit", Direction.CREDIT: "Credit"}
_EXCEPTION_STATUS = {
    ExceptionStatus.OPEN: "Open",
    ExceptionStatus.APPROVED: "Approved",
    ExceptionStatus.REJECTED: "Rejected",
    ExceptionStatus.RESOLVED: "Resolved",
}
_EXCEPTION_TYPE = {
    "DUPLICATE_INVOICE": "Possible duplicate invoice",
    "DUPLICATE_PAYMENT": "Possible double payment",
    "AMOUNT_MISMATCH": "Amounts do not agree",
    "ARITHMETIC_MISMATCH": "Sums do not add up",
    "MISSING_PAYMENT": "Invoice without payment",
    "MISSING_INVOICE": "Payment without invoice",
    "MISSING_RECEIPT": "Payment without receipt",
    "SUSPICIOUS_TRANSACTION": "Unusual payment",
    "LOW_CONFIDENCE_EXTRACTION": "Uncertain reading",
    "EXTRACTION_FAILED": "Document could not be read",
    "DATE_ANOMALY": "Unusual date",
    "CURRENCY_MISMATCH": "Other currency",
}


def _words(value: str) -> str:
    """``READY_FOR_REVIEW`` as ``Ready for review``, for values without a label."""
    return value.replace("_", " ").capitalize()


@cache
def _register_fonts() -> None:
    pdfmetrics.registerFont(TTFont(_FONT, _FONT_DIR / "DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont(_BOLD, _FONT_DIR / "DejaVuSans-Bold.ttf"))
    pdfmetrics.registerFontFamily(_FONT, normal=_FONT, bold=_BOLD, italic=_FONT, boldItalic=_BOLD)


@cache
def _glyphs() -> frozenset[int]:
    """The characters both fonts can draw."""
    _register_fonts()
    regular, bold = (pdfmetrics.getFont(name) for name in (_FONT, _BOLD))
    return frozenset(regular.face.charToGlyph) & frozenset(bold.face.charToGlyph)


class _Text:
    """Text for the PDF. A character the font cannot draw would come out as an empty box or
    vanish; it is replaced with a visible placeholder, and the report says so once.
    """

    def __init__(self) -> None:
        self.replaced = False
        self._glyphs = _glyphs()

    def plain(self, value: Any) -> str:
        text = "" if value is None else str(value)
        if len(text) > _MAX_CELL_TEXT:
            text = text[:_MAX_CELL_TEXT] + "…"
        shown = "".join(
            char if char.isspace() or ord(char) in self._glyphs else _MISSING for char in text
        )
        if shown != text:
            self.replaced = True
        return shown

    def __call__(self, value: Any) -> str:
        """For a ``Paragraph``, which reads markup."""
        return escape(self.plain(value))


def _amount(minor: int | None) -> str:
    return "" if minor is None else f"{money(minor):,.2f}"


def _readable_time(timestamp: str | None) -> str:
    """``2026-01-15T08:30:00.000Z`` as ``2026-01-15 08:30 UTC``."""
    if not timestamp:
        return ""
    return f"{timestamp[:10]} {timestamp[11:16]} UTC"


def _table(
    text: _Text,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    widths: Sequence[float | None],
    numeric: set[int],
) -> Table:
    """``widths`` are in points, wide enough that dates, amounts and words of a status never
    break; the one column given as None (free text) takes the rest of the page.
    ``numeric`` columns are right-aligned.
    """
    body = [[Paragraph(text(header), _HEAD) for header in headers]]
    body += [
        [
            Paragraph(text(value), _NUMBER if index in numeric else _CELL)
            for index, value in enumerate(row)
        ]
        for row in rows
    ]
    # The header row is repeated on every page the table continues on.
    rest = _WIDTH - sum(width or 0 for width in widths)
    table = Table(body, colWidths=[width or rest for width in widths], repeatRows=1)
    table.setStyle(_GRID)
    return table


def _tiles(text: _Text, content: ExportContent) -> Table:
    """The open counts are those of the dashboard: unmatched or partly paid, without the
    suggested ones, which wait for approval.
    """
    figures = content.summary
    currency = content.batch.currency
    invoices, lines = figures.invoices, figures.transactions
    tiles = [
        ("Invoices", str(invoices.total)),
        ("Reconciled invoices", str(invoices.reconciled)),
        ("Invoices unmatched or partly paid", str(invoices.unmatched + invoices.partially_matched)),
        ("Open exceptions", str(figures.exceptions.open)),
        (f"Invoiced ({currency})", _amount(invoices.total_minor)),
        (f"Reconciled ({currency})", _amount(invoices.reconciled_minor)),
        (
            "Payments unmatched or partly used",
            str(lines.unmatched_debits + lines.partially_matched),
        ),
        ("Documents needing review", str(figures.documents.needs_review)),
    ]
    cells = [
        [Paragraph(text(label), _TILE_LABEL), Paragraph(text(value), _TILE_VALUE)]
        for label, value in tiles
    ]
    rows = [cells[:4], cells[4:]]
    table = Table(rows, colWidths=[_WIDTH / 4] * 4)
    table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#9ca3af")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9ca3af")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return table


def _section(text: _Text, title: str, table: Table | None, counts: str = "") -> list[Any]:
    """``counts`` breaks the number in the title down, in the words of the tiles."""
    found: list[Any] = [Paragraph(text(title), _HEADING)]
    if counts and table is not None:
        found.append(Paragraph(text(counts), _LEAD))
    found.append(table if table is not None else Paragraph("None.", _CELL))
    return found


def _counts(parts: Sequence[tuple[int, str]]) -> str:
    shown = [f"{count} {words}" for count, words in parts if count]
    return (", ".join(shown) + ".") if shown else ""


def build_pdf(content: ExportContent) -> bytes:
    _register_fonts()
    text = _Text()
    batch = content.batch
    footer = text.plain(
        f"Generated by DocuMatch AI on {_readable_time(content.generated_at)} "
        f"by {content.generated_by}"
    )

    def decorate(canvas: Canvas, document: SimpleDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont(_FONT, 8)
        canvas.drawString(_MARGIN, 8 * mm, footer)
        canvas.drawRightString(A4[0] - _MARGIN, 8 * mm, f"Page {document.page}")
        canvas.restoreState()

    period = (
        f"{batch.period_start or 'open'} to {batch.period_end or 'open'}"
        if batch.period_start or batch.period_end
        else "not set"
    )
    story: list[Any] = [
        Paragraph(text(f"Reconciliation report: {batch.name}"), _TITLE),
        Paragraph(
            text(f"Currency {batch.currency} · Period {period} · Status {_words(batch.status)}"),
            _BODY,
        ),
    ]
    if batch.closed_at and content.open_exceptions:
        story.append(
            Paragraph(
                text(f"This batch was closed with {content.open_exceptions} open exceptions."),
                _NOTICE,
            )
        )
    story += [Spacer(1, 4 * mm), _tiles(text, content)]

    invoices = content.unmatched_invoices
    invoice_status = [row.reconciliation_status for row in invoices]
    story += _section(
        text,
        f"Invoices not reconciled ({len(invoices)})",
        _table(
            text,
            ["Invoice number", "Supplier", "Date", "Currency", "Total", "Outstanding", "Status"],
            [
                (
                    row.invoice_number,
                    row.supplier_name,
                    row.invoice_date,
                    row.currency,
                    _amount(row.total_minor),
                    _amount(row.outstanding_minor),
                    _INVOICE_STATUS[row.reconciliation_status],
                )
                for row in invoices
            ],
            [75, None, _DATE, _CURRENCY, _AMOUNT, _AMOUNT, _STATUS],
            {4, 5},
        )
        if invoices
        else None,
        _counts(
            [
                (
                    invoice_status.count(ReconciliationStatus.UNMATCHED)
                    + invoice_status.count(ReconciliationStatus.PARTIALLY_MATCHED),
                    "unmatched or partly paid",
                ),
                (
                    invoice_status.count(ReconciliationStatus.SUGGESTED),
                    "with a suggested match waiting for approval",
                ),
            ]
        ),
    )
    lines = content.unmatched_transactions
    # Counted as the summary counts them: unmatched payments, and partly used lines.
    open_payments = sum(
        1
        for row in lines
        if row.reconciliation_status == ReconciliationStatus.PARTIALLY_MATCHED
        or (
            row.reconciliation_status == ReconciliationStatus.UNMATCHED
            and row.direction == Direction.DEBIT
        )
    )
    suggested_lines = sum(
        1 for row in lines if row.reconciliation_status == ReconciliationStatus.SUGGESTED
    )
    story += _section(
        text,
        f"Transactions not reconciled ({len(lines)})",
        _table(
            text,
            ["Date", "Description", "Direction", "Currency", "Amount", "Status"],
            [
                (
                    row.txn_date,
                    row.description,
                    _DIRECTION[row.direction],
                    row.currency,
                    _amount(row.amount_minor),
                    _LINE_STATUS[row.reconciliation_status],
                )
                for row in lines
            ],
            [_DATE, None, 54, _CURRENCY, _AMOUNT, _STATUS],
            {4},
        )
        if lines
        else None,
        _counts(
            [
                (open_payments, "payments unmatched or partly used"),
                (suggested_lines, "with a suggested match waiting for approval"),
                (len(lines) - open_payments - suggested_lines, "unmatched money received"),
            ]
        ),
    )
    exceptions = content.exceptions
    decided = sum(1 for row in exceptions if row.status != ExceptionStatus.OPEN)
    story += _section(
        text,
        f"Exceptions ({len(exceptions) - decided} open, {decided} decided)",
        _table(
            text,
            ["Type", "Severity", "Status", "Message", "Note", "Decided by"],
            [
                (
                    f"{_EXCEPTION_TYPE.get(row.exception_type) or _words(row.exception_type)} "
                    f"({row.rule_code})",
                    _words(row.severity.value),
                    _EXCEPTION_STATUS[row.status],
                    row.message,
                    row.resolution_note,
                    row.resolved_by.display_name if row.resolved_by else None,
                )
                for row in exceptions
            ],
            [90, 52, _STATUS, None, 90, 65],
            set(),
        )
        if exceptions
        else None,
    )
    if text.replaced:
        story.insert(1, Paragraph(text(MISSING_NOTE), _NOTICE))

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=_MARGIN,
        rightMargin=_MARGIN,
        topMargin=_MARGIN,
        bottomMargin=_MARGIN + 5 * mm,
        title=f"Reconciliation report: {batch.name}",
        author="DocuMatch AI",
        creator="DocuMatch AI",
    )
    document.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()

"""The report builders, fed with plain data (specification 9.10, FR-DA-5 and FR-DA-6)."""

import io
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pdfplumber
import pytest
from openpyxl import load_workbook

from app.schemas.audit import AuditEntryOut
from app.schemas.document import BatchTransactionOut, InvoiceOut
from app.schemas.exceptions import ExceptionRow
from app.schemas.matching import BatchSummary, MatchOut
from app.services.export_content import BatchInfo, ExportContent, matched_pairs, money
from app.services.export_pdf import build_pdf
from app.services.export_xlsx import AMOUNT_FORMAT, SHEETS, build_xlsx, safe_text
from app.services.file_store import FileStore

USER = {"id": 2, "display_name": "Reviewer User"}


def summary(**changes: Any) -> BatchSummary:
    values: dict[str, Any] = {
        "documents": {
            "total": 5,
            "by_type": {"INVOICE": 3},
            "needs_review": 1,
            "failed": 0,
            "in_progress": 0,
        },
        "invoices": {
            "total": 3,
            "reconciled": 1,
            "suggested": 1,
            "partially_matched": 0,
            "unmatched": 1,
            "total_minor": 123_456_78,
            "total_amount": "123456.78",
            "reconciled_minor": 1_000_00,
            "reconciled_amount": "1000.00",
        },
        "transactions": {
            "total": 4,
            "debits": 3,
            "reconciled": 1,
            "suggested": 1,
            "partially_matched": 0,
            "unmatched_debits": 1,
            "twins": 0,
            "only_in_statement": 0,
            "only_in_listing": 0,
        },
        "receipts": {"total": 0, "linked": 0},
        "matches": {"auto_matched": 1, "approved": 0, "suggested": 1, "rejected": 0},
        "exceptions": {"open": 2, "by_type": {"MISSING_PAYMENT": 2}, "by_severity": {"HIGH": 2}},
        "matching": {"last_run": None, "is_stale": False, "job": None},
    }
    return BatchSummary.model_validate(values | changes)


def invoice(number: str = "INV-1", supplier: str = "Northwind", **changes: Any) -> InvoiceOut:
    values: dict[str, Any] = {
        "id": 1,
        "document_id": 1,
        "filename": "inv.pdf",
        "document_status": "EXTRACTED",
        "invoice_number": number,
        "supplier_name": supplier,
        "invoice_date": "2026-01-05",
        "due_date": "2026-01-20",
        "currency": "MYR",
        "total_minor": 100_000,
        "total": "1000.00",
        "reconciliation_status": "UNMATCHED",
        "allocated_minor": 0,
        "allocated": "0.00",
        "outstanding_minor": 100_000,
        "outstanding": "1000.00",
        "confidence": 0.9,
    }
    return InvoiceOut.model_validate(values | changes)


def line(description: str = "TRF NORTHWIND", **changes: Any) -> BatchTransactionOut:
    values: dict[str, Any] = {
        "id": 7,
        "document_id": 2,
        "line_no": 1,
        "source_type": "BANK_STATEMENT",
        "txn_date": "2026-01-10",
        "value_date": None,
        "description": description,
        "reference": None,
        "direction": "DEBIT",
        "amount_minor": -2_50,
        "amount": "-2.50",
        "balance_minor": None,
        "balance": None,
        "currency": "MYR",
        "was_corrected": False,
        "filename": "statement.csv",
        "reconciliation_status": "UNMATCHED",
        "allocated_minor": 0,
        "allocated": "0.00",
        "counterparty_name": None,
        "twin_of": None,
    }
    return BatchTransactionOut.model_validate(values | changes)


def exception(note: str | None = None, **changes: Any) -> ExceptionRow:
    values: dict[str, Any] = {
        "id": 3,
        "batch_id": 1,
        "exception_type": "MISSING_PAYMENT",
        "rule_code": "MIS-1",
        "severity": "HIGH",
        "message": "Invoice INV-1 is due and has no payment.",
        "entity_type": "INVOICE",
        "entity_id": 1,
        "related_entity_type": None,
        "related_entity_id": None,
        "document_id": 1,
        "status": "OPEN",
        "resolution_note": note,
        "resolved_by": None,
        "resolved_at": None,
        "created_at": "2026-01-31T09:00:00.000Z",
    }
    return ExceptionRow.model_validate(values | changes)


def entry() -> AuditEntryOut:
    return AuditEntryOut.model_validate(
        {
            "id": 1,
            "occurred_at": "2026-01-31T09:00:00.000Z",
            "actor_type": "USER",
            "actor": USER,
            "action": "BATCH_CREATED",
            "entity_type": "batch",
            "entity_id": 1,
            "batch_id": 1,
            "batch_name": "January",
            "before": None,
            "after": {"name": "=cmd"},
            "metadata": None,
            "entry_hash": "a" * 64,
            "prev_hash": "0" * 64,
        }
    )


def match(invoices: list[tuple[str, int]], payments: list[tuple[int, int]]) -> MatchOut:
    """Invoice numbers with their allocations, and payment ids with theirs."""
    return MatchOut.model_validate(
        {
            "id": 9,
            "batch_id": 1,
            "match_type": "ONE_TO_ONE",
            "origin": "ENGINE",
            "status": "AUTO_MATCHED",
            "score": 97.5,
            "score_breakdown": None,
            "rule_checks": [],
            "all_gates_passed": True,
            "ai_rationale": None,
            "invoices": [
                invoice(number).model_dump()
                | {"allocated_here_minor": amount, "allocated_here": str(money(amount))}
                for number, amount in invoices
            ],
            "transactions": [
                line(id=number).model_dump()
                | {"allocated_here_minor": amount, "allocated_here": str(money(amount))}
                for number, amount in payments
            ],
            "receipts": [],
            "difference_minor": 0,
            "difference": "0.00",
            "decided_by": None,
            "decided_at": None,
            "decision_note": None,
            "created_at": "2026-01-31T09:00:00.000Z",
        }
    )


def content(**changes: Any) -> ExportContent:
    values: dict[str, Any] = {
        "batch": BatchInfo(1, "January", "MYR", "2026-01-01", "2026-01-31", "OPEN", None),
        "generated_at": "2026-02-01T08:30:00.000Z",
        "generated_by": "Reviewer User",
        "summary": summary(),
        "matched": matched_pairs([match([("INV-9", 100_000)], [(5, 100_000)])]),
        "unmatched_invoices": [invoice()],
        "unmatched_transactions": [line()],
        "exceptions": [exception()],
        "audit": [entry()],
    }
    return ExportContent(**(values | changes))


def rows(sheet: Any) -> list[tuple[Any, ...]]:
    return list(sheet.iter_rows(values_only=True))


# --- Shared ---


def test_money_is_exact() -> None:
    assert money(123_456_78) == Decimal("123456.78")
    assert money(-5) == Decimal("-0.05")
    assert isinstance(money(1), Decimal)


def test_each_pair_of_a_match_gets_its_share() -> None:
    one_payment_two_invoices = match([("A", 300), ("B", 700)], [(1, 1000)])
    two_payments_one_invoice = match([("A", 1000)], [(1, 400), (2, 600)])
    found = matched_pairs([one_payment_two_invoices, two_payments_one_invoice])
    assert [(pair.invoice_number, pair.allocated_minor) for pair in found] == [
        ("A", 300),
        ("B", 700),
        ("A", 400),
        ("A", 600),
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("=HYPERLINK(1)", "'=HYPERLINK(1)"),
        ("+1", "'+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("Northwind = fine", "Northwind = fine"),
        ("a\x00b", "ab"),
    ],
)
def test_text_that_looks_like_a_formula_is_defused(text: str, expected: str) -> None:
    assert safe_text(text) == expected


# --- Excel ---


def test_workbook_layout() -> None:
    book = load_workbook(io.BytesIO(build_xlsx(content())))
    assert book.sheetnames == list(SHEETS)
    for sheet in book.worksheets:
        assert sheet.freeze_panes == "A2"
        assert sheet.auto_filter.ref == sheet.dimensions
        assert all(cell.font.bold for cell in sheet[1])


def test_summary_has_the_generated_block_and_the_figures() -> None:
    book = load_workbook(io.BytesIO(build_xlsx(content())))
    found = {(section, item): value for section, item, value in rows(book["Summary"])[1:]}
    assert found["Report", "Generated by"] == "Reviewer User"
    assert found["Report", "Generated at (UTC)"] == datetime(2026, 2, 1, 8, 30)
    assert found["Report", "Batch"] == "January"
    assert found["Report", "Period start"] == datetime(2026, 1, 1)
    assert found["Invoices", "Total amount"] == pytest.approx(123456.78)
    assert found["Invoices", "Unmatched"] == 1
    assert found["Exceptions", "Open, severity HIGH"] == 2
    assert found["Matching", "Last run"] == "Not run yet"
    amount = next(row for row in book["Summary"].iter_rows() if row[1].value == "Total amount")
    assert amount[2].number_format == AMOUNT_FORMAT


def test_amounts_are_numbers_and_dates_are_dates() -> None:
    book = load_workbook(io.BytesIO(build_xlsx(content())))
    header, values = list(book["Unmatched Transactions"].iter_rows())[:2]
    cells = {title.value: cell for title, cell in zip(header, values, strict=True)}
    assert cells["Amount"].value == pytest.approx(-2.5)
    assert cells["Amount"].data_type == "n"
    assert cells["Amount"].number_format == AMOUNT_FORMAT
    assert cells["Date"].value == datetime(2026, 1, 10)
    assert cells["Date"].is_date
    matched = rows(book["Matched"])
    assert matched[0][:3] == ("Match ID", "Status", "Origin")
    assert matched[1][0] == 9
    assert matched[1][8] == pytest.approx(1000)


def test_an_unreadable_date_stays_text() -> None:
    book = load_workbook(
        io.BytesIO(build_xlsx(content(unmatched_invoices=[invoice(invoice_date="03/04/2026")])))
    )
    assert rows(book["Unmatched Invoices"])[1][3] == "03/04/2026"


def test_no_text_cell_becomes_a_formula() -> None:
    hostile = content(
        unmatched_invoices=[invoice(number="=1+1", supplier='=HYPERLINK("http://x","y")')],
        unmatched_transactions=[line(description="@SUM(A1)", reference="-2+3")],
        exceptions=[exception(note="+cmd|' /C calc'!A0")],
    )
    book = load_workbook(io.BytesIO(build_xlsx(hostile)))
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                assert cell.data_type != "f", (sheet.title, cell.coordinate, cell.value)
    invoice_row = rows(book["Unmatched Invoices"])[1]
    assert invoice_row[1] == "'=1+1"
    assert invoice_row[2] == '\'=HYPERLINK("http://x","y")'
    assert invoice_row[6] == pytest.approx(1000)
    line_row = rows(book["Unmatched Transactions"])[1]
    assert (line_row[2], line_row[3]) == ("'@SUM(A1)", "'-2+3")
    assert line_row[6] == pytest.approx(-2.5)
    assert rows(book["Exceptions"])[1][10] == "'+cmd|' /C calc'!A0"
    # JSON is text too, and starts with a brace.
    assert rows(book["Audit Trail"])[1][8] == '{"name": "=cmd"}'


def test_empty_sheets_still_have_their_headers() -> None:
    empty = content(
        matched=[], unmatched_invoices=[], unmatched_transactions=[], exceptions=[], audit=[]
    )
    book = load_workbook(io.BytesIO(build_xlsx(empty)))
    for name in SHEETS[1:]:
        assert len(rows(book[name])) == 1


# --- PDF ---


def pdf_text(data: bytes) -> list[str]:
    with pdfplumber.open(io.BytesIO(data)) as document:
        return [page.extract_text() or "" for page in document.pages]


def pdf_cells(data: bytes) -> set[str]:
    """Every table cell, its wrapped lines joined."""
    with pdfplumber.open(io.BytesIO(data)) as document:
        return {
            " ".join((cell or "").split())
            for page in document.pages
            for table in page.extract_tables()
            for row in table
            for cell in row
        }


def test_pdf_shows_the_summary_and_the_tables() -> None:
    data = build_pdf(content())
    pages = pdf_text(data)
    text = "\n".join(pages)
    assert "Reconciliation report: January" in text
    assert "Currency MYR" in text
    assert "2026-01-01 to 2026-01-31" in text
    assert "123,456.78" in text
    assert "1,000.00" in text
    assert "Invoices not reconciled (1)" in text
    assert "Transactions not reconciled (1)" in text
    assert "Exceptions (1 open, 0 decided)" in text
    assert "Invoice INV-1 is due and has no payment." in pdf_cells(data)
    assert "Generated by DocuMatch AI on 2026-02-01 08:30 UTC by Reviewer User" in text
    assert "Page 1" in pages[0]
    assert "closed with" not in text


def test_a_closed_batch_with_open_exceptions_says_so() -> None:
    closed = content(
        batch=BatchInfo(1, "January", "MYR", None, None, "CLOSED", "2026-02-01T00:00:00.000Z")
    )
    text = "\n".join(pdf_text(build_pdf(closed)))
    assert "This batch was closed with 2 open exceptions." in text
    assert "Period not set" in text


def test_long_tables_continue_and_long_text_wraps() -> None:
    long_word = "X" * 300
    many = [
        line(id=number, description=f"Payment {number} {long_word} " + "word " * 40)
        for number in range(60)
    ]
    data = build_pdf(content(unmatched_transactions=many))
    with pdfplumber.open(io.BytesIO(data)) as document:
        assert len(document.pages) > 2
        for number, page in enumerate(document.pages, 1):
            assert page.width == pytest.approx(595.28, abs=0.1)  # A4 portrait
            assert all(char["x1"] <= page.width for char in page.chars)
            text = page.extract_text() or ""
            assert f"Page {number}" in text
            if number > 1 and "Payment" in text:
                assert "Description" in text  # The header row is repeated.
    assert "Payment 59" in "".join(pdf_text(data))


def test_pdf_shows_words_not_stored_values() -> None:
    data = build_pdf(
        content(
            batch=BatchInfo(1, "January", "MYR", None, None, "READY_FOR_REVIEW", None),
            unmatched_invoices=[invoice(reconciliation_status="PARTIALLY_MATCHED")],
            unmatched_transactions=[line(reconciliation_status="SUGGESTED")],
            exceptions=[
                exception(),
                exception(
                    exception_type="DUPLICATE_PAYMENT",
                    rule_code="DUP-2",
                    severity="MEDIUM",
                    status="APPROVED",
                ),
            ],
        )
    )
    text = "\n".join(pdf_text(data))
    assert "Status Ready for review" in text
    cells = pdf_cells(data)
    for words in (
        "Partly paid",
        "Suggested",
        "Debit",
        "Invoice without payment (MIS-1)",
        "Possible double payment (DUP-2)",
        "High",
        "Medium",
        "Open",
        "Approved",
    ):
        assert words in cells, words
    for stored in ("PARTIALLY", "MATCHED", "READY_FOR", "MISSING_PAYMENT", "DEBIT", "HIGH"):
        assert stored not in text, stored


def test_pdf_tiles_count_as_the_tables_and_the_dashboard() -> None:
    """Unmatched or partly paid, as on the dashboard; the table also lists suggested ones."""
    figures = summary()
    figures.invoices.unmatched = 1
    figures.invoices.partially_matched = 1
    figures.invoices.suggested = 1
    figures.transactions.unmatched_debits = 1
    figures.transactions.partially_matched = 1
    figures.transactions.suggested = 1
    data = build_pdf(
        content(
            summary=figures,
            unmatched_invoices=[
                invoice(reconciliation_status=status)
                for status in ("UNMATCHED", "PARTIALLY_MATCHED", "SUGGESTED")
            ],
            unmatched_transactions=[
                line(id=1),
                line(id=2, reconciliation_status="PARTIALLY_MATCHED"),
                line(id=3, reconciliation_status="SUGGESTED"),
                line(id=4, direction="CREDIT", amount_minor=5_00, amount="5.00"),
            ],
        )
    )
    cells = pdf_cells(data)
    assert "Invoices unmatched or partly paid 2" in cells
    assert "Payments unmatched or partly used 2" in cells
    text = " ".join(" ".join(pdf_text(data)).split())
    assert "Invoices not reconciled (3)" in text
    assert "2 unmatched or partly paid, 1 with a suggested match waiting for approval." in text
    assert "Transactions not reconciled (4)" in text
    assert (
        "2 payments unmatched or partly used, 1 with a suggested match waiting for approval, "
        "1 unmatched money received." in text
    )


def test_pdf_shows_the_currency_of_each_line() -> None:
    data = build_pdf(
        content(
            unmatched_invoices=[invoice(currency="USD", total_minor=12_345, total="123.45")],
            unmatched_transactions=[line(currency="SGD")],
        )
    )
    with pdfplumber.open(io.BytesIO(data)) as document:
        tables = [table for page in document.pages for table in page.extract_tables()]
    invoices = next(table for table in tables if table[0][1] == "Supplier")
    lines = next(table for table in tables if table[0][0] == "Date")
    assert invoices[0][3] == lines[0][3] == "Currency"
    assert (invoices[1][3], invoices[1][4]) == ("USD", "123.45")
    assert lines[1][3] == "SGD"


def test_pdf_keeps_greek_cyrillic_and_polish_text() -> None:
    name = "Łódź Трейдинг Ελλάς"
    data = build_pdf(
        content(
            batch=BatchInfo(1, name, "MYR", None, None, "OPEN", None),
            unmatched_invoices=[invoice(supplier=name)],
            generated_by="Zoë Ångström",
        )
    )
    text = "\n".join(pdf_text(data))
    assert f"Reconciliation report: {name}" in text
    assert name in pdf_cells(data)
    assert "by Zoë Ångström" in text
    assert "\u25a1" not in text
    assert "cannot be shown" not in text


def test_pdf_marks_characters_it_cannot_show() -> None:
    data = build_pdf(content(unmatched_invoices=[invoice(supplier="東京商事 Tokyo")]))
    text = "\n".join(pdf_text(data))
    assert "\u25a1\u25a1\u25a1\u25a1 Tokyo" in text
    assert "Some characters cannot be shown in this PDF; the Excel export has the full text." in (
        " ".join(text.split())
    )
    # Once, under the title.
    assert text.count("cannot be shown") == 1
    assert text.index("cannot be shown") < text.index("Currency MYR")


def test_pdf_with_nothing_to_list() -> None:
    empty = content(unmatched_invoices=[], unmatched_transactions=[], exceptions=[])
    text = "\n".join(pdf_text(build_pdf(empty)))
    assert text.count("None.") == 3


def test_markup_in_text_is_shown_as_text() -> None:
    text = "\n".join(
        pdf_text(build_pdf(content(unmatched_invoices=[invoice(supplier="<b>A&B</b>")])))
    )
    assert "<b>A&B</b>" in text


# --- Files ---


def test_an_export_file_appears_complete_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileStore(tmp_path / "data")
    store.prepare()
    temp = store.write_temp(b"report")
    stored = store.export_path(3, 4, "pdf")
    assert store.locate_export(stored) is None
    store.place_export(temp, stored)
    assert not temp.exists()
    located = store.locate_export(stored)
    assert located is not None
    assert located.read_bytes() == b"report"
    assert store.locate_export("files/../secret.key") is None
    assert store.locate(stored) is None  # Not a document file.

    def full(*_: Any) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("os.fsync", full)
    with pytest.raises(OSError, match="No space"):
        store.write_temp(b"other")
    assert list(store.temp_dir.iterdir()) == []


def test_leftovers_are_removed_at_start(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "data")
    store.prepare()
    kept = store.export_path(1, 1, "xlsx")
    store.place_export(store.write_temp(b"kept"), kept)
    store.place_export(store.write_temp(b"orphan"), store.export_path(2, 5, "pdf"))
    store.write_temp(b"half written")
    store.recover_exports({kept})
    assert store.locate_export(kept) is not None
    assert not (store.exports_dir / "2").exists()
    assert list(store.temp_dir.iterdir()) == []
    store.remove_exports(1)
    assert not (store.exports_dir / "1").exists()

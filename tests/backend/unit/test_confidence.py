"""Confidence from what can be observed (specification 9.4.5)."""

import pytest

from app.models.enums import DocType
from app.pipelines.confidence import (
    document_confidence,
    field_confidence,
    grounding,
    has_valid_form,
    ocr_confidence,
    score_fields,
    statement_confidence,
)
from app.pipelines.types import (
    ExtractedField,
    PageText,
    StatementResult,
    TextSource,
    Token,
    TransactionRow,
)

BOX = (0.1, 0.1, 0.3, 0.12)


def scanned(*tokens: Token, mean: float = 0.9) -> PageText:
    return PageText(1, TextSource.OCR, None, " ".join(t.text for t in tokens), tokens, mean)


def test_weights() -> None:
    assert field_confidence(1, 1, 1, 1) == 1.0
    assert field_confidence(1, 1, 1, 0.5) == 0.9
    assert field_confidence(1, 1, 1, 0) == 0.8
    # Without consistency its weight goes to grounding.
    assert field_confidence(0, 1, 1, None) == 0.4
    assert field_confidence(0.6, 1, 1, None) == 0.76


def test_grounded_and_ungrounded() -> None:
    printed = ExtractedField("supplier_name", "Northwind", True, 1, BOX)
    invented = ExtractedField("supplier_name", "Evil Corp", False)
    pages = [PageText(1, TextSource.TEXT_LAYER, None, "Northwind", (), 1.0)]
    scored = score_fields([printed, invented, ExtractedField("po_number", None, False)], pages, {})
    assert [field.confidence for field in scored] == [1.0, 0.4, 0.0]


@pytest.mark.parametrize(("printed", "expected"), [("1NV-0O42", 0.76), ("INV-0043", 0.4)])
def test_ocr_confusion_counts_as_partly_grounded(printed: str, expected: float) -> None:
    field = ExtractedField("invoice_number", "INV-0042", False)
    page = PageText(1, TextSource.TEXT_LAYER, None, f"Invoice {printed}", (), 1.0)
    assert score_fields([field], [page], {})[0].confidence == expected


def test_a_value_the_model_did_not_read_is_less_certain() -> None:
    replaced = ExtractedField("invoice_number", "INV-1", True, 1, BOX, "The AI gave ...", "PO-7")
    assert grounding(replaced, "") == 0.6


def test_ocr_confidence_of_the_words_in_the_box() -> None:
    page = scanned(
        Token("INV-1", 0.5, (0.12, 0.1, 0.2, 0.12)), Token("Other", 1.0, (0.6, 0.6, 0.7, 0.62))
    )
    assert ocr_confidence(ExtractedField("invoice_number", "INV-1", True, 1, BOX), [page]) == 0.5
    assert ocr_confidence(ExtractedField("invoice_number", "INV-1", True, 1, None), [page]) == 0.9


def test_arithmetic_inconsistency_lowers_amount_confidence() -> None:
    total = ExtractedField("total", "1080.00", True, 1, BOX)
    page = PageText(1, TextSource.TEXT_LAYER, None, "1,080.00", (), 1.0)
    (agreeing,) = score_fields([total], [page], {"total": 1.0})
    (unchecked,) = score_fields([total], [page], {})
    (failing,) = score_fields([total], [page], {"total": 0.0})
    assert (agreeing.confidence, unchecked.confidence, failing.confidence) == (1.0, 0.9, 0.8)


@pytest.mark.parametrize(
    ("name", "value", "valid"),
    [
        ("invoice_date", "2026-01-08", True),
        ("invoice_date", "08/01/2026", False),
        ("total", "1080.00", True),
        ("total", "1.080,00", False),
        ("currency", "USD", True),
        ("currency", "$", False),
        ("invoice_number", "INV-7", True),
        ("invoice_number", "pending", False),
        ("supplier_name", "Acme", True),
        ("supplier_name", "1234", False),
    ],
)
def test_form(name: str, value: str, valid: bool) -> None:
    assert has_valid_form(name, value) is valid


def test_document_confidence_is_the_lowest_critical_field() -> None:
    values = {
        "invoice_number": 0.9,
        "supplier_name": 0.76,
        "invoice_date": 1.0,
        "total": 1.0,
        "po_number": 0.0,
    }
    assert document_confidence(DocType.INVOICE, values) == 0.76
    assert document_confidence(DocType.INVOICE, values | {"total": None}) is None
    assert document_confidence(DocType.RECEIPT, {"payment_date": 1.0, "amount": 0.9}) == 0.9


def _row(line: int, amount: int, balance: int | None) -> TransactionRow:
    return TransactionRow(line, "2026-01-05", "TRF", "DEBIT", amount, balance_minor=balance)


def test_statement_confidence() -> None:
    good = StatementResult(
        (_row(1, 100, 900), _row(2, 100, 800)), opening_minor=1000, closing_minor=800
    )
    assert statement_confidence(good, []) == 1.0
    broken = StatementResult((_row(1, 100, 900), _row(2, 100, 850)), opening_minor=1000)
    assert statement_confidence(broken, []) == 0.8
    assert statement_confidence(StatementResult((_row(1, 100, None),)), []) == 0.9
    assert (
        statement_confidence(StatementResult(good.rows, used_llm=True, opening_minor=1000), [])
        == 0.7
    )
    assert statement_confidence(StatementResult(()), []) == 0.0
    assert statement_confidence(StatementResult((), opening_minor=5, closing_minor=5), []) == 1.0

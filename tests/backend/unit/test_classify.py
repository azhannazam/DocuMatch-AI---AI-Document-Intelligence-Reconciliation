import pytest

from app.models.enums import DocType
from app.pipelines.classify import classify, is_credit_note
from pipeline_support import INVOICE_TEXT, RECEIPT_TEXT, page

STATEMENT = """\
Meridian Bank
Statement of account    Account number 001-2233
Date         Description        Debit     Credit    Balance
01/01/2026   Opening balance                         500.00
02/01/2026   Invoice INV-1 paid   100.00             400.00
03/01/2026   Deposit                       50.00     450.00
04/01/2026   Card fee               5.00             445.00
"""


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (INVOICE_TEXT, DocType.INVOICE),
        # Quotes the invoice it pays.
        (RECEIPT_TEXT, DocType.RECEIPT),
        (STATEMENT, DocType.BANK_STATEMENT),
        (INVOICE_TEXT.replace("INVOICE", "I N V O I C E", 1), DocType.INVOICE),
        # A design without a title, with "Purchase order" as one of its labels.
        (
            "Acme Ltd\nINVOICE NUMBER   DATE OF ISSUE   AMOUNT DUE\nA-1   2 Jul 2026   5.00\n"
            "Billed to   Purchase order\nGreenfield   PO-7",
            DocType.INVOICE,
        ),
        # Terms may mention other documents.
        (INVOICE_TEXT + "\nNo credit note is issued after 30 days.", DocType.INVOICE),
        (INVOICE_TEXT.replace("INVOICE", "CREDIT NOTE", 1), DocType.UNKNOWN),
        (INVOICE_TEXT.replace("INVOICE", "PROFORMA INVOICE", 1), DocType.UNKNOWN),
        (INVOICE_TEXT.replace("INVOICE", "QUOTATION", 1), DocType.UNKNOWN),
        ("Dear Sir or Madam, we enjoyed the meeting.", DocType.UNKNOWN),
        ("", DocType.UNKNOWN),
    ],
)
def test_keywords(text: str, kind: DocType) -> None:
    assert classify([page(text)], None) is kind


def test_no_pages() -> None:
    assert classify([], None) is DocType.UNKNOWN
    assert not is_credit_note([])


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        ("INVOICE", DocType.INVOICE),
        ("UNKNOWN", DocType.UNKNOWN),
        (None, DocType.UNKNOWN),
        ("something else", DocType.UNKNOWN),
    ],
)
def test_the_model_settles_ties(answer: str | None, kind: DocType) -> None:
    asked = []

    def ask(text: str, options: list[str]) -> str | None:
        asked.append((text, options))
        return answer

    assert classify([page("Dear customer")], ask) is kind
    assert asked == [("Dear customer", ["INVOICE", "RECEIPT", "BANK_STATEMENT", "UNKNOWN"])]


def test_the_model_is_not_asked_when_it_is_clear() -> None:
    assert classify([page(INVOICE_TEXT)], lambda *_: pytest.fail("asked")) is DocType.INVOICE


def test_credit_note_by_number() -> None:
    assert is_credit_note([page("Acme Ltd\nCredit note no. CN-7   Date 1 Jan 2026")])

import pytest

from app.models import BankTransaction, Invoice
from app.services.arithmetic import _balance_issues, _invoice_issues, updated_issues
from app.services.review_notes import ReviewNotes


@pytest.mark.parametrize(
    ("subtotal", "tax", "total", "lines", "count"),
    [
        (1000, 80, 1080, [400, 600], 0),
        (1000, None, 1000, [], 0),
        (1080, 80, 1080, [1080], 0),  # Tax included in the prices.
        (None, 80, 1080, [1000], 0),
        (None, None, 1080, [1080], 0),
        (1000, 80, None, [1], 0),
        (1000, 80, 1080, [400, None], 0),  # Incomplete, so nothing can be said.
        (1000, 80, 1100, [1000], 1),
        (1000, 80, 1080, [400], 1),
        (1000, 80, 1100, [400], 2),
        (0, 0, 0, [5], 1),
    ],
)
def test_invoice_sums(
    subtotal: int | None, tax: int | None, total: int | None, lines: list[int | None], count: int
) -> None:
    invoice = Invoice(subtotal_minor=subtotal, tax_minor=tax, total_minor=total)
    assert len(_invoice_issues(invoice, lines)) == count


def rows(*values: tuple[str, int, int | None]) -> list[BankTransaction]:
    return [
        BankTransaction(
            line_no=number,
            txn_date="2026-01-05",
            direction=direction,
            amount_minor=amount,
            balance_minor=balance,
        )
        for number, (direction, amount, balance) in enumerate(values, start=1)
    ]


def test_running_balance() -> None:
    good = rows(("DEBIT", 10, 90), ("CREDIT", 5, 95), ("DEBIT", 1, None), ("DEBIT", 4, 90))
    notes = ReviewNotes()
    assert _balance_issues(good, notes) == ()
    assert _balance_issues(good[::-1], notes) == (), "newest first"
    assert _balance_issues([], notes) == ()
    assert len(_balance_issues(rows(("DEBIT", 10, 90), ("DEBIT", 5, 95)), notes)) == 1
    assert _balance_issues(good, ReviewNotes(opening_minor=100, closing_minor=90)) == ()
    assert len(_balance_issues(good, ReviewNotes(opening_minor=100, closing_minor=80))) == 1


def test_findings_are_replaced_only_when_the_sums_change() -> None:
    old, new = "The line items add up to 1.00, x", "The line items add up to 2.00, x"
    assert updated_issues(["A", old], [old], [new]) == ("A", new)
    assert updated_issues(["A", old], [old], []) == ("A",)
    assert updated_issues(["A", old], [], []) == ("A", old), "the pipeline knows more"
    assert updated_issues(["A"], [old], [old]) == ("A",), "accepted before"
    total = "The amounts do not add up: x"
    assert updated_issues(["A"], [old], [old, total]) == ("A", total)

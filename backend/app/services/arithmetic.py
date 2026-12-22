"""What must be right whoever entered the values. Checked again after every correction."""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.models import BankTransaction, Batch, DocType, Document, Invoice
from app.pipelines.balances import balance_issues
from app.pipelines.normalise import minor_to_text
from app.pipelines.types import TransactionRow
from app.repositories import records as repository
from app.services import review_notes
from app.services.record_fields import RECORD_TYPES
from app.services.review_notes import OTHER_CURRENCY, ReviewNotes

# The same words as the pipeline uses, so that its findings are recognised.
_TOTALS = "The amounts do not add up: "
_LINES = "The line items add up to "
_BALANCE = "The balance does not follow from the transactions "
_CLOSING = "The opening balance "
# Findings that a sum or a balance does not agree. Validation reports them (ARI-1, ARI-2).
RECHECKED_SUMS = (_TOTALS, _LINES, _BALANCE, _CLOSING)
_RECHECKED = (*RECHECKED_SUMS, OTHER_CURRENCY)


def updated_issues(
    present: Sequence[str], before: Sequence[str], after: Sequence[str]
) -> tuple[str, ...]:
    """``present`` with its sums checked again. ``before`` and ``after`` are the ``issues`` around
    a correction.

    A finding from before that was not reported stays unreported: the pipeline sees the printed
    page and accepts, for example, a difference that is the shipping cost.
    """
    if before == after:
        return tuple(present)
    accepted = [issue for issue in before if issue not in present]
    others = [issue for issue in present if not issue.startswith(_RECHECKED)]
    return (*others, *(issue for issue in after if issue not in accepted))


def issues(session: Session, document: Document) -> tuple[str, ...]:
    record_type = RECORD_TYPES.get(DocType(document.doc_type))
    if record_type is not None:
        record = repository.record_of(session, record_type.entity, document.id)
        if record is None:
            return ()
        batch_currency = session.get_one(Batch, document.batch_id).currency
        found = review_notes.record_currency_issue(record.currency, batch_currency)
        if isinstance(record, Invoice):
            items = repository.line_items(session, record.id)
            found += _invoice_issues(record, [item.amount_minor for item in items])
        return found
    if document.doc_type in (DocType.BANK_STATEMENT, DocType.TRANSACTION_LISTING):
        rows = repository.transactions_of(session, document.id)
        return _balance_issues(rows, review_notes.read(document))
    return ()


def _invoice_issues(invoice: Invoice, line_amounts: Sequence[int | None]) -> tuple[str, ...]:
    subtotal, tax, total = invoice.subtotal_minor, invoice.tax_minor, invoice.total_minor
    if total is None:
        return ()
    found = []
    tax_included = tax is not None and total == subtotal
    if subtotal is not None and not tax_included and subtotal + (tax or 0) != total:
        found.append(
            f"{_TOTALS}subtotal {minor_to_text(subtotal)} and tax {minor_to_text(tax or 0)} "
            f"do not give the total {minor_to_text(total)}."
        )
    amounts = [amount for amount in line_amounts if amount is not None]
    if amounts and len(amounts) == len(line_amounts):
        targets = [subtotal, total] if subtotal is not None else [total, total - (tax or 0)]
        if sum(amounts) not in targets:
            name = "total" if subtotal is None else "subtotal"
            found.append(
                f"{_LINES}{minor_to_text(sum(amounts))}, which does not match "
                f"the {name} {minor_to_text(targets[0] or 0)}."
            )
    return tuple(found)


def _balance_issues(rows: Sequence[BankTransaction], notes: ReviewNotes) -> tuple[str, ...]:
    return tuple(
        balance_issues(
            [
                TransactionRow(
                    line_no=row.line_no,
                    txn_date=row.txn_date,
                    description="",
                    direction=row.direction,
                    amount_minor=row.amount_minor,
                    balance_minor=row.balance_minor,
                )
                for row in rows
            ],
            notes.opening_minor,
            notes.closing_minor,
        )
    )

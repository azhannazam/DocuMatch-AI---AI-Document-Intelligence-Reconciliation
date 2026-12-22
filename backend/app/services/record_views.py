"""How invoices, receipts and transactions look in API responses, built in bulk."""

from collections import defaultdict
from collections.abc import Collection, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, lazyload

from app.engines.types import AiHint
from app.models import (
    BankTransaction,
    DocStatus,
    Document,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    Receipt,
    ReconciliationStatus,
)
from app.pipelines.normalise import minor_to_text
from app.repositories import records as repository
from app.repositories.bulk import chunks, fetch
from app.schemas.document import AiHintOut, BatchTransactionOut, InvoiceOut, ReceiptOut
from app.services.document_views import optional_amount, transaction_out
from app.services.facts import ALLOCATING, read_hint

# --- Loading with their documents ---


def load_invoices(session: Session, ids: Collection[int]) -> dict[int, Invoice]:
    query = select(Invoice).options(
        joinedload(Invoice.document).options(lazyload(Document.uploader))
    )
    return {row.id: row for row in fetch(session, query, Invoice.id, ids)}


def load_receipts(session: Session, ids: Collection[int]) -> dict[int, Receipt]:
    query = select(Receipt).options(
        joinedload(Receipt.document).options(lazyload(Document.uploader))
    )
    return {row.id: row for row in fetch(session, query, Receipt.id, ids)}


def load_transactions(session: Session, ids: Collection[int]) -> dict[int, BankTransaction]:
    query = select(BankTransaction).options(
        joinedload(BankTransaction.document).options(lazyload(Document.uploader))
    )
    return {row.id: row for row in fetch(session, query, BankTransaction.id, ids)}


# --- Rows ---


def invoice_allocations(session: Session, invoice_ids: Collection[int]) -> dict[int, int]:
    """What automatic and approved matches allocate to each invoice."""
    found: dict[int, int] = defaultdict(int)
    for part in chunks(invoice_ids):
        query = (
            select(MatchGroupItem.invoice_id, func.sum(MatchGroupItem.allocated_minor))
            .join(MatchGroup, MatchGroup.id == MatchGroupItem.match_group_id)
            .where(MatchGroupItem.invoice_id.in_(part), MatchGroup.status.in_(ALLOCATING))
            .group_by(MatchGroupItem.invoice_id)
        )
        for number, total in session.execute(query).tuples():
            if number is not None:
                found[number] = total or 0
    return found


def invoice_rows(session: Session, rows: Sequence[Invoice]) -> list[InvoiceOut]:
    allocations = invoice_allocations(session, [row.id for row in rows])
    result = []
    for row in rows:
        allocated = allocations.get(row.id, 0)
        outstanding = None if row.total_minor is None else row.total_minor - allocated
        result.append(
            InvoiceOut(
                id=row.id,
                document_id=row.document_id,
                filename=row.document.original_filename,
                document_status=DocStatus(row.document.status),
                invoice_number=row.invoice_number,
                supplier_name=row.supplier_name,
                invoice_date=row.invoice_date,
                due_date=row.due_date,
                currency=row.currency,
                total_minor=row.total_minor,
                total=optional_amount(row.total_minor),
                reconciliation_status=ReconciliationStatus(row.reconciliation_status),
                allocated_minor=allocated,
                allocated=minor_to_text(allocated),
                outstanding_minor=outstanding,
                outstanding=optional_amount(outstanding),
                confidence=row.document.overall_confidence,
            )
        )
    return result


def receipt_rows(rows: Sequence[Receipt]) -> list[ReceiptOut]:
    return [
        ReceiptOut(
            id=row.id,
            document_id=row.document_id,
            filename=row.document.original_filename,
            document_status=DocStatus(row.document.status),
            receipt_number=row.receipt_number,
            payee_name=row.payee_name,
            payment_date=row.payment_date,
            currency=row.currency,
            amount_minor=row.amount_minor,
            amount=optional_amount(row.amount_minor),
            reconciliation_status=ReconciliationStatus(row.reconciliation_status),
            confidence=row.document.overall_confidence,
        )
        for row in rows
    ]


def _hint_out(hint: AiHint | None) -> AiHintOut | None:
    if hint is None or not (hint.counterparty or hint.references):
        return None
    return AiHintOut(counterparty=hint.counterparty, references=list(hint.references))


def transaction_rows(
    session: Session, rows: Sequence[BankTransaction]
) -> list[BatchTransactionOut]:
    corrected: set[int] = set()
    for part in chunks(row.id for row in rows):
        corrected |= repository.corrected_transactions(session, part)
    return [
        BatchTransactionOut(
            **dict(transaction_out(row, corrected)),
            filename=row.document.original_filename,
            reconciliation_status=ReconciliationStatus(row.reconciliation_status),
            allocated_minor=row.allocated_minor,
            allocated=minor_to_text(row.allocated_minor),
            counterparty_name=row.counterparty_name,
            ai_hint=_hint_out(read_hint(row.ai_hints_json)),
            twin_of=row.cross_source_twin_id,
        )
        for row in rows
    ]

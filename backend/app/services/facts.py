"""Loads what the engines work on from the database, in a few bulk queries per batch."""

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.engines.types import (
    AiHint,
    DocumentFact,
    GroupFact,
    InvoiceFact,
    MatchingInput,
    MatchStatus,
    ReceiptFact,
    TransactionFact,
    ValidationInput,
)
from app.models import (
    BankTransaction,
    Batch,
    DocStatus,
    DocType,
    Document,
    DocumentPage,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    Receipt,
)
from app.services import review_notes
from app.services.arithmetic import RECHECKED_SUMS

# Only these have business data; a document that is processed again has none until it is done.
WITH_DATA = (DocStatus.EXTRACTED, DocStatus.NEEDS_REVIEW, DocStatus.VERIFIED)
CHECKED = frozenset({DocStatus.EXTRACTED, DocStatus.VERIFIED})
# Groups whose allocations count. Suggestions do not.
ALLOCATING = (MatchStatus.AUTO_MATCHED, MatchStatus.APPROVED)
ACTIVE = (MatchStatus.SUGGESTED, MatchStatus.AUTO_MATCHED, MatchStatus.APPROVED)
# A list of ids, or a query that selects them.
Ids = Collection[int] | Select[tuple[int]]


@dataclass(frozen=True, slots=True)
class BatchFacts:
    currency: str
    invoices: tuple[InvoiceFact, ...]
    transactions: tuple[TransactionFact, ...]
    receipts: tuple[ReceiptFact, ...]

    def matching_input(
        self, groups: Iterable[GroupFact], rejected: Collection[str]
    ) -> MatchingInput:
        return MatchingInput(
            currency=self.currency,
            invoices=self.invoices,
            transactions=self.transactions,
            receipts=self.receipts,
            approved=tuple(groups),
            rejected=frozenset(rejected),
        )


def load_records(session: Session, batch: Batch) -> BatchFacts:
    return BatchFacts(
        currency=batch.currency,
        invoices=invoice_facts(session, batch),
        transactions=transaction_facts(session, batch.id),
        receipts=receipt_facts(session, batch),
    )


def invoice_facts(
    session: Session, batch: Batch, ids: Ids | None = None
) -> tuple[InvoiceFact, ...]:
    query = (
        select(Invoice, Document.status)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.batch_id == batch.id, Document.status.in_(WITH_DATA))
        .order_by(Invoice.id)
    )
    if ids is not None:
        query = query.where(Invoice.id.in_(ids))
    return tuple(
        InvoiceFact(
            id=row.id,
            document_id=row.document_id,
            is_checked=status in CHECKED,
            number=row.invoice_number,
            number_norm=row.invoice_number_norm,
            supplier=row.supplier_name,
            supplier_norm=row.supplier_name_norm,
            invoice_date=row.invoice_date,
            due_date=row.due_date,
            currency=row.currency or batch.currency,
            total_minor=row.total_minor,
        )
        for row, status in session.execute(query).tuples()
    )


def receipt_facts(
    session: Session, batch: Batch, ids: Ids | None = None
) -> tuple[ReceiptFact, ...]:
    query = (
        select(Receipt, Document.status)
        .join(Document, Document.id == Receipt.document_id)
        .where(Receipt.batch_id == batch.id, Document.status.in_(WITH_DATA))
        .order_by(Receipt.id)
    )
    if ids is not None:
        query = query.where(Receipt.id.in_(ids))
    return tuple(
        ReceiptFact(
            id=row.id,
            document_id=row.document_id,
            is_checked=status in CHECKED,
            number=row.receipt_number,
            payee=row.payee_name,
            payee_norm=row.payee_name_norm,
            payment_date=row.payment_date,
            amount_minor=row.amount_minor,
            currency=row.currency or batch.currency,
            invoice_number_norm=row.referenced_invoice_number_norm,
        )
        for row, status in session.execute(query).tuples()
    )


_TRANSACTION_COLUMNS = (
    BankTransaction.id,
    BankTransaction.document_id,
    Document.status,
    BankTransaction.source_type,
    BankTransaction.line_no,
    BankTransaction.txn_date,
    BankTransaction.description,
    BankTransaction.reference,
    BankTransaction.reference_norm,
    BankTransaction.direction,
    BankTransaction.amount_minor,
    BankTransaction.currency,
    BankTransaction.ai_hints_json,
)


def transaction_facts(
    session: Session, batch_id: int, ids: Ids | None = None
) -> tuple[TransactionFact, ...]:
    # Columns only: a statement can have thousands of lines.
    query = (
        select(*_TRANSACTION_COLUMNS)
        .join(Document, Document.id == BankTransaction.document_id)
        .where(BankTransaction.batch_id == batch_id, Document.status.in_(WITH_DATA))
        .order_by(BankTransaction.id)
    )
    if ids is not None:
        query = query.where(BankTransaction.id.in_(ids))
    return tuple(
        TransactionFact(
            id=row.id,
            document_id=row.document_id,
            is_checked=row.status in CHECKED,
            source_type=row.source_type,
            line_no=row.line_no,
            txn_date=row.txn_date,
            description=row.description,
            reference=row.reference,
            reference_norm=row.reference_norm,
            direction=row.direction,
            amount_minor=row.amount_minor,
            currency=row.currency,
            hint=read_hint(row.ai_hints_json),
        )
        for row in session.execute(query)
    )


def read_hint(stored: str | None) -> AiHint | None:
    if not stored:
        return None
    try:
        content = json.loads(stored)
        return AiHint(
            counterparty=content.get("counterparty") or None,
            references=tuple(str(text) for text in content.get("references") or ()),
        )
    except (ValueError, AttributeError, TypeError):
        return None


# --- Matches ---


def group_facts(
    session: Session,
    batch_id: int,
    statuses: Collection[MatchStatus],
    *,
    exclude: Collection[int] = (),
) -> tuple[GroupFact, ...]:
    """Stored groups with these statuses, oldest first."""
    query = (
        select(MatchGroup.id, MatchGroup.status, MatchGroup.pair_key, MatchGroupItem)
        .join(MatchGroupItem, MatchGroupItem.match_group_id == MatchGroup.id)
        .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(statuses))
        .order_by(MatchGroup.id, MatchGroupItem.id)
    )
    if exclude:
        query = query.where(MatchGroup.id.not_in(exclude))
    heads: dict[int, tuple[str, str]] = {}
    invoices: dict[int, dict[int, int]] = defaultdict(dict)
    transactions: dict[int, dict[int, int]] = defaultdict(dict)
    receipts: dict[int, list[int]] = defaultdict(list)
    for group_id, status, key, item in session.execute(query).tuples():
        heads[group_id] = (status, key)
        if item.invoice_id is not None:
            invoices[group_id][item.invoice_id] = item.allocated_minor
        elif item.bank_transaction_id is not None:
            transactions[group_id][item.bank_transaction_id] = item.allocated_minor
        elif item.receipt_id is not None:
            receipts[group_id].append(item.receipt_id)
    return tuple(
        GroupFact(
            id=group_id,
            status=MatchStatus(status),
            pair_key=key,
            invoices=invoices[group_id],
            transactions=transactions[group_id],
            receipt_ids=tuple(receipts[group_id]),
        )
        for group_id, (status, key) in heads.items()
    )


def rejected_keys(session: Session, batch_id: int) -> set[str]:
    query = select(MatchGroup.pair_key).where(
        MatchGroup.batch_id == batch_id, MatchGroup.status == MatchStatus.REJECTED
    )
    return set(session.scalars(query))


@dataclass(frozen=True, slots=True)
class Decisions:
    """What people decided. A plan is only stored if these did not change while it was made."""

    approved: tuple[GroupFact, ...]
    rejected: frozenset[str]


def decisions(session: Session, batch_id: int) -> Decisions:
    return Decisions(
        approved=group_facts(session, batch_id, [MatchStatus.APPROVED]),
        rejected=frozenset(rejected_keys(session, batch_id)),
    )


def twins(session: Session, batch_id: int) -> dict[int, int]:
    query = select(BankTransaction.id, BankTransaction.cross_source_twin_id).where(
        BankTransaction.batch_id == batch_id, BankTransaction.cross_source_twin_id.is_not(None)
    )
    return {line: twin for line, twin in session.execute(query).tuples() if twin is not None}


def counterparties(session: Session, batch_id: int) -> dict[int, str]:
    query = select(BankTransaction.id, BankTransaction.counterparty_name).where(
        BankTransaction.batch_id == batch_id, BankTransaction.counterparty_name.is_not(None)
    )
    return {line: name for line, name in session.execute(query).tuples() if name}


# --- Validation ---


def document_facts(
    session: Session, batch: Batch, document_ids: Collection[int] | None = None
) -> tuple[DocumentFact, ...]:
    query = select(Document).where(Document.batch_id == batch.id).order_by(Document.id)
    if document_ids is not None:
        query = query.where(Document.id.in_(document_ids))
    documents = list(session.scalars(query))
    foreign = _other_currencies(session, batch, document_ids)
    facts = []
    for document in documents:
        notes = review_notes.read(document)
        facts.append(
            DocumentFact(
                id=document.id,
                filename=document.original_filename,
                doc_type=document.doc_type,
                status=document.status,
                error_code=document.error_code,
                error_message=document.error_message,
                issues=notes.issues,
                field_issues=notes.field_issues,
                confidence=document.overall_confidence,
                other_currencies=tuple(sorted(foreign.get(document.id, ()))),
                # The pipeline's own findings, which also leave out what it accepted on the page.
                arithmetic_issues=tuple(
                    issue for issue in notes.issues if issue.startswith(RECHECKED_SUMS)
                ),
            )
        )
    return tuple(facts)


def _other_currencies(
    session: Session, batch: Batch, document_ids: Collection[int] | None
) -> dict[int, set[str]]:
    found: dict[int, set[str]] = defaultdict(set)
    for model in (Invoice, Receipt, BankTransaction):
        query = (
            select(model.document_id, model.currency)
            .where(
                model.batch_id == batch.id,
                model.currency.is_not(None),
                model.currency != batch.currency,
            )
            .distinct()
        )
        if document_ids is not None:
            query = query.where(model.document_id.in_(document_ids))
        for document_id, currency in session.execute(query).tuples():
            if currency:
                found[document_id].add(currency)
    return found


def page_texts(session: Session, batch_id: int) -> dict[int, str]:
    """The text of every invoice, for the check for near-identical documents (DUP-4)."""
    query = (
        select(DocumentPage.document_id, DocumentPage.page_text)
        .join(Document, Document.id == DocumentPage.document_id)
        .where(Document.batch_id == batch_id, Document.doc_type == DocType.INVOICE)
        .order_by(DocumentPage.document_id, DocumentPage.page_number)
    )
    texts: dict[int, list[str]] = defaultdict(list)
    for document_id, text in session.execute(query).tuples():
        texts[document_id].append(text)
    return {document_id: "\n".join(pages) for document_id, pages in texts.items()}


def validation_input(
    session: Session,
    batch: Batch,
    records: BatchFacts,
    *,
    has_matching: bool,
    texts: Mapping[int, str] | None = None,
) -> ValidationInput:
    return ValidationInput(
        currency=batch.currency,
        period_start=batch.period_start,
        period_end=batch.period_end,
        documents=document_facts(session, batch),
        invoices=records.invoices,
        transactions=records.transactions,
        receipts=records.receipts,
        groups=group_facts(session, batch.id, ACTIVE),
        twins=twins(session, batch.id),
        counterparties=counterparties(session, batch.id),
        has_matching=has_matching,
        texts=texts,
    )

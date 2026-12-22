"""Pages, model runs and the business data of documents."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import Select, delete, func, insert, or_, select, update
from sqlalchemy.orm import Session, contains_eager, lazyload

from app.models import (
    BankTransaction,
    Direction,
    Document,
    DocumentPage,
    EntityKind,
    ExtractionRun,
    FieldValue,
    Invoice,
    InvoiceLineItem,
    Receipt,
    TransactionSource,
)
from app.repositories.paging import PageRequest, fetch_page

# --- Pages ---


def pages(session: Session, document_id: int) -> list[DocumentPage]:
    query = select(DocumentPage).where(DocumentPage.document_id == document_id)
    return list(session.scalars(query.order_by(DocumentPage.page_number)))


def page_summaries(
    session: Session, document_id: int
) -> list[tuple[int, str, str | None, float | None]]:
    """Number, text source, engine and mean confidence, without the text."""
    query = (
        select(
            DocumentPage.page_number,
            DocumentPage.text_source,
            DocumentPage.ocr_engine,
            DocumentPage.mean_confidence,
        )
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number)
    )
    return list(session.execute(query).tuples())


def page_texts(session: Session, document_id: int) -> list[tuple[int, str]]:
    query = (
        select(DocumentPage.page_number, DocumentPage.page_text)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number)
    )
    return list(session.execute(query).tuples())


def page_image_path(session: Session, document_id: int, number: int) -> str | None:
    return session.scalar(
        select(DocumentPage.image_path).where(
            DocumentPage.document_id == document_id, DocumentPage.page_number == number
        )
    )


def all_image_paths(session: Session) -> list[str]:
    query = select(DocumentPage.image_path).where(DocumentPage.image_path.is_not(None))
    return [path for path in session.scalars(query) if path is not None]


def delete_pages(session: Session, document_id: int) -> None:
    session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))


# --- Model runs ---


def runs(session: Session, document_id: int) -> list[ExtractionRun]:
    query = select(ExtractionRun).where(ExtractionRun.document_id == document_id)
    return list(session.scalars(query.order_by(ExtractionRun.id)))


def current_run(session: Session, document_id: int) -> ExtractionRun | None:
    """The last of the runs behind the present data."""
    query = select(ExtractionRun).where(
        ExtractionRun.document_id == document_id, ExtractionRun.is_current == 1
    )
    return session.scalar(query.order_by(ExtractionRun.id.desc()).limit(1))


def retire_runs(session: Session, document_id: int) -> None:
    session.execute(
        update(ExtractionRun)
        .where(ExtractionRun.document_id == document_id, ExtractionRun.is_current == 1)
        .values(is_current=0)
    )


# --- Business data ---


def delete_records(session: Session, document_ids: Sequence[int]) -> None:
    """Remove the business data of documents, with field values, which no foreign key covers."""
    for model, kind in (
        (Invoice, EntityKind.INVOICE),
        (Receipt, EntityKind.RECEIPT),
        (BankTransaction, EntityKind.BANK_TRANSACTION),
    ):
        owned = model.document_id.in_(document_ids)
        session.execute(
            delete(FieldValue).where(
                FieldValue.entity_type == kind,
                FieldValue.entity_id.in_(select(model.id).where(owned)),
            )
        )
        session.execute(delete(model).where(owned))


def record_of(
    session: Session, model: type[Invoice] | type[Receipt], document_id: int
) -> Invoice | Receipt | None:
    # mypy joins the two types to their common base class.
    query = cast("Select[tuple[Invoice | Receipt]]", select(model))
    return session.scalar(query.where(model.document_id == document_id))


def line_items(session: Session, invoice_id: int) -> list[InvoiceLineItem]:
    query = select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id)
    return list(session.scalars(query.order_by(InvoiceLineItem.line_no)))


def delete_line_items(session: Session, invoice_id: int) -> None:
    session.execute(delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id))


def field_values(session: Session, kind: EntityKind, entity_id: int) -> dict[str, FieldValue]:
    query = select(FieldValue).where(
        FieldValue.entity_type == kind, FieldValue.entity_id == entity_id
    )
    return {value.field_name: value for value in session.scalars(query)}


def field_values_of(
    session: Session, kind: EntityKind, entity_ids: Sequence[int]
) -> dict[tuple[int, str], FieldValue]:
    query = select(FieldValue).where(
        FieldValue.entity_type == kind, FieldValue.entity_id.in_(entity_ids)
    )
    return {(value.entity_id, value.field_name): value for value in session.scalars(query)}


def add_transactions(session: Session, rows: list[dict[str, Any]]) -> None:
    if rows:
        session.execute(insert(BankTransaction), rows)


def transaction_count(session: Session, document_id: int) -> int:
    query = select(func.count()).where(BankTransaction.document_id == document_id)
    return session.scalar(query) or 0


def transactions_of(session: Session, document_id: int) -> list[BankTransaction]:
    query = select(BankTransaction).where(BankTransaction.document_id == document_id)
    return list(session.scalars(query.order_by(BankTransaction.line_no)))


def make_room(session: Session, document_id: int, line_no: int) -> None:
    """Move the transactions from ``line_no`` on down by one."""
    # In two steps, because line numbers are unique at every moment.
    of_document = BankTransaction.document_id == document_id
    session.execute(
        update(BankTransaction)
        .where(of_document, BankTransaction.line_no >= line_no)
        .values(line_no=-BankTransaction.line_no - 1)
    )
    session.execute(
        update(BankTransaction)
        .where(of_document, BankTransaction.line_no < 0)
        .values(line_no=-BankTransaction.line_no)
    )


def last_line_no(session: Session, document_id: int) -> int:
    query = select(func.max(BankTransaction.line_no)).where(
        BankTransaction.document_id == document_id
    )
    return session.scalar(query) or 0


def delete_transactions(session: Session, transaction_ids: Sequence[int]) -> None:
    """Twin links to these rows must have been removed first."""
    session.execute(
        delete(FieldValue).where(
            FieldValue.entity_type == EntityKind.BANK_TRANSACTION,
            FieldValue.entity_id.in_(transaction_ids),
        )
    )
    session.execute(delete(BankTransaction).where(BankTransaction.id.in_(transaction_ids)))


def transactions_by_id(
    session: Session, document_id: int, transaction_ids: Sequence[int]
) -> dict[int, BankTransaction]:
    query = select(BankTransaction).where(
        BankTransaction.document_id == document_id, BankTransaction.id.in_(transaction_ids)
    )
    return {row.id: row for row in session.scalars(query)}


def corrected_transactions(session: Session, transaction_ids: Sequence[int]) -> set[int]:
    query = select(FieldValue.entity_id).where(
        FieldValue.entity_type == EntityKind.BANK_TRANSACTION,
        FieldValue.entity_id.in_(transaction_ids),
        FieldValue.was_corrected == 1,
    )
    return set(session.scalars(query))


def corrected_transactions_of(session: Session, document_id: int) -> list[BankTransaction]:
    corrected = select(FieldValue.entity_id).where(
        FieldValue.entity_type == EntityKind.BANK_TRANSACTION, FieldValue.was_corrected == 1
    )
    query = select(BankTransaction).where(
        BankTransaction.document_id == document_id, BankTransaction.id.in_(corrected)
    )
    return list(session.scalars(query.order_by(BankTransaction.line_no)))


# --- Lists. Every order ends with a unique column, so that pages never overlap. ---


@dataclass(frozen=True, slots=True)
class RecordFilter:
    """Amounts in minor units, dates as ISO text, both inclusive."""

    search: str = ""
    statuses: Collection[str] = ()
    amount_min: int | None = None
    amount_max: int | None = None
    date_from: str | None = None
    date_to: str | None = None


def _filtered(query: Select[Any], wanted: RecordFilter, status: Any, amount: Any, day: Any) -> Any:
    if wanted.statuses:
        query = query.where(status.in_(wanted.statuses))
    if wanted.amount_min is not None:
        query = query.where(amount >= wanted.amount_min)
    if wanted.amount_max is not None:
        query = query.where(amount <= wanted.amount_max)
    if wanted.date_from is not None:
        query = query.where(day >= wanted.date_from)
    if wanted.date_to is not None:
        query = query.where(day <= wanted.date_to)
    return query


def invoice_page(
    session: Session, batch_id: int, paging: PageRequest, wanted: RecordFilter
) -> tuple[list[Invoice], int]:
    search = wanted.search
    query = (
        select(Invoice)
        .join(Invoice.document)
        .where(Invoice.batch_id == batch_id)
        .options(contains_eager(Invoice.document).options(lazyload(Document.uploader)))
        .order_by(Invoice.document_id.desc())
    )
    if search:
        query = query.where(
            or_(
                Invoice.invoice_number.icontains(search, autoescape=True),
                Invoice.supplier_name.icontains(search, autoescape=True),
            )
        )
    query = _filtered(
        query, wanted, Invoice.reconciliation_status, Invoice.total_minor, Invoice.invoice_date
    )
    return fetch_page(session, query, paging)


def receipt_page(
    session: Session, batch_id: int, paging: PageRequest, wanted: RecordFilter
) -> tuple[list[Receipt], int]:
    search = wanted.search
    query = (
        select(Receipt)
        .join(Receipt.document)
        .where(Receipt.batch_id == batch_id)
        .options(contains_eager(Receipt.document).options(lazyload(Document.uploader)))
        .order_by(Receipt.document_id.desc())
    )
    if search:
        query = query.where(
            or_(
                Receipt.receipt_number.icontains(search, autoescape=True),
                Receipt.payee_name.icontains(search, autoescape=True),
            )
        )
    query = _filtered(
        query, wanted, Receipt.reconciliation_status, Receipt.amount_minor, Receipt.payment_date
    )
    return fetch_page(session, query, paging)


def document_transaction_page(
    session: Session, document_id: int, paging: PageRequest
) -> tuple[list[BankTransaction], int]:
    query = select(BankTransaction).where(BankTransaction.document_id == document_id)
    return fetch_page(session, query.order_by(BankTransaction.line_no), paging)


def batch_transaction_page(
    session: Session,
    batch_id: int,
    paging: PageRequest,
    wanted: RecordFilter,
    direction: Direction | None,
    source_type: TransactionSource | None,
    *,
    include_twins: bool = False,
) -> tuple[list[BankTransaction], int]:
    search = wanted.search
    query = (
        select(BankTransaction)
        .join(BankTransaction.document)
        .where(BankTransaction.batch_id == batch_id)
        .options(contains_eager(BankTransaction.document).options(lazyload(Document.uploader)))
        .order_by(BankTransaction.txn_date, BankTransaction.id)
    )
    if direction is not None:
        query = query.where(BankTransaction.direction == direction)
    if source_type is not None:
        query = query.where(BankTransaction.source_type == source_type)
    if search:
        query = query.where(
            or_(
                BankTransaction.description.icontains(search, autoescape=True),
                BankTransaction.reference.icontains(search, autoescape=True),
                BankTransaction.counterparty_name.icontains(search, autoescape=True),
            )
        )
    if not include_twins:
        query = query.where(BankTransaction.cross_source_twin_id.is_(None))
    query = _filtered(
        query,
        wanted,
        BankTransaction.reconciliation_status,
        BankTransaction.amount_minor,
        BankTransaction.txn_date,
    )
    return fetch_page(session, query, paging)

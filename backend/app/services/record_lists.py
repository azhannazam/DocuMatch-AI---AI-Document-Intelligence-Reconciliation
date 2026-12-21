"""Lists of the invoices, receipts and transactions in a batch."""

from app.db import Database
from app.models import Direction, DocStatus, TransactionSource
from app.repositories import records as repository
from app.repositories.paging import PageRequest
from app.schemas.common import Page
from app.schemas.document import BatchTransactionOut, InvoiceOut, ReceiptOut, TransactionOut
from app.services.batches import get_or_404 as get_batch
from app.services.document_access import get_or_404 as get_document
from app.services.document_views import optional_amount, transaction_out


class RecordLists:
    def __init__(self, db: Database) -> None:
        self._db = db

    def invoices(self, batch_id: int, paging: PageRequest, search: str) -> Page[InvoiceOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.invoice_page(session, batch_id, paging, search)
            items = [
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
                )
                for row in rows
            ]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def receipts(self, batch_id: int, paging: PageRequest, search: str) -> Page[ReceiptOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.receipt_page(session, batch_id, paging, search)
            items = [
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
                )
                for row in rows
            ]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def transactions(
        self,
        batch_id: int,
        paging: PageRequest,
        search: str,
        direction: Direction | None,
        source_type: TransactionSource | None,
    ) -> Page[BatchTransactionOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.batch_transaction_page(
                session, batch_id, paging, search, direction, source_type
            )
            corrected = repository.corrected_transactions(session, [row.id for row in rows])
            items = [
                BatchTransactionOut(
                    **dict(transaction_out(row, corrected)),
                    filename=row.document.original_filename,
                )
                for row in rows
            ]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def document_transactions(self, document_id: int, paging: PageRequest) -> Page[TransactionOut]:
        with self._db.read() as session:
            get_document(session, document_id)
            rows, total = repository.document_transaction_page(session, document_id, paging)
            corrected = repository.corrected_transactions(session, [row.id for row in rows])
            items = [transaction_out(row, corrected) for row in rows]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

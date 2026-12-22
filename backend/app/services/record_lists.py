"""Lists of the invoices, receipts and transactions in a batch."""

from app.db import Database
from app.models import Direction, TransactionSource
from app.repositories import records as repository
from app.repositories.paging import PageRequest
from app.repositories.records import RecordFilter
from app.schemas.common import Page
from app.schemas.document import BatchTransactionOut, InvoiceOut, ReceiptOut, TransactionOut
from app.services.batches import get_or_404 as get_batch
from app.services.document_access import get_or_404 as get_document
from app.services.document_views import transaction_out
from app.services.record_views import invoice_rows, receipt_rows, transaction_rows


class RecordLists:
    def __init__(self, db: Database) -> None:
        self._db = db

    def invoices(
        self, batch_id: int, paging: PageRequest, wanted: RecordFilter
    ) -> Page[InvoiceOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.invoice_page(session, batch_id, paging, wanted)
            items = invoice_rows(session, rows)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def receipts(
        self, batch_id: int, paging: PageRequest, wanted: RecordFilter
    ) -> Page[ReceiptOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.receipt_page(session, batch_id, paging, wanted)
            items = receipt_rows(rows)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def transactions(
        self,
        batch_id: int,
        paging: PageRequest,
        wanted: RecordFilter,
        direction: Direction | None,
        source_type: TransactionSource | None,
        *,
        include_twins: bool = False,
    ) -> Page[BatchTransactionOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            rows, total = repository.batch_transaction_page(
                session,
                batch_id,
                paging,
                wanted,
                direction,
                source_type,
                include_twins=include_twins,
            )
            items = transaction_rows(session, rows)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def document_transactions(self, document_id: int, paging: PageRequest) -> Page[TransactionOut]:
        with self._db.read() as session:
            get_document(session, document_id)
            rows, total = repository.document_transaction_page(session, document_id, paging)
            corrected = repository.corrected_transactions(session, [row.id for row in rows])
            items = [transaction_out(row, corrected) for row in rows]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

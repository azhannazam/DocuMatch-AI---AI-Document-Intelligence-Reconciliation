from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, invalid_field, not_found
from app.models import Batch, BatchStatus
from app.pipelines.types import DateOrder
from app.repositories import audit as audit_repository
from app.repositories import batches as repository
from app.repositories import documents as document_repository
from app.repositories import records
from app.repositories.paging import PageRequest
from app.schemas.batch import BatchCreate, BatchDetail, BatchOut, BatchUpdate, DocumentCounts
from app.schemas.common import Page, UserRef
from app.services import audit, findings
from app.services.audit import Action, Actor, EntityType
from app.services.events import Change, EventHub
from app.services.file_store import FileStore
from app.services.job_queue import JobQueue
from app.timeutil import utc_now

_SNAPSHOT_FIELDS = ("name", "currency", "period_start", "period_end", "date_order", "status")


def get_or_404(session: Session, batch_id: int) -> Batch:
    batch = repository.get(session, batch_id)
    if batch is None:
        raise not_found("Batch")
    return batch


def require_not_closed(batch: Batch) -> None:
    if batch.status == BatchStatus.CLOSED:
        raise ApiError(ErrorCode.BATCH_CLOSED, "This batch is closed. Reopen it to make changes.")


def _require_idle(session: Session, batch: Batch) -> None:
    if repository.has_running_jobs(session, batch.id):
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION,
            "This batch is being processed or matched right now. Try again when that has finished.",
        )


def _snapshot(batch: Batch) -> dict[str, Any]:
    return {field: getattr(batch, field) for field in _SNAPSHOT_FIELDS}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _check_period(start: str | None, end: str | None) -> None:
    if start and end and start > end:
        raise invalid_field("period_end", "must not be before the start of the period")


def _to_schema(batch: Batch, document_count: int, open_exceptions: int) -> BatchOut:
    return BatchOut(
        id=batch.id,
        name=batch.name,
        currency=batch.currency,
        period_start=batch.period_start,
        period_end=batch.period_end,
        status=BatchStatus(batch.status),
        created_by=UserRef.model_validate(batch.creator),
        created_at=batch.created_at,
        closed_at=batch.closed_at,
        date_order=DateOrder(batch.date_order) if batch.date_order else None,
        document_count=document_count,
        open_exceptions=open_exceptions,
    )


class BatchService:
    def __init__(self, db: Database, files: FileStore, queue: JobQueue, events: EventHub) -> None:
        self._db = db
        self._files = files
        self._queue = queue
        self._events = events

    def list_batches(
        self, paging: PageRequest, status: BatchStatus | None, name_contains: str
    ) -> Page[BatchOut]:
        with self._db.read() as session:
            batches, total = repository.list_page(session, paging, status, name_contains)
            ids = [batch.id for batch in batches]
            counts = repository.document_counts(session, ids)
            exceptions = repository.open_exception_counts(session, ids)
            return Page[BatchOut](
                items=[
                    _to_schema(batch, counts.get(batch.id, 0), exceptions.get(batch.id, 0))
                    for batch in batches
                ],
                page=paging.page,
                page_size=paging.page_size,
                total=total,
            )

    def get_batch(self, batch_id: int) -> BatchDetail:
        with self._db.read() as session:
            batch = get_or_404(session, batch_id)
            documents = DocumentCounts(total=0, by_type={}, by_status={})
            for doc_type, status, count in document_repository.counts_by_type_and_status(
                session, batch_id
            ):
                documents.total += count
                documents.by_type[doc_type] = documents.by_type.get(doc_type, 0) + count
                documents.by_status[status] = documents.by_status.get(status, 0) + count
            exceptions = repository.open_exception_counts(session, [batch_id]).get(batch_id, 0)
            return BatchDetail(
                **dict(_to_schema(batch, documents.total, exceptions)), documents=documents
            )

    def require_exists(self, batch_id: int) -> None:
        with self._db.read() as session:
            get_or_404(session, batch_id)

    def create_batch(self, actor: Actor, request: BatchCreate) -> BatchOut:
        start, end = _iso(request.period_start), _iso(request.period_end)
        _check_period(start, end)
        with self._db.write() as session:
            batch = Batch(
                id=audit_repository.next_entity_id(session, Batch, EntityType.BATCH),
                name=request.name,
                currency=request.currency,
                period_start=start,
                period_end=end,
                date_order=request.date_order,
                status=BatchStatus.OPEN.value,
                created_by=actor.user_id,
                created_at=utc_now(),
            )
            session.add(batch)
            session.flush()
            _record_change(session, actor, Action.BATCH_CREATED, batch, before=None)
            return _to_schema(batch, 0, 0)

    def update_batch(self, actor: Actor, batch_id: int, request: BatchUpdate) -> BatchOut:
        with self._db.write() as session:
            batch = get_or_404(session, batch_id)
            require_not_closed(batch)
            before = _snapshot(batch)
            if request.name is not None:
                batch.name = request.name
            # An explicit null clears a date; a missing field leaves it alone.
            if "period_start" in request.model_fields_set:
                batch.period_start = _iso(request.period_start)
            if "period_end" in request.model_fields_set:
                batch.period_end = _iso(request.period_end)
            if "date_order" in request.model_fields_set:
                batch.date_order = request.date_order
            _check_period(batch.period_start, batch.period_end)
            after = _snapshot(batch)
            if after != before:
                _record_change(session, actor, Action.BATCH_UPDATED, batch, before)
            if (after["period_start"], after["period_end"]) != (
                before["period_start"],
                before["period_end"],
            ):
                # Whether an invoice counts as unpaid depends on the period (MIS-1).
                findings.validate_batch(session, batch)
                self._events.announce(session, Change(batch_id))
            return _with_count(session, batch)

    def close_batch(
        self, actor: Actor, batch_id: int, *, acknowledge_open_exceptions: bool = False
    ) -> BatchOut:
        with self._db.write() as session:
            batch = get_or_404(session, batch_id)
            if batch.status == BatchStatus.CLOSED:
                raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "This batch is already closed.")
            _require_idle(session, batch)
            open_exceptions = repository.open_exception_counts(session, [batch_id]).get(batch_id, 0)
            if open_exceptions and not acknowledge_open_exceptions:
                raise ApiError(
                    ErrorCode.OPEN_EXCEPTIONS,
                    f"This batch has {open_exceptions} open exceptions. Decide them first, or "
                    "confirm that you want to close the batch with them.",
                )
            before = _snapshot(batch)
            cancelled = self._queue.cancel_all_queued(session, batch)
            batch.closed_at = utc_now()
            session.flush()
            self._queue.refresh_batch(session, batch_id)
            metadata: dict[str, Any] = {"cancelled_jobs": cancelled} if cancelled else {}
            open_now = repository.open_exception_counts(session, [batch_id]).get(batch_id, 0)
            if open_now:
                metadata["open_exceptions"] = open_now
            _record_change(session, actor, Action.BATCH_CLOSED, batch, before, metadata or None)
            self._events.announce(session, Change(batch_id))
            return _with_count(session, batch)

    def reopen_batch(self, actor: Actor, batch_id: int) -> BatchOut:
        with self._db.write() as session:
            batch = get_or_404(session, batch_id)
            if batch.status != BatchStatus.CLOSED:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION, "Only a closed batch can be reopened."
                )
            before = _snapshot(batch)
            batch.closed_at = None
            session.flush()
            # Uploads from Phase 1 that were still waiting when the batch was closed.
            self._queue.enqueue_waiting(session, batch_id)
            self._queue.refresh_batch(session, batch_id)
            _record_change(session, actor, Action.BATCH_REOPENED, batch, before)
            return _with_count(session, batch)

    def delete_batch(self, actor: Actor, batch_id: int) -> None:
        with self._files.removal() as removal, self._db.write() as session:
            batch = get_or_404(session, batch_id)
            _require_idle(session, batch)
            before = _snapshot(batch) | {
                "document_count": document_repository.count_in_batch(session, batch_id)
            }
            self._queue.cancel_all_queued(session, batch, settle=False)
            # Everything else of the batch goes with it by ON DELETE CASCADE. Rows of all its
            # statements are deleted in one statement, so the links between twins hold until then.
            records.delete_records(session, document_repository.ids_in_batch(session, batch_id))
            session.delete(batch)
            self._events.announce(session, Change(batch_id, batch_deleted=True))
            audit.record(
                session,
                actor,
                Action.BATCH_DELETED,
                EntityType.BATCH,
                batch_id,
                batch_id=batch_id,
                before=before,
            )
            removal.stage(self._files.batch_dir(batch_id))
        # Reports can be made again, so they need no undo; leftovers go at the next start.
        self._files.remove_exports(batch_id)


def _with_count(session: Session, batch: Batch) -> BatchOut:
    return _to_schema(
        batch,
        document_repository.count_in_batch(session, batch.id),
        repository.open_exception_counts(session, [batch.id]).get(batch.id, 0),
    )


def _record_change(
    session: Session,
    actor: Actor,
    action: Action,
    batch: Batch,
    before: dict[str, Any] | None,
    metadata: dict[str, Any] | None = None,
) -> None:
    audit.record(
        session,
        actor,
        action,
        EntityType.BATCH,
        batch.id,
        batch_id=batch.id,
        before=before,
        after=_snapshot(batch),
        metadata=metadata,
    )

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, invalid_field, not_found
from app.models import Batch, BatchStatus
from app.repositories import audit as audit_repository
from app.repositories import batches as repository
from app.repositories import documents as document_repository
from app.repositories.paging import PageRequest
from app.schemas.batch import BatchCreate, BatchDetail, BatchOut, BatchUpdate, DocumentCounts
from app.schemas.common import Page, UserRef
from app.services import audit
from app.services.audit import Action, Actor, EntityType
from app.services.file_store import FileStore
from app.timeutil import utc_now

_SNAPSHOT_FIELDS = ("name", "currency", "period_start", "period_end", "status")


def get_or_404(session: Session, batch_id: int) -> Batch:
    batch = repository.get(session, batch_id)
    if batch is None:
        raise not_found("Batch")
    return batch


def require_not_closed(batch: Batch) -> None:
    if batch.status == BatchStatus.CLOSED:
        raise ApiError(ErrorCode.BATCH_CLOSED, "This batch is closed. Reopen it to make changes.")


def _require_idle(session: Session, batch: Batch) -> None:
    if batch.status == BatchStatus.PROCESSING or repository.has_running_jobs(session, batch.id):
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION, "Wait until processing of this batch has finished."
        )


def _snapshot(batch: Batch) -> dict[str, Any]:
    return {field: getattr(batch, field) for field in _SNAPSHOT_FIELDS}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _check_period(start: str | None, end: str | None) -> None:
    if start and end and start > end:
        raise invalid_field("period_end", "must not be before the start of the period")


def _to_schema(batch: Batch, document_count: int) -> BatchOut:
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
        document_count=document_count,
    )


class BatchService:
    def __init__(self, db: Database, files: FileStore) -> None:
        self._db = db
        self._files = files

    def list_batches(
        self, paging: PageRequest, status: BatchStatus | None, name_contains: str
    ) -> Page[BatchOut]:
        with self._db.read() as session:
            batches, total = repository.list_page(session, paging, status, name_contains)
            counts = repository.document_counts(session, [batch.id for batch in batches])
            return Page[BatchOut](
                items=[_to_schema(batch, counts.get(batch.id, 0)) for batch in batches],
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
            return BatchDetail(**dict(_to_schema(batch, documents.total)), documents=documents)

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
                status=BatchStatus.OPEN.value,
                created_by=actor.user_id,
                created_at=utc_now(),
            )
            session.add(batch)
            session.flush()
            _record_change(session, actor, Action.BATCH_CREATED, batch, before=None)
            return _to_schema(batch, 0)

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
            _check_period(batch.period_start, batch.period_end)
            if _snapshot(batch) != before:
                _record_change(session, actor, Action.BATCH_UPDATED, batch, before)
            return _with_count(session, batch)

    def close_batch(self, actor: Actor, batch_id: int) -> BatchOut:
        with self._db.write() as session:
            batch = get_or_404(session, batch_id)
            if batch.status == BatchStatus.CLOSED:
                raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "This batch is already closed.")
            _require_idle(session, batch)
            before = _snapshot(batch)
            batch.status = BatchStatus.CLOSED.value
            batch.closed_at = utc_now()
            _record_change(session, actor, Action.BATCH_CLOSED, batch, before)
            return _with_count(session, batch)

    def reopen_batch(self, actor: Actor, batch_id: int) -> BatchOut:
        with self._db.write() as session:
            batch = get_or_404(session, batch_id)
            if batch.status != BatchStatus.CLOSED:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION, "Only a closed batch can be reopened."
                )
            before = _snapshot(batch)
            batch.status = BatchStatus.OPEN.value
            batch.closed_at = None
            _record_change(session, actor, Action.BATCH_REOPENED, batch, before)
            return _with_count(session, batch)

    def delete_batch(self, actor: Actor, batch_id: int) -> None:
        with self._files.removal() as removal, self._db.write() as session:
            batch = get_or_404(session, batch_id)
            _require_idle(session, batch)
            before = _snapshot(batch) | {
                "document_count": document_repository.count_in_batch(session, batch_id)
            }
            session.delete(batch)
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


def _with_count(session: Session, batch: Batch) -> BatchOut:
    return _to_schema(batch, document_repository.count_in_batch(session, batch.id))


def _record_change(
    session: Session, actor: Actor, action: Action, batch: Batch, before: dict[str, Any] | None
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
    )

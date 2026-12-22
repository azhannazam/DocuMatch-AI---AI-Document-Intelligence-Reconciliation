from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import (
    SESSION_COOKIE,
    AdminUser,
    Paging,
    Records,
    ReviewerUser,
    RowId,
    Search,
    Services,
    ViewerUser,
)
from app.api.event_stream import HEARTBEAT_SECONDS, EventStream
from app.models import BatchStatus, Direction, TransactionSource
from app.schemas.batch import BatchClose, BatchCreate, BatchDetail, BatchOut, BatchUpdate
from app.schemas.common import Page
from app.schemas.document import BatchTransactionOut, InvoiceOut, ReceiptOut

router = APIRouter(prefix="/batches", tags=["batches"])


@router.get("")
def list_batches(
    services: Services,
    _: ViewerUser,
    paging: Paging,
    q: Search,
    status: BatchStatus | None = None,
) -> Page[BatchOut]:
    return services.batches.list_batches(paging, status, q)


@router.post("", status_code=201)
def create_batch(services: Services, current: ReviewerUser, body: BatchCreate) -> BatchOut:
    return services.batches.create_batch(current.actor, body)


@router.get("/{batch_id}")
def get_batch(services: Services, _: ViewerUser, batch_id: RowId) -> BatchDetail:
    return services.batches.get_batch(batch_id)


@router.patch("/{batch_id}")
def update_batch(
    services: Services, current: ReviewerUser, batch_id: RowId, body: BatchUpdate
) -> BatchOut:
    return services.batches.update_batch(current.actor, batch_id, body)


@router.post("/{batch_id}/close")
def close_batch(
    services: Services, current: ReviewerUser, batch_id: RowId, body: BatchClose | None = None
) -> BatchOut:
    acknowledged = body.acknowledge_open_exceptions if body else False
    return services.batches.close_batch(
        current.actor, batch_id, acknowledge_open_exceptions=acknowledged
    )


@router.post("/{batch_id}/reopen")
def reopen_batch(services: Services, current: AdminUser, batch_id: RowId) -> BatchOut:
    return services.batches.reopen_batch(current.actor, batch_id)


@router.delete("/{batch_id}", status_code=204)
def delete_batch(services: Services, current: AdminUser, batch_id: RowId) -> None:
    services.batches.delete_batch(current.actor, batch_id)


@router.get("/{batch_id}/invoices")
def list_invoices(
    services: Services, _: ViewerUser, batch_id: RowId, paging: Paging, wanted: Records
) -> Page[InvoiceOut]:
    return services.records.invoices(batch_id, paging, wanted)


@router.get("/{batch_id}/receipts")
def list_receipts(
    services: Services, _: ViewerUser, batch_id: RowId, paging: Paging, wanted: Records
) -> Page[ReceiptOut]:
    return services.records.receipts(batch_id, paging, wanted)


@router.get("/{batch_id}/transactions")
def list_transactions(
    services: Services,
    _: ViewerUser,
    batch_id: RowId,
    paging: Paging,
    wanted: Records,
    direction: Direction | None = None,
    source_type: TransactionSource | None = None,
    include_twins: bool = False,
) -> Page[BatchTransactionOut]:
    return services.records.transactions(
        batch_id, paging, wanted, direction, source_type, include_twins=include_twins
    )


@router.get(
    "/{batch_id}/events",
    status_code=200,
    response_class=EventStream,
    responses={200: {"content": {"text/event-stream": {}}, "description": "`change` events"}},
)
async def stream_events(
    request: Request, services: Services, _: ViewerUser, batch_id: RowId
) -> EventStream:
    await run_in_threadpool(services.batches.require_exists, batch_id)
    cookie = request.cookies.get(SESSION_COOKIE)

    async def still_allowed() -> bool:
        return await run_in_threadpool(services.users.is_logged_in, cookie)

    return EventStream(services.events, batch_id, still_allowed, HEARTBEAT_SECONDS)

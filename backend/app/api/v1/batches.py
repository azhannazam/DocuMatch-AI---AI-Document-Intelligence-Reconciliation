from fastapi import APIRouter

from app.api.deps import AdminUser, Paging, ReviewerUser, RowId, Search, Services, ViewerUser
from app.models import BatchStatus
from app.schemas.batch import BatchCreate, BatchDetail, BatchOut, BatchUpdate
from app.schemas.common import Page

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
def close_batch(services: Services, current: ReviewerUser, batch_id: RowId) -> BatchOut:
    return services.batches.close_batch(current.actor, batch_id)


@router.post("/{batch_id}/reopen")
def reopen_batch(services: Services, current: AdminUser, batch_id: RowId) -> BatchOut:
    return services.batches.reopen_batch(current.actor, batch_id)


@router.delete("/{batch_id}", status_code=204)
def delete_batch(services: Services, current: AdminUser, batch_id: RowId) -> None:
    services.batches.delete_batch(current.actor, batch_id)

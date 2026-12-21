from fastapi import APIRouter

from app.api.deps import ReviewerUser, RowId, Services, ViewerUser
from app.schemas.job import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}")
def get_job(services: Services, _: ViewerUser, job_id: RowId) -> JobOut:
    return services.queue.get_job(job_id)


@router.post("/{job_id}/cancel")
def cancel_job(services: Services, current: ReviewerUser, job_id: RowId) -> JobOut:
    return services.queue.cancel_job(current.actor, job_id)

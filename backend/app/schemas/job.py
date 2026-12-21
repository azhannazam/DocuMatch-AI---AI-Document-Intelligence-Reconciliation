from pydantic import BaseModel

from app.models.enums import JobStatus, JobType


class JobRef(BaseModel):
    """The job a document is waiting for. ``last_error`` explains a retry."""

    id: int
    status: JobStatus
    progress: float
    run_after: str
    attempts: int
    last_error: str | None


class JobOut(BaseModel):
    id: int
    job_type: JobType
    status: JobStatus
    progress: float
    attempts: int
    last_error: str | None
    batch_id: int | None

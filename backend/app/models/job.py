from sqlalchemy import REAL, CheckConstraint, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, one_of
from app.models.enums import JobStatus, JobType


class Job(Base):
    """Background work. ``payload_json`` of PROCESS_DOCUMENT holds the document id."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(one_of("job_type", JobType)),
        CheckConstraint(one_of("status", JobStatus)),
        CheckConstraint("progress BETWEEN 0 AND 1"),
        Index("ix_jobs_pick", "status", "run_after"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_type: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str] = mapped_column(Text)
    batch_id: Mapped[int | None]
    status: Mapped[str] = mapped_column(
        Text, default=JobStatus.QUEUED.value, server_default=JobStatus.QUEUED.value
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(default=3, server_default=text("3"))
    run_after: Mapped[str] = mapped_column(Text)
    locked_at: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[float] = mapped_column(REAL, default=0, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text)

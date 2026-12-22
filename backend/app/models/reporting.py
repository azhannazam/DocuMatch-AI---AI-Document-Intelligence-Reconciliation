"""Exports of a batch, and evaluation runs with their per-item results."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, one_of
from app.models.enums import (
    EvalMetricGroup,
    EvalOutcome,
    EvalRunStatus,
    ExportFormat,
    ExportStatus,
)


class Export(Base):
    __tablename__ = "exports"
    __table_args__ = (
        CheckConstraint(one_of("format", ExportFormat)),
        CheckConstraint(one_of("status", ExportStatus)),
        Index("ix_exports_batch", "batch_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    format: Mapped[str] = mapped_column(Text)
    # Relative to the data directory; set once the file is complete.
    file_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (CheckConstraint(one_of("status", EvalRunStatus)),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_name: Mapped[str] = mapped_column(Text)
    dataset_version: Mapped[str] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    ocr_engine: Mapped[str] = mapped_column(Text)
    git_commit: Mapped[str | None] = mapped_column(Text)
    n_documents: Mapped[int]
    metrics_json: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    started_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text)
    # Hardware, operating system and versions, for reports.
    environment_json: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)


class EvalItem(Base):
    __tablename__ = "eval_items"
    __table_args__ = (
        CheckConstraint(one_of("metric_group", EvalMetricGroup)),
        CheckConstraint(one_of("outcome", EvalOutcome)),
        Index("ix_eval_items_run", "eval_run_id", "metric_group"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    eval_run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"))
    metric_group: Mapped[str] = mapped_column(Text)
    item_key: Mapped[str] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(Text)
    actual: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)

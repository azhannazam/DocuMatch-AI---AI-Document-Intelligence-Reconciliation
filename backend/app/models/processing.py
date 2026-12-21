"""What processing reads from a document before any business data is made of it."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, one_of
from app.pipelines.types import OcrEngine, RunStatus, TextSource


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (
        CheckConstraint("page_number >= 1"),
        CheckConstraint(one_of("text_source", TextSource)),
        CheckConstraint(one_of("ocr_engine", OcrEngine)),
        CheckConstraint("mean_confidence BETWEEN 0 AND 1"),
        UniqueConstraint("document_id", "page_number"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int]
    image_path: Mapped[str | None] = mapped_column(Text)
    text_source: Mapped[str] = mapped_column(Text)
    ocr_engine: Mapped[str | None] = mapped_column(Text)
    page_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    # [{"text", "conf", "bbox": [x0, y0, x1, y1]}] with page fractions.
    tokens_json: Mapped[str | None] = mapped_column(Text)
    mean_confidence: Mapped[float | None] = mapped_column(REAL)


class ExtractionRun(Base):
    """One model call. Runs of earlier processing are kept; ``is_current`` marks those behind the
    document's present data, or the last failure.
    """

    __tablename__ = "extraction_runs"
    __table_args__ = (
        CheckConstraint(one_of("status", RunStatus)),
        CheckConstraint("is_current IN (0, 1)"),
        Index("ix_extraction_runs_doc", "document_id", "is_current"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    model_name: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    schema_version: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    status: Mapped[str] = mapped_column(Text)
    raw_response: Mapped[str | None] = mapped_column(Text)
    parsed_json: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None]
    is_current: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    created_at: Mapped[str] = mapped_column(Text)

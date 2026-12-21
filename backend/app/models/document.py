from sqlalchemy import REAL, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, one_of
from app.models.enums import DocStatus, DocType, DocTypeSource
from app.models.user import User


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(one_of("doc_type", DocType)),
        CheckConstraint(one_of("doc_type_source", DocTypeSource)),
        CheckConstraint("file_size_bytes > 0"),
        CheckConstraint("length(sha256) = 64"),
        CheckConstraint(one_of("status", DocStatus)),
        CheckConstraint("overall_confidence BETWEEN 0 AND 1"),
        UniqueConstraint("batch_id", "sha256"),
        Index("ix_documents_batch_status", "batch_id", "status"),
        Index("ix_documents_batch_type", "batch_id", "doc_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    doc_type: Mapped[str] = mapped_column(
        Text, default=DocType.UNKNOWN.value, server_default=DocType.UNKNOWN.value
    )
    doc_type_source: Mapped[str] = mapped_column(
        Text, default=DocTypeSource.AUTO.value, server_default=DocTypeSource.AUTO.value
    )
    original_filename: Mapped[str] = mapped_column(Text)
    stored_path: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    file_size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(Text)
    page_count: Mapped[int | None]
    status: Mapped[str] = mapped_column(
        Text, default=DocStatus.UPLOADED.value, server_default=DocStatus.UPLOADED.value
    )
    overall_confidence: Mapped[float | None] = mapped_column(REAL)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    timings_json: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[str] = mapped_column(Text)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[str | None] = mapped_column(Text)
    # Increases with every change to the document or its data, for optimistic locking.
    version: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    # See app.services.review_notes.
    issues_json: Mapped[str | None] = mapped_column(Text)

    uploader: Mapped[User] = relationship(lazy="joined", innerjoin=True, foreign_keys=[uploaded_by])

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, one_of
from app.models.enums import BatchStatus
from app.models.user import User
from app.pipelines.types import DateOrder


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (
        CheckConstraint("length(currency) = 3"),
        CheckConstraint(one_of("status", BatchStatus)),
        CheckConstraint("period_start IS NULL OR period_end IS NULL OR period_start <= period_end"),
        CheckConstraint(one_of("date_order", DateOrder)),
        Index("ix_batches_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text)
    period_start: Mapped[str | None] = mapped_column(Text)
    period_end: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, default=BatchStatus.OPEN.value, server_default=BatchStatus.OPEN.value
    )
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[str] = mapped_column(Text)
    closed_at: Mapped[str | None] = mapped_column(Text)
    # How to read 03/04/2026. Unset sends such dates to review.
    date_order: Mapped[str | None] = mapped_column(Text)
    # Increases whenever an invoice, receipt, transaction or document status changes. Matching
    # results worked out from an older version are out of date.
    data_version: Mapped[int] = mapped_column(default=0, server_default=text("0"))

    creator: Mapped[User] = relationship(lazy="joined", innerjoin=True)

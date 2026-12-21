from sqlalchemy import CheckConstraint, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, one_of
from app.pipelines.types import AmountStyle


class ColumnMappingProfile(Base):
    __tablename__ = "column_mapping_profiles"
    __table_args__ = (CheckConstraint(one_of("amount_style", AmountStyle)),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    header_signature: Mapped[str] = mapped_column(Text)
    # {"txn_date": "Date", ..., "negative_is_debit": true}
    mapping_json: Mapped[str] = mapped_column(Text)
    date_format: Mapped[str | None] = mapped_column(Text)
    amount_style: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[str] = mapped_column(Text)

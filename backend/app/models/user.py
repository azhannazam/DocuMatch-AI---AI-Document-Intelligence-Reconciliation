from sqlalchemy import CheckConstraint, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, one_of
from app.models.enums import Role


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(one_of("role", Role)),
        CheckConstraint("is_active IN (0, 1)"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(Text(collation="NOCASE"), unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    is_active: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    created_at: Mapped[str] = mapped_column(Text)
    last_login_at: Mapped[str | None] = mapped_column(Text)

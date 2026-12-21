from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ColumnMappingProfile


def for_signature(session: Session, signature: str) -> ColumnMappingProfile | None:
    """The newest profile for files with these headers."""
    query = select(ColumnMappingProfile).where(ColumnMappingProfile.header_signature == signature)
    return session.scalar(query.order_by(ColumnMappingProfile.id.desc()).limit(1))


def name_is_taken(session: Session, name: str) -> bool:
    query = select(ColumnMappingProfile.id).where(
        func.lower(ColumnMappingProfile.name) == func.lower(name)
    )
    return session.scalar(query.limit(1)) is not None

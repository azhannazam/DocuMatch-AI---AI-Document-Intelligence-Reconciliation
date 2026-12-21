from dataclasses import dataclass
from typing import Any, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

RowT = TypeVar("RowT")


@dataclass(frozen=True, slots=True)
class PageRequest:
    page: int = 1
    page_size: int = 50


def fetch_page(
    session: Session, query: Select[tuple[RowT]], paging: PageRequest
) -> tuple[list[RowT], int]:
    """One page of an ordered query, and the number of rows over all pages."""
    ids: Select[Any] = query.order_by(None)
    total = session.scalar(select(func.count()).select_from(ids.subquery())) or 0
    offset = (paging.page - 1) * paging.page_size
    return list(session.scalars(query.limit(paging.page_size).offset(offset))), total

"""Queries for many ids at once, in chunks that stay below SQLite's variable limit."""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Select
from sqlalchemy.orm import Session

_CHUNK = 500


def chunks(ids: Iterable[int]) -> Iterable[list[int]]:
    wanted = sorted(set(ids))
    for start in range(0, len(wanted), _CHUNK):
        yield wanted[start : start + _CHUNK]


def fetch(session: Session, query: Select[Any], key: Any, ids: Iterable[int]) -> list[Any]:
    """Rows whose ``key`` is one of ``ids``, in chunks that stay below SQLite's variable limit."""
    found: list[Any] = []
    for part in chunks(ids):
        found += list(session.scalars(query.where(key.in_(part))))
    return found

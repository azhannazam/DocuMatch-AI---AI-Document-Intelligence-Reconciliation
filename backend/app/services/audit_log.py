"""Reading the audit log: filtered lists, the values the filters accept, and the chain check."""

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.models import ActorType, AuditEntry
from app.repositories import audit as repository
from app.repositories.audit import AuditFilter
from app.repositories.paging import PageRequest, fetch_page
from app.schemas.audit import AuditEntryOut, AuditVocabulary, ChainCheck
from app.schemas.common import Page
from app.services.audit import Action, EntityType, verify_chain
from app.services.exception_views import users_by_id
from app.timeutil import format_utc, utc_now

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})")
_MILLISECOND = timedelta(milliseconds=1)


def parse_moment(text: str) -> date | datetime:
    """A filter bound: a UTC day ``YYYY-MM-DD``, or an ISO-8601 instant with its time zone
    (``2026-01-15T16:00:00.000Z``, ``2026-01-16T00:00:00+08:00``). A time without a zone is
    refused: it would mean a different moment on the server than for the person asking.
    """
    try:
        value: date | datetime | None = None
        if _DAY.fullmatch(text):
            value = date.fromisoformat(text)
        elif _INSTANT.fullmatch(text):
            value = datetime.fromisoformat(text)
        if value is not None:
            # A moment at the very edge of the calendar has no UTC equivalent or no day after it.
            lower_bound(value)
            upper_bound(value)
            return value
    except (ValueError, OverflowError):
        pass
    raise ValueError(
        "Use a date YYYY-MM-DD or a date and time with its time zone, "
        "such as 2026-01-15T16:00:00Z or 2026-01-16T00:00:00+08:00"
    )


def _stored(moment: datetime) -> str:
    """In the stored format, so that text comparison works. Entries are stored to the
    millisecond, so a bound between two milliseconds is moved up to the next one.
    """
    moment = moment.astimezone(UTC)
    extra = moment.microsecond % 1000
    if extra:
        moment += timedelta(microseconds=1000 - extra)
    return format_utc(moment)


def lower_bound(value: date | datetime) -> str:
    """Inclusive: the first moment of a UTC day, or the instant itself."""
    if isinstance(value, datetime):
        return _stored(value)
    return format_utc(datetime.combine(value, time(), UTC))


def upper_bound(value: date | datetime) -> str:
    """Exclusive, as the repository compares: the first moment after a UTC day, or the first
    stored moment after the instant, so that the instant itself is included.
    """
    if isinstance(value, datetime):
        moment = value.astimezone(UTC)
        whole = moment.replace(microsecond=moment.microsecond // 1000 * 1000)
        return format_utc(whole + _MILLISECOND)
    return lower_bound(value + timedelta(days=1))


def _object(text: str | None) -> dict[str, Any] | None:
    """A stored JSON object. A changed entry that no longer parses is still shown, as text."""
    if text is None:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return {"unreadable": text}
    return value if isinstance(value, dict) else {"value": value}


def entry_outs(session: Session, entries: Sequence[AuditEntry]) -> list[AuditEntryOut]:
    users = users_by_id(session, [entry.actor_user_id for entry in entries])
    names = repository.batch_names(
        session, {entry.batch_id for entry in entries if entry.batch_id is not None}
    )
    return [
        AuditEntryOut(
            id=entry.id,
            occurred_at=entry.occurred_at,
            actor_type=ActorType(entry.actor_type),
            actor=users.get(entry.actor_user_id) if entry.actor_user_id else None,
            action=entry.action,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            batch_id=entry.batch_id,
            batch_name=names.get(entry.batch_id) if entry.batch_id is not None else None,
            before=_object(entry.before_json),
            after=_object(entry.after_json),
            metadata=_object(entry.metadata_json),
            entry_hash=entry.entry_hash,
            prev_hash=entry.prev_hash,
        )
        for entry in entries
    ]


def batch_entries(session: Session, batch_id: int) -> list[AuditEntryOut]:
    """Everything recorded about a batch, oldest first, for its export."""
    query = repository.query(AuditFilter(batch_id=batch_id), newest_first=False)
    return entry_outs(session, list(session.scalars(query)))


class AuditLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_entries(self, wanted: AuditFilter, paging: PageRequest) -> Page[AuditEntryOut]:
        with self._db.read() as session:
            entries, total = fetch_page(session, repository.query(wanted), paging)
            items = entry_outs(session, entries)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    @staticmethod
    def vocabulary() -> AuditVocabulary:
        return AuditVocabulary(
            actions=sorted(action.value for action in Action),
            entity_types=sorted(kind.value for kind in EntityType),
        )

    def verify(self) -> ChainCheck:
        """Reads the whole log in one snapshot, so entries added meanwhile cannot confuse it."""
        with self._db.read() as session:
            status = verify_chain(session)
        return ChainCheck(
            valid=status.valid,
            entries=status.entries,
            total_entries=status.total_entries,
            head_hash=status.head_hash,
            first_invalid_id=status.first_invalid_id,
            checked_at=utc_now(),
        )

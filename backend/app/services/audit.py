"""Append-only, hash-chained audit log (specification 9.11)."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app.logging_config import request_id_var
from app.models import ActorType, AuditEntry
from app.repositories import audit as repository
from app.timeutil import utc_now

GENESIS_HASH = "0" * 64

JsonObject = Mapping[str, Any]


class Action(StrEnum):
    USER_LOGIN = "USER_LOGIN"
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    BATCH_CREATED = "BATCH_CREATED"
    BATCH_UPDATED = "BATCH_UPDATED"
    BATCH_CLOSED = "BATCH_CLOSED"
    BATCH_REOPENED = "BATCH_REOPENED"
    BATCH_DELETED = "BATCH_DELETED"
    DOCUMENT_UPLOADED = "DOCUMENT_UPLOADED"
    DOCUMENT_DELETED = "DOCUMENT_DELETED"
    DOCUMENT_REPROCESSED = "DOCUMENT_REPROCESSED"
    DOCUMENT_TYPE_CHANGED = "DOCUMENT_TYPE_CHANGED"
    DOCUMENT_ENTERED_BY_HAND = "DOCUMENT_ENTERED_BY_HAND"
    DOCUMENT_VERIFIED = "DOCUMENT_VERIFIED"
    PROCESSING_CANCELLED = "PROCESSING_CANCELLED"
    EXTRACTION_COMPLETED = "EXTRACTION_COMPLETED"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    FIELD_CORRECTED = "FIELD_CORRECTED"
    MAPPING_CONFIRMED = "MAPPING_CONFIRMED"
    SETTINGS_CHANGED = "SETTINGS_CHANGED"
    MATCHING_RUN_STARTED = "MATCHING_RUN_STARTED"
    MATCHING_RUN_COMPLETED = "MATCHING_RUN_COMPLETED"
    VALIDATION_RUN_STARTED = "VALIDATION_RUN_STARTED"
    VALIDATION_RUN_COMPLETED = "VALIDATION_RUN_COMPLETED"
    # What the model read in bank descriptions, and its explanation of a suggestion.
    DESCRIPTIONS_READ = "DESCRIPTIONS_READ"
    MATCH_EXPLAINED = "MATCH_EXPLAINED"
    MATCH_CREATED = "MATCH_CREATED"
    MATCH_APPROVED = "MATCH_APPROVED"
    MATCH_REJECTED = "MATCH_REJECTED"
    MATCH_REMOVED = "MATCH_REMOVED"
    EXCEPTION_RAISED = "EXCEPTION_RAISED"
    EXCEPTION_APPROVED = "EXCEPTION_APPROVED"
    EXCEPTION_REJECTED = "EXCEPTION_REJECTED"
    EXCEPTION_RESOLVED = "EXCEPTION_RESOLVED"
    EXCEPTION_REOPENED = "EXCEPTION_REOPENED"
    EXPORT_REQUESTED = "EXPORT_REQUESTED"
    EXPORT_GENERATED = "EXPORT_GENERATED"
    EXPORT_FAILED = "EXPORT_FAILED"
    EVALUATION_RUN = "EVALUATION_RUN"


class EntityType(StrEnum):
    USER = "user"
    BATCH = "batch"
    DOCUMENT = "document"
    SETTINGS = "settings"
    JOB = "job"
    MATCHING_RUN = "matching_run"
    MATCH = "match_group"
    EXCEPTION = "exception"
    EXPORT = "export"
    EVAL_RUN = "eval_run"


@dataclass(frozen=True, slots=True)
class Actor:
    type: ActorType
    user_id: int | None = None

    @classmethod
    def user(cls, user_id: int) -> "Actor":
        return cls(ActorType.USER, user_id)


SYSTEM = Actor(ActorType.SYSTEM)
AI = Actor(ActorType.AI)


@dataclass(frozen=True, slots=True)
class ChainStatus:
    valid: bool
    # Entries checked, up to and including the first invalid one.
    entries: int
    # Every entry in the log, and the newest one's hash (None when it is empty).
    total_entries: int = 0
    head_hash: str | None = None
    first_invalid_id: int | None = None


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _to_text(value: JsonObject | None) -> str | None:
    return None if value is None else _canonical_json(value)


def _hash(entry: AuditEntry) -> str:
    def parse(text: str | None) -> Any:
        return None if text is None else json.loads(text)

    payload = [
        entry.occurred_at,
        entry.actor_type,
        entry.actor_user_id,
        entry.action,
        entry.entity_type,
        entry.entity_id,
        entry.batch_id,
        parse(entry.before_json),
        parse(entry.after_json),
        parse(entry.metadata_json),
        entry.prev_hash,
    ]
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Entry:
    """An entry for ``record_many``. The arguments are those of ``record``."""

    actor: Actor
    action: Action
    entity_type: EntityType
    entity_id: int | None
    batch_id: int | None = None
    before: JsonObject | None = None
    after: JsonObject | None = None
    metadata: JsonObject | None = None


def record(
    session: Session,
    actor: Actor,
    action: Action,
    entity_type: EntityType,
    entity_id: int | None,
    *,
    batch_id: int | None = None,
    before: JsonObject | None = None,
    after: JsonObject | None = None,
    metadata: JsonObject | None = None,
) -> None:
    """Append an entry. ``session`` must come from ``Database.write`` and carry the business
    change, so that both commit together and no other writer can extend the same entry.
    """
    record_many(
        session, [Entry(actor, action, entity_type, entity_id, batch_id, before, after, metadata)]
    )


def record_many(session: Session, entries: Sequence[Entry]) -> None:
    """Append entries in this order. A matching run can raise thousands of exceptions at once."""
    if not entries:
        return
    request_id = request_id_var.get()
    now = utc_now()
    previous = repository.last_hash(session) or GENESIS_HASH
    rows = []
    for item in entries:
        context = {**({"request_id": request_id} if request_id else {}), **(item.metadata or {})}
        entry = AuditEntry(
            occurred_at=now,
            actor_type=item.actor.type.value,
            actor_user_id=item.actor.user_id,
            action=item.action.value,
            entity_type=item.entity_type.value,
            entity_id=item.entity_id,
            batch_id=item.batch_id,
            before_json=_to_text(item.before),
            after_json=_to_text(item.after),
            metadata_json=_to_text(context or None),
            prev_hash=previous,
        )
        entry.entry_hash = previous = _hash(entry)
        rows.append(entry)
    session.add_all(rows)
    session.flush()


def verify_chain(session: Session) -> ChainStatus:
    """Recompute every hash. Call inside one read transaction.

    Detects entries that were changed, inserted, reordered or removed from the middle. Removing
    the newest entries cannot be detected from the log alone: the result therefore also gives
    the number of entries and the newest entry's hash, which an administrator can note and
    compare with a later check.
    """
    total = repository.count(session)
    head = repository.last_hash(session)
    previous = GENESIS_HASH
    count = 0
    for entry in repository.iterate(session):
        count += 1
        if entry.prev_hash != previous or not _hash_matches(entry):
            return ChainStatus(
                valid=False,
                entries=count,
                total_entries=total,
                head_hash=head,
                first_invalid_id=entry.id,
            )
        previous = entry.entry_hash
    return ChainStatus(valid=True, entries=count, total_entries=total, head_hash=head)


def _hash_matches(entry: AuditEntry) -> bool:
    try:
        return _hash(entry) == entry.entry_hash
    except ValueError:  # Tampered JSON that no longer parses.
        return False

"""Append-only, hash-chained audit log (specification 9.11)."""

import hashlib
import json
from collections.abc import Mapping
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


class EntityType(StrEnum):
    USER = "user"
    BATCH = "batch"
    DOCUMENT = "document"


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
    entries: int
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


def record(
    session: Session,
    actor: Actor,
    action: Action,
    entity_type: EntityType,
    entity_id: int,
    *,
    batch_id: int | None = None,
    before: JsonObject | None = None,
    after: JsonObject | None = None,
    metadata: JsonObject | None = None,
) -> None:
    """Append an entry. ``session`` must come from ``Database.write`` and carry the business
    change, so that both commit together and no other writer can extend the same entry.
    """
    request_id = request_id_var.get()
    context = {**({"request_id": request_id} if request_id else {}), **(metadata or {})}
    entry = AuditEntry(
        occurred_at=utc_now(),
        actor_type=actor.type.value,
        actor_user_id=actor.user_id,
        action=action.value,
        entity_type=entity_type.value,
        entity_id=entity_id,
        batch_id=batch_id,
        before_json=_to_text(before),
        after_json=_to_text(after),
        metadata_json=_to_text(context or None),
        prev_hash=repository.last_hash(session) or GENESIS_HASH,
    )
    entry.entry_hash = _hash(entry)
    session.add(entry)
    session.flush()


def verify_chain(session: Session) -> ChainStatus:
    """Recompute every hash.

    Detects entries that were changed, inserted, reordered or removed from the middle. Removing
    the newest entries cannot be detected from the log alone; that needs a copy of the last hash
    kept elsewhere.
    """
    previous = GENESIS_HASH
    count = 0
    for entry in repository.iterate(session):
        count += 1
        if entry.prev_hash != previous or not _hash_matches(entry):
            return ChainStatus(valid=False, entries=count, first_invalid_id=entry.id)
        previous = entry.entry_hash
    return ChainStatus(valid=True, entries=count)


def _hash_matches(entry: AuditEntry) -> bool:
    try:
        return _hash(entry) == entry.entry_hash
    except ValueError:  # Tampered JSON that no longer parses.
        return False

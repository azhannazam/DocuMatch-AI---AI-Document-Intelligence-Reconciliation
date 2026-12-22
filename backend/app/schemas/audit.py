from typing import Any

from pydantic import BaseModel

from app.models.enums import ActorType
from app.schemas.common import UserRef


class AuditEntryOut(BaseModel):
    id: int
    occurred_at: str
    actor_type: ActorType
    actor: UserRef | None
    action: str
    entity_type: str
    entity_id: int | None
    batch_id: int | None
    # Null also when the batch has been deleted.
    batch_name: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    metadata: dict[str, Any] | None
    entry_hash: str
    prev_hash: str


class AuditVocabulary(BaseModel):
    """Every value that the filters accept."""

    actions: list[str]
    entity_types: list[str]


class ChainCheck(BaseModel):
    """The chain check cannot see whether the newest entries were removed: an administrator
    compares ``total_entries`` and ``head_hash`` with values noted earlier to find that out.
    """

    valid: bool
    # Entries checked, up to and including the first invalid one.
    entries: int
    # Every entry in the log.
    total_entries: int
    # The newest entry's hash; null when the log is empty.
    head_hash: str | None
    first_invalid_id: int | None
    checked_at: str

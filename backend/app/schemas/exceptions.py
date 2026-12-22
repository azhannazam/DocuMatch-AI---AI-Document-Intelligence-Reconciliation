from pydantic import BaseModel

from app.engines.types import Severity
from app.models.enums import ExceptionStatus
from app.schemas.common import UserRef


class ExceptionRow(BaseModel):
    id: int
    batch_id: int
    exception_type: str
    rule_code: str
    severity: Severity
    message: str
    entity_type: str
    entity_id: int
    related_entity_type: str | None
    related_entity_id: int | None
    # The document to open for the subject, when there is one.
    document_id: int | None
    status: ExceptionStatus
    resolution_note: str | None
    resolved_by: UserRef | None
    resolved_at: str | None
    created_at: str

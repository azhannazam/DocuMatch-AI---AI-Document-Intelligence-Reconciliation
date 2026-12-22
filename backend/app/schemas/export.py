from pydantic import BaseModel

from app.models.enums import ExportFormat, ExportStatus
from app.schemas.common import RequestModel, UserRef


class ExportCreate(RequestModel):
    format: ExportFormat


class ExportOut(BaseModel):
    id: int
    batch_id: int
    format: ExportFormat
    status: ExportStatus
    created_by: UserRef
    created_at: str
    finished_at: str | None
    error_message: str | None
    file_size_bytes: int | None

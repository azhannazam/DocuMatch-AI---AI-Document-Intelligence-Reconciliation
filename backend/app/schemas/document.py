from pydantic import BaseModel

from app.models.enums import DocStatus, DocType, DocTypeSource
from app.schemas.common import UserRef


class DocumentOut(BaseModel):
    id: int
    batch_id: int
    doc_type: DocType
    doc_type_source: DocTypeSource
    original_filename: str
    mime_type: str
    file_size_bytes: int
    page_count: int | None
    status: DocStatus
    error_code: str | None
    error_message: str | None
    uploaded_by: UserRef
    uploaded_at: str


class AcceptedFile(BaseModel):
    document_id: int
    filename: str
    status: DocStatus
    job_id: int | None


class RejectedFile(BaseModel):
    filename: str
    code: str
    message: str


class UploadResult(BaseModel):
    accepted: list[AcceptedFile]
    rejected: list[RejectedFile]

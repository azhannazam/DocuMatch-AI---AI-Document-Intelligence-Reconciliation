from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import Paging, ReviewerUser, RowId, Search, Services, ViewerUser
from app.models import DocStatus, DocType
from app.schemas.common import Page
from app.schemas.document import (
    Corrections,
    DocumentDetail,
    DocumentOut,
    TechnicalDetail,
    TransactionOut,
    TypeChange,
    UploadResult,
    VersionedRequest,
)
from app.schemas.mapping import MappingConfirm, MappingOut
from app.services.documents import AUTO, DocumentFile
from app.services.upload_receiver import receive_upload

router = APIRouter(tags=["documents"])

PageNumber = Annotated[int, Path(ge=1, le=100_000)]

# The route reads the body itself, so its format has to be described by hand.
_UPLOAD_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["files"],
                    "properties": {
                        "files": {
                            "type": "array",
                            "items": {"type": "string", "format": "binary"},
                        },
                        "doc_type": {
                            "type": "string",
                            "default": AUTO,
                            "enum": [AUTO, *(t.value for t in DocType if t != DocType.UNKNOWN)],
                        },
                    },
                }
            }
        },
    }
}

# Uploaded files are opened from the application's own origin and must not run script there.
# Chrome refuses to show a PDF inside a CSP sandbox, so PDFs get the same policy without it.
_FILE_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


@router.post("/batches/{batch_id}/documents", status_code=202, openapi_extra=_UPLOAD_BODY)
async def upload_documents(
    request: Request, services: Services, current: ReviewerUser, batch_id: RowId
) -> UploadResult:
    await run_in_threadpool(services.documents.require_uploadable, batch_id)
    async with receive_upload(
        request.stream(),
        request.headers.get("content-type", ""),
        services.files,
        max_file_bytes=services.settings.max_upload_bytes,
        max_files=services.settings.max_files_per_batch,
    ) as form:
        return await run_in_threadpool(services.documents.ingest, current.actor, batch_id, form)


@router.get("/batches/{batch_id}/documents")
def list_documents(
    services: Services,
    _: ViewerUser,
    batch_id: RowId,
    paging: Paging,
    q: Search,
    doc_type: DocType | None = None,
    status: DocStatus | None = None,
) -> Page[DocumentOut]:
    return services.documents.list_documents(batch_id, paging, doc_type, status, q)


@router.get("/documents/{document_id}")
def get_document(services: Services, _: ViewerUser, document_id: RowId) -> DocumentDetail:
    return services.documents.get_document(document_id)


@router.patch("/documents/{document_id}")
def change_document_type(
    services: Services, current: ReviewerUser, document_id: RowId, body: TypeChange
) -> DocumentDetail:
    return services.reviews.change_type(current.actor, document_id, body)


@router.patch("/documents/{document_id}/fields")
def correct_fields(
    services: Services, current: ReviewerUser, document_id: RowId, body: Corrections
) -> DocumentDetail:
    return services.reviews.correct(current.actor, document_id, body)


@router.post("/documents/{document_id}/verify")
def verify_document(
    services: Services, current: ReviewerUser, document_id: RowId, body: VersionedRequest
) -> DocumentDetail:
    return services.reviews.verify(current.actor, document_id, body.version)


@router.post("/documents/{document_id}/manual")
def enter_by_hand(
    services: Services, current: ReviewerUser, document_id: RowId, body: TypeChange
) -> DocumentDetail:
    return services.reviews.enter_by_hand(current.actor, document_id, body)


@router.post("/documents/{document_id}/reprocess")
def reprocess_document(
    services: Services, current: ReviewerUser, document_id: RowId, body: VersionedRequest
) -> DocumentDetail:
    return services.reviews.reprocess(current.actor, document_id, body.version)


@router.get("/documents/{document_id}/technical")
def get_technical_detail(services: Services, _: ViewerUser, document_id: RowId) -> TechnicalDetail:
    return services.documents.get_technical(document_id)


@router.get("/documents/{document_id}/transactions")
def list_document_transactions(
    services: Services, _: ViewerUser, document_id: RowId, paging: Paging
) -> Page[TransactionOut]:
    return services.records.document_transactions(document_id, paging)


@router.get("/documents/{document_id}/pages/{page_number}/image", response_class=FileResponse)
def get_page_image(
    services: Services, _: ViewerUser, document_id: RowId, page_number: PageNumber
) -> FileResponse:
    return FileResponse(
        services.documents.get_page_image(document_id, page_number), media_type="image/png"
    )


@router.get("/documents/{document_id}/mapping")
def get_mapping(
    services: Services,
    _: ViewerUser,
    document_id: RowId,
    sheet: Annotated[str | None, Query(max_length=200)] = None,
) -> MappingOut:
    return services.mappings.get_mapping(document_id, sheet)


@router.put("/documents/{document_id}/mapping")
def confirm_mapping(
    services: Services, current: ReviewerUser, document_id: RowId, body: MappingConfirm
) -> DocumentDetail:
    services.mappings.confirm_mapping(current.actor, document_id, body)
    return services.documents.get_document(document_id)


@router.get("/documents/{document_id}/file", response_class=FileResponse)
def download_document(
    services: Services, _: ViewerUser, document_id: RowId, download: bool = False
) -> FileResponse:
    file = services.documents.get_file(document_id)
    policy = _FILE_POLICY
    if file.mime_type != "application/pdf":
        policy += "; sandbox"
    return FileResponse(
        file.path,
        headers={
            # Set as a header because media_type would add a charset to CSV, which is unknown.
            "Content-Type": file.mime_type,
            "Content-Disposition": _content_disposition(file, force_download=download),
            "Content-Security-Policy": policy,
        },
    )


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(services: Services, current: ReviewerUser, document_id: RowId) -> None:
    services.documents.delete_document(current.actor, document_id)


def _content_disposition(file: DocumentFile, *, force_download: bool) -> str:
    """RFC 6266: an ASCII name for old clients and the real one in RFC 5987 encoding."""
    kind = "inline" if file.can_display_inline and not force_download else "attachment"
    fallback = "".join(
        char if " " <= char <= "~" and char not in '"\\%' else "_" for char in file.filename
    )
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(file.filename, safe='')}"

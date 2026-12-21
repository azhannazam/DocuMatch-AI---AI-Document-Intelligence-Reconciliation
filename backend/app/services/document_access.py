"""Loading a document and checking that it may be changed."""

from collections.abc import Collection

from sqlalchemy.orm import Session

from app.errors import ApiError, ErrorCode, not_found
from app.models import DocStatus, Document
from app.repositories import documents as repository
from app.services.batches import get_or_404 as get_batch
from app.services.batches import require_not_closed

EDITABLE = frozenset({DocStatus.EXTRACTED, DocStatus.NEEDS_REVIEW, DocStatus.VERIFIED})

_REFUSALS = {
    DocStatus.UPLOADED: "This document has not been processed yet.",
    DocStatus.QUEUED: "This document is waiting to be processed.",
    DocStatus.OCR_RUNNING: "This document is being processed. Wait until that has finished.",
    DocStatus.EXTRACTING: "This document is being processed. Wait until that has finished.",
    DocStatus.MAPPING_REQUIRED: "Match the columns of this file first.",
    DocStatus.FAILED: "Processing of this document failed. Process it again first.",
    DocStatus.VERIFIED: "This document is already verified.",
}


def get_or_404(session: Session, document_id: int) -> Document:
    document = repository.get(session, document_id)
    if document is None:
        raise not_found("Document")
    return document


def get_for_change(
    session: Session, document_id: int, version: int, allowed: Collection[DocStatus]
) -> Document:
    """The document, if its batch is open, nobody changed it since ``version`` and its status
    permits the change.
    """
    document = get_or_404(session, document_id)
    require_not_closed(get_batch(session, document.batch_id))
    if document.version != version:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION,
            "This document has changed since you opened it, by someone else or by processing. "
            "Reload it and try again.",
        )
    status = DocStatus(document.status)
    if status not in allowed:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION,
            _REFUSALS.get(status, "This is not possible in the document's present state."),
        )
    return document

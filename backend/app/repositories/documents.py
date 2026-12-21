from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DocStatus, DocType, Document
from app.repositories.paging import PageRequest, fetch_page


def get(session: Session, document_id: int) -> Document | None:
    return session.get(Document, document_id)


def find_by_hash(session: Session, batch_id: int, sha256: str) -> Document | None:
    return session.scalar(
        select(Document).where(Document.batch_id == batch_id, Document.sha256 == sha256)
    )


def count_in_batch(session: Session, batch_id: int) -> int:
    return session.scalar(select(func.count()).where(Document.batch_id == batch_id)) or 0


def ids_in_batch(session: Session, batch_id: int) -> list[int]:
    return list(session.scalars(select(Document.id).where(Document.batch_id == batch_id)))


def list_page(
    session: Session,
    batch_id: int,
    paging: PageRequest,
    doc_type: DocType | None,
    status: DocStatus | None,
    filename_contains: str,
) -> tuple[list[Document], int]:
    query = select(Document).where(Document.batch_id == batch_id).order_by(Document.id.desc())
    if doc_type is not None:
        query = query.where(Document.doc_type == doc_type)
    if status is not None:
        query = query.where(Document.status == status)
    if filename_contains:
        query = query.where(
            Document.original_filename.icontains(filename_contains, autoescape=True)
        )
    return fetch_page(session, query, paging)


def counts_by_type_and_status(
    session: Session, batch_id: int
) -> list[tuple[DocType, DocStatus, int]]:
    query = (
        select(Document.doc_type, Document.status, func.count())
        .where(Document.batch_id == batch_id)
        .group_by(Document.doc_type, Document.status)
    )
    return [
        (DocType(doc_type), DocStatus(status), count)
        for doc_type, status, count in session.execute(query)
    ]

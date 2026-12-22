"""What has to happen, in the same transaction, when the data of a batch changes.

What a person decided is protected: a document with a record in an approved match cannot be
changed in ways that matter for matching. What the system decided is removed and worked out again.
"""

from collections.abc import Collection

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.engines.types import MatchStatus, SubjectType
from app.errors import ApiError, ErrorCode
from app.models import BankTransaction, Batch, BatchStatus, Document
from app.repositories import records as repository
from app.schemas.settings import MatchingSettings
from app.services import findings, match_records, statuses
from app.services import settings as settings_service
from app.services.audit import Actor
from app.services.events import Change, EventHub
from app.services.facts import Ids
from app.services.match_records import groups_with_records, records_of_documents

SYSTEM_MADE = (MatchStatus.SUGGESTED, MatchStatus.AUTO_MATCHED)
EVERY_STATUS = tuple(MatchStatus)

UNMATCH_FIRST = (
    "A record of this document is in an approved match. Unmatch it first on the reconciliation "
    "page, then try again."
)


def mark_changed(session: Session, batch_id: int) -> None:
    """Matching results of the batch are out of date from now on."""
    session.execute(
        update(Batch).where(Batch.id == batch_id).values(data_version=Batch.data_version + 1)
    )
    for item in list(session.identity_map.values()):
        if isinstance(item, Batch) and item.id == batch_id:
            session.expire(item, ["data_version"])


def require_not_approved(session: Session, document: Document) -> None:
    if match_records.has_approved_records(session, document.batch_id, [document.id]):
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, UNMATCH_FIRST)


def require_lines_not_approved(session: Session, batch_id: int, line_ids: Collection[int]) -> None:
    if line_ids and groups_with_records(
        session, batch_id, [MatchStatus.APPROVED], transactions=line_ids
    ):
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION,
            "This transaction is in an approved match. Unmatch it first on the reconciliation "
            "page, then try again.",
        )


def delete_document_records(
    session: Session, batch_id: int, document_ids: Collection[int], actor: Actor, reason: str
) -> None:
    """Delete the business data of documents, with their matches and exceptions."""
    subjects = records_of_documents(document_ids)
    _forget(session, batch_id, actor, reason, **subjects)
    findings.forget(
        session,
        batch_id,
        findings.document_subjects(document_ids, with_documents=False),
        reason,
        actor,
    )
    _untwin(session, subjects["transactions"])
    repository.delete_records(session, list(document_ids))


def forget_document(
    session: Session, batch_id: int, document_id: int, actor: Actor, reason: str
) -> None:
    """For a document that is deleted: also the exceptions about the document itself."""
    delete_document_records(session, batch_id, [document_id], actor, reason)
    findings.forget(session, batch_id, {SubjectType.DOCUMENT: [document_id]}, reason, actor)


def delete_lines(
    session: Session, batch_id: int, line_ids: Collection[int], actor: Actor, reason: str
) -> None:
    _forget(session, batch_id, actor, reason, transactions=line_ids)
    findings.forget(session, batch_id, {SubjectType.BANK_TRANSACTION: line_ids}, reason, actor)
    _untwin(session, line_ids)
    repository.delete_transactions(session, list(line_ids))


def _forget(
    session: Session,
    batch_id: int,
    actor: Actor,
    reason: str,
    *,
    invoices: Ids = (),
    receipts: Ids = (),
    transactions: Ids = (),
) -> None:
    groups = groups_with_records(
        session,
        batch_id,
        EVERY_STATUS,
        invoices=invoices,
        receipts=receipts,
        transactions=transactions,
    )
    findings.forget(
        session, batch_id, {SubjectType.MATCH_GROUP: [group.id for group in groups]}, reason, actor
    )
    match_records.remove_groups(session, groups, actor, reason)


def _untwin(session: Session, line_ids: Ids) -> None:
    """The twin link has no ON DELETE action, and a changed line may no longer be a twin."""
    session.flush()
    session.execute(
        update(BankTransaction)
        .where(
            or_(
                BankTransaction.cross_source_twin_id.in_(line_ids),
                BankTransaction.id.in_(line_ids),
            ),
            BankTransaction.cross_source_twin_id.is_not(None),
        )
        .values(cross_source_twin_id=None)
        .execution_options(synchronize_session=False)
    )
    for item in list(session.identity_map.values()):
        if isinstance(item, BankTransaction):
            session.expire(item, ["cross_source_twin_id"])


def records_changed(
    session: Session,
    batch_id: int,
    actor: Actor,
    *,
    invoices: Collection[int] = (),
    receipts: Collection[int] = (),
    transactions: Collection[int] = (),
) -> None:
    """Values that matter for matching changed: the system's matches of these records go.

    Call with autoflush off when an amount may have gone down: what the transactions hold is
    released before the new amount is written, since a transaction never holds more than its amount.
    """
    if transactions:
        # Before anything is written. ``settle`` works it out again; approved matches were
        # refused by the caller.
        statuses.release(session, transactions)
    groups = groups_with_records(
        session,
        batch_id,
        SYSTEM_MADE,
        invoices=invoices,
        receipts=receipts,
        transactions=transactions,
    )
    match_records.remove_groups(
        session, groups, actor, "A value of a record in this match was corrected."
    )
    if transactions:
        _untwin(session, transactions)


def needs_review_again(session: Session, document: Document, actor: Actor) -> None:
    """An automatic match needs checked documents."""
    groups = groups_with_records(
        session,
        document.batch_id,
        [MatchStatus.AUTO_MATCHED],
        **records_of_documents([document.id]),
    )
    match_records.remove_groups(
        session, groups, actor, "A document of this match has to be reviewed again."
    )


def settle(
    session: Session, events: EventHub | None, batch_id: int, document_ids: Collection[int] = ()
) -> None:
    """Call last, after data changed. Marks the results out of date, derives the statuses again
    and checks the batch: completely after a person's change, only the given documents for
    processing, which must stay quick.
    """
    mark_changed(session, batch_id)
    batch = session.get_one(Batch, batch_id)
    statuses.recompute_statuses(session, batch_id, settings_service.load(session))
    if document_ids:
        findings.validate_documents(session, batch, document_ids)
    else:
        findings.validate_batch(session, batch)
    if events is not None:
        events.announce(session, Change(batch_id))


def settings_changed(session: Session, events: EventHub, settings: MatchingSettings) -> None:
    """Results of open batches were worked out with other settings."""
    query = select(Batch.id).where(Batch.status != BatchStatus.CLOSED).order_by(Batch.id)
    for batch_id in session.scalars(query):
        mark_changed(session, batch_id)
        statuses.recompute_statuses(session, batch_id, settings)
        events.announce(session, Change(batch_id))

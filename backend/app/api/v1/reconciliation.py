"""Matching, matches and exceptions of a batch."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import (
    Paging,
    ReviewerUser,
    RowId,
    Search,
    Services,
    ViewerUser,
    amount_query,
)
from app.engines.types import MatchStatus, Severity
from app.models.enums import ExceptionStatus
from app.schemas.common import Page
from app.schemas.exceptions import ExceptionRow
from app.schemas.job import JobOut
from app.schemas.matching import (
    BatchSummary,
    CandidateOut,
    Decided,
    ExceptionDecision,
    ExceptionDetail,
    ManualMatch,
    MatchDetail,
    MatchOut,
    OptionalNote,
    RequiredNote,
)
from app.services.exception_service import ExceptionFilter
from app.services.matches import MatchFilter

router = APIRouter(tags=["reconciliation"])

Score = Annotated[float | None, Query(ge=0, le=100)]
Amount = Annotated[str | None, Query(max_length=20)]


@router.get("/batches/{batch_id}/summary")
def get_summary(services: Services, _: ViewerUser, batch_id: RowId) -> BatchSummary:
    return services.summary.summary(batch_id)


@router.post("/batches/{batch_id}/matching-runs", status_code=202)
def run_matching(services: Services, current: ReviewerUser, batch_id: RowId) -> JobOut:
    return services.matching.start_matching(current.actor, batch_id)


@router.post("/batches/{batch_id}/validation-runs", status_code=202)
def run_validation(services: Services, current: ReviewerUser, batch_id: RowId) -> JobOut:
    return services.matching.start_validation(current.actor, batch_id)


# --- Matches ---


@router.get("/batches/{batch_id}/matches")
def list_matches(
    services: Services,
    _: ViewerUser,
    batch_id: RowId,
    paging: Paging,
    q: Search,
    status: Annotated[list[MatchStatus] | None, Query()] = None,
    amount_min: Amount = None,
    amount_max: Amount = None,
    date_from: date | None = None,
    date_to: date | None = None,
    score_min: Score = None,
    score_max: Score = None,
) -> Page[MatchOut]:
    wanted = MatchFilter(
        statuses=list(status or ()),
        search=q,
        amount_min=amount_query("amount_min", amount_min),
        amount_max=amount_query("amount_max", amount_max),
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
        score_min=score_min,
        score_max=score_max,
    )
    return services.matches.list_matches(batch_id, paging, wanted)


@router.post("/batches/{batch_id}/matches", status_code=201)
def create_match(
    services: Services, current: ReviewerUser, batch_id: RowId, body: ManualMatch
) -> MatchOut:
    return services.matches.create(current.actor, batch_id, body)


@router.get("/batches/{batch_id}/candidates")
def list_candidates(
    services: Services, _: ViewerUser, batch_id: RowId, invoice_id: Annotated[int, Query(ge=1)]
) -> list[CandidateOut]:
    return services.matches.candidates(batch_id, invoice_id)


@router.get("/matches/{match_id}")
def get_match(services: Services, _: ViewerUser, match_id: RowId) -> MatchDetail:
    return services.matches.get_match(match_id)


@router.post("/matches/{match_id}/approve")
def approve_match(
    services: Services, current: ReviewerUser, match_id: RowId, body: OptionalNote | None = None
) -> MatchOut:
    return services.matches.approve(current.actor, match_id, body.note if body else None)


@router.post("/matches/{match_id}/reject")
def reject_match(
    services: Services, current: ReviewerUser, match_id: RowId, body: RequiredNote
) -> MatchOut:
    return services.matches.reject(current.actor, match_id, body.note)


@router.delete("/matches/{match_id}", status_code=204)
def unmatch(
    services: Services,
    current: ReviewerUser,
    match_id: RowId,
    status: Annotated[MatchStatus, Query(description="The status the reviewer saw.")],
) -> None:
    """Rejects an automatic match, undoes an approved one, or takes a rejection back. The status
    the reviewer saw is required, so that a repeated or late request cannot do the opposite.
    """
    services.matches.unmatch(current.actor, match_id, status)


# --- Exceptions ---


@router.get("/batches/{batch_id}/exceptions")
def list_exceptions(
    services: Services,
    _: ViewerUser,
    batch_id: RowId,
    paging: Paging,
    q: Search,
    type: Annotated[list[str] | None, Query(max_length=50)] = None,  # noqa: A002 - the API's name
    severity: Annotated[list[Severity] | None, Query()] = None,
    status: Annotated[list[ExceptionStatus] | None, Query()] = None,
) -> Page[ExceptionRow]:
    wanted = ExceptionFilter(
        types=list(type or ()),
        severities=list(severity or ()),
        statuses=list(status or ()),
        search=q,
    )
    return services.exceptions.list_exceptions(batch_id, paging, wanted)


@router.post("/batches/{batch_id}/exceptions/decide")
def decide_exceptions(
    services: Services, current: ReviewerUser, batch_id: RowId, body: ExceptionDecision
) -> Decided:
    decided = services.exceptions.decide(
        current.actor, batch_id, body.ids, body.decision, body.note
    )
    return Decided(decided=decided)


@router.get("/exceptions/{exception_id}")
def get_exception(services: Services, _: ViewerUser, exception_id: RowId) -> ExceptionDetail:
    return services.exceptions.get_exception(exception_id)


@router.post("/exceptions/{exception_id}/approve")
def approve_exception(
    services: Services, current: ReviewerUser, exception_id: RowId, body: RequiredNote
) -> ExceptionDetail:
    return services.exceptions.approve(current.actor, exception_id, body.note)


@router.post("/exceptions/{exception_id}/reject")
def reject_exception(
    services: Services, current: ReviewerUser, exception_id: RowId, body: RequiredNote
) -> ExceptionDetail:
    return services.exceptions.reject(current.actor, exception_id, body.note)


@router.post("/exceptions/{exception_id}/reopen")
def reopen_exception(
    services: Services, current: ReviewerUser, exception_id: RowId, body: RequiredNote
) -> ExceptionDetail:
    return services.exceptions.reopen(current.actor, exception_id, body.note)

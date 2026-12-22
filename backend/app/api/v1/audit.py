"""The audit log: list with filters, the values the filters accept, and the chain check."""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AfterValidator

from app.api.deps import AdminUser, Paging, Services, ViewerUser
from app.models import ActorType
from app.repositories.audit import AuditFilter
from app.schemas.audit import AuditEntryOut, AuditVocabulary, ChainCheck
from app.schemas.common import Page
from app.services.audit import Action, EntityType
from app.services.audit_log import lower_bound, parse_moment, upper_bound

router = APIRouter(prefix="/audit", tags=["audit"])

OptionalId = Annotated[int | None, Query(ge=1, le=2**63 - 1)]


def _checked(text: str | None) -> str | None:
    if text is not None:
        parse_moment(text)
    return text


# A UTC day, or an instant with its time zone (see ``parse_moment``); inclusive.
Moment = Annotated[
    str | None,
    Query(description="YYYY-MM-DD (a UTC day) or an ISO-8601 instant with its time zone"),
    AfterValidator(_checked),
]


@router.get("")
def list_entries(
    services: Services,
    _: ViewerUser,
    paging: Paging,
    batch_id: OptionalId = None,
    entity_type: EntityType | None = None,
    entity_id: OptionalId = None,
    actor_type: ActorType | None = None,
    actor_user_id: OptionalId = None,
    action: Action | None = None,
    occurred_from: Moment = None,
    occurred_to: Moment = None,
) -> Page[AuditEntryOut]:
    """Newest first."""
    wanted = AuditFilter(
        batch_id=batch_id,
        entity_type=entity_type.value if entity_type else None,
        entity_id=entity_id,
        actor_type=actor_type.value if actor_type else None,
        actor_user_id=actor_user_id,
        action=action.value if action else None,
        occurred_from=lower_bound(parse_moment(occurred_from)) if occurred_from else None,
        occurred_to=upper_bound(parse_moment(occurred_to)) if occurred_to else None,
    )
    return services.audit.list_entries(wanted, paging)


@router.get("/actions")
def list_vocabulary(services: Services, _: ViewerUser) -> AuditVocabulary:
    return services.audit.vocabulary()


@router.get("/verify")
def verify_chain(services: Services, _: AdminUser) -> ChainCheck:
    return services.audit.verify()

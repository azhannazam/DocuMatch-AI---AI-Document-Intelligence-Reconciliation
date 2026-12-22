"""Request dependencies: services, the current user, role checks and shared parameters."""

import re
from collections.abc import Callable
from datetime import date
from typing import Annotated, cast

from fastapi import Depends, Path, Query, Request
from fastapi.responses import Response

from app.container import Container
from app.errors import ApiError, ErrorCode, ErrorDetail
from app.middleware import SESSION_COOKIE_STATE
from app.models import ReconciliationStatus, Role
from app.repositories.paging import PageRequest
from app.repositories.records import RecordFilter
from app.services.users import CurrentUser

SESSION_COOKIE = "dm_session"
_MAX_SQLITE_INTEGER = 2**63 - 1
_MAX_PAGE = 1_000_000


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


Services = Annotated[Container, Depends(get_container)]


def set_session_cookie(request: Request, container: Container, token: str) -> None:
    """Send the cookie with this response, whatever kind of response it turns out to be."""
    # Not marked Secure: the LAN deployment is plain HTTP (specification 12.1).
    response = Response()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(container.sessions.idle_seconds),
        httponly=True,
        samesite="lax",
    )
    setattr(request.state, SESSION_COOKIE_STATE, response.headers["set-cookie"])


def clear_session_cookie(request: Request) -> None:
    response = Response()
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax")
    setattr(request.state, SESSION_COOKIE_STATE, response.headers["set-cookie"])


def _authenticate(request: Request, container: Services) -> CurrentUser:
    current = container.users.authenticate(request.cookies.get(SESSION_COOKIE))
    if current.renewed_token is not None:
        set_session_cookie(request, container, current.renewed_token)
    return current


Authenticated = Annotated[CurrentUser, Depends(_authenticate)]


def _require(*roles: Role) -> Callable[[CurrentUser], CurrentUser]:
    def check(current: Authenticated) -> CurrentUser:
        if current.user.role not in roles:
            raise ApiError(ErrorCode.FORBIDDEN, "You do not have permission to do this.")
        return current

    return check


ViewerUser = Annotated[CurrentUser, Depends(_require(*Role))]
ReviewerUser = Annotated[CurrentUser, Depends(_require(Role.REVIEWER, Role.ADMIN))]
AdminUser = Annotated[CurrentUser, Depends(_require(Role.ADMIN))]


def _paging(
    page: Annotated[int, Query(ge=1, le=_MAX_PAGE)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> PageRequest:
    return PageRequest(page, page_size)


def _search(q: Annotated[str, Query(max_length=200)] = "") -> str:
    return q.strip()


Paging = Annotated[PageRequest, Depends(_paging)]
Search = Annotated[str, Depends(_search)]
RowId = Annotated[int, Path(ge=1, le=_MAX_SQLITE_INTEGER)]


_AMOUNT = re.compile(r"-?\d{1,12}(\.\d{1,2})?")


def amount_query(name: str, text: str | None) -> int | None:
    """``"12.50"`` in minor units."""
    if text is None or not text.strip():
        return None
    value = text.strip()
    if not _AMOUNT.fullmatch(value):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Some fields are not valid.",
            [ErrorDetail(name, 'write an amount like "12.50"')],
        )
    whole, _, cents = value.lstrip("-").partition(".")
    minor = int(whole) * 100 + int(cents.ljust(2, "0") or 0)
    return -minor if value.startswith("-") else minor


def _record_filter(
    q: Search,
    reconciliation_status: Annotated[list[ReconciliationStatus] | None, Query()] = None,
    amount_min: Annotated[str | None, Query(max_length=20)] = None,
    amount_max: Annotated[str | None, Query(max_length=20)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> RecordFilter:
    return RecordFilter(
        search=q,
        statuses=[status.value for status in reconciliation_status or ()],
        amount_min=amount_query("amount_min", amount_min),
        amount_max=amount_query("amount_max", amount_max),
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
    )


Records = Annotated[RecordFilter, Depends(_record_filter)]

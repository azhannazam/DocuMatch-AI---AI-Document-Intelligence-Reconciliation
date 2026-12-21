"""Request dependencies: services, the current user, role checks and shared parameters."""

from collections.abc import Callable
from typing import Annotated, cast

from fastapi import Depends, Path, Query, Request
from fastapi.responses import Response

from app.container import Container
from app.errors import ApiError, ErrorCode
from app.middleware import SESSION_COOKIE_STATE
from app.models import Role
from app.repositories.paging import PageRequest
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

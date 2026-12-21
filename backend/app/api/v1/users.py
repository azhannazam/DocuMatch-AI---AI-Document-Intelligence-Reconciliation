from fastapi import APIRouter, Request

from app.api.deps import AdminUser, Paging, RowId, Services, set_session_cookie
from app.schemas.common import Page
from app.schemas.user import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
def list_users(services: Services, _: AdminUser, paging: Paging) -> Page[UserOut]:
    return services.users.list_users(paging)


@router.post("", status_code=201)
def create_user(services: Services, current: AdminUser, body: UserCreate) -> UserOut:
    return services.users.create_user(current.actor, body)


@router.patch("/{user_id}")
def update_user(
    request: Request, services: Services, current: AdminUser, user_id: RowId, body: UserUpdate
) -> UserOut:
    updated = services.users.update_user(current.actor, user_id, body)
    if user_id == current.user.id:
        set_session_cookie(request, services, updated.token)
    return updated.user

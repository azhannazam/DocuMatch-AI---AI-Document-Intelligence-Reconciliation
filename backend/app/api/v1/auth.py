from fastapi import APIRouter, Request

from app.api.deps import Services, ViewerUser, clear_session_cookie, set_session_cookie
from app.schemas.user import LoginRequest, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def log_in(request: Request, services: Services, body: LoginRequest) -> UserOut:
    login = services.users.log_in(body)
    set_session_cookie(request, services, login.token)
    return login.user


@router.post("/logout", status_code=204)
def log_out(request: Request, _: ViewerUser) -> None:
    clear_session_cookie(request)


@router.get("/me")
def me(current: ViewerUser) -> UserOut:
    return current.user

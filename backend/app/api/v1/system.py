from fastapi import APIRouter, Request, Response

from app.api.deps import Services, set_session_cookie
from app.schemas.system import Health
from app.schemas.user import AdminSetup, SetupStatus, UserOut

router = APIRouter(tags=["system"])


@router.get("/health", responses={503: {"model": Health}})
def health(services: Services, response: Response) -> Health:
    result = services.health.check()
    if result.status == "error":
        response.status_code = 503
    return result


@router.get("/setup/status")
def setup_status(services: Services) -> SetupStatus:
    return SetupStatus(needs_setup=services.users.needs_setup())


@router.post("/setup/admin", status_code=201)
def set_up_admin(request: Request, services: Services, body: AdminSetup) -> UserOut:
    login = services.users.set_up_admin(body)
    set_session_cookie(request, services, login.token)
    return login.user

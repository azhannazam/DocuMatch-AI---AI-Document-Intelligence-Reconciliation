from fastapi import APIRouter

from app.api.deps import AdminUser, Services
from app.schemas.settings import MatchingSettings, SettingsUpdate

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
def get_settings(services: Services, _: AdminUser) -> MatchingSettings:
    return services.settings_service.get()


@router.put("")
def update_settings(
    services: Services, current: AdminUser, body: SettingsUpdate
) -> MatchingSettings:
    return services.settings_service.update(current.actor, body)

from fastapi import APIRouter, HTTPException, Request

from app.config import SettingsError
from app.routers.dependencies import SettingsDep
from app.routers.updater import require_local_update_origin
from app.schemas import SettingsPatch, SettingsView

router = APIRouter(prefix="/settings")


@router.get("")
def get_settings(settings: SettingsDep) -> SettingsView:
    return settings.read().public_view()


@router.put("")
def update_settings(payload: SettingsPatch, request: Request, settings: SettingsDep) -> SettingsView:
    if payload.model_fields_set & {
        "github_update_repo", "auto_update_check", "auto_update_download", "github_token", "outbound_proxy",
    }:
        require_local_update_origin(request)
    try:
        return settings.update(payload).public_view()
    except SettingsError as error:
        raise HTTPException(422, detail=str(error)) from None

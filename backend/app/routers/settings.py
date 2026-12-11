from fastapi import APIRouter, HTTPException

from app.config import SettingsError
from app.routers.dependencies import Repo, SettingsDep
from app.schemas import SettingsPatch, SettingsView

router = APIRouter(prefix="/settings")


@router.get("")
def get_settings(settings: SettingsDep) -> SettingsView:
    return settings.read().public_view()


@router.put("")
def update_settings(payload: SettingsPatch, settings: SettingsDep, repository: Repo) -> SettingsView:
    try:
        updated = settings.update(payload)
    except SettingsError as error:
        raise HTTPException(422, detail=str(error)) from None
    if payload.model_fields_set & {"audit_default_expanded", "output_language"}:
        repository.archives.invalidate()
    return updated.public_view()

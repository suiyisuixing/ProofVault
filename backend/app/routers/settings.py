from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import SettingsError
from app.routers.dependencies import Repo, SettingsDep
from app.routers.updater import require_local_update_origin
from app.schemas import SettingsPatch, SettingsView

router = APIRouter(prefix="/settings")


@router.get("", dependencies=[Depends(require_local_update_origin)])
def get_settings(settings: SettingsDep) -> SettingsView:
    return settings.read().public_view()


@router.put("")
def update_settings(payload: SettingsPatch, request: Request, settings: SettingsDep, repository: Repo) -> SettingsView:
    if payload.model_fields_set & {
        "github_update_repo", "auto_update_check", "auto_update_download", "github_token", "outbound_proxy",
        "local_llm_base_url", "local_llm_model", "local_llm_api_key",
        "obsidian_enabled", "obsidian_vault_path", "obsidian_subfolder",
    }:
        require_local_update_origin(request)
    try:
        updated = settings.update(payload)
    except SettingsError as error:
        raise HTTPException(422, detail=str(error)) from None
    if payload.model_fields_set & {"audit_default_expanded", "output_language"}:
        repository.archives.invalidate()
    return updated.public_view()

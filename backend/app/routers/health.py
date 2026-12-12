import os

from fastapi import APIRouter, Request, Response

from app.routers.dependencies import Repo, SettingsDep
from app.schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model_exclude_none=True)
def health(repository: Repo, settings: SettingsDep, request: Request, response: Response) -> HealthResponse:
    if launch_id := os.environ.get("PROOFVAULT_LAUNCH_ID"):
        response.headers["X-ProofVault-Launch-ID"] = launch_id
    project_count, schedule_count = repository.health_counts()
    config = settings.read()
    return HealthResponse(
        version=request.app.version,
        offline=True if request.app.state.offline else None,
        build_id=request.app.state.build_id,
        release_channel="trial" if request.app.state.updater.release_channel == "trial" else None,
        db_projects_count=project_count,
        active_schedules_count=schedule_count,
        llm_configured=config.llm_configured,
        github_token_configured=bool(config.github_token),
    )

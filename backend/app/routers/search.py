from fastapi import APIRouter, Request

from app.routers.dependencies import SettingsDep
from app.search.models import LiveSearchRequest, LiveSearchResponse


router = APIRouter(prefix="/search")


@router.post("/live")
def live_search(payload: LiveSearchRequest, request: Request, settings: SettingsDep) -> LiveSearchResponse:
    return request.app.state.live_search.search(payload, settings.read())

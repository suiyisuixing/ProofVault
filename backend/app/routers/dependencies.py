import re
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.config import SettingsStore
from app.db.repository import Repository


DEV_ORIGIN = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\]):(?:5173|5178|8788)")


async def require_local_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        if request.headers.get("sec-fetch-site") != "cross-site":
            return
    elif origin == f"{request.url.scheme}://{request.url.netloc}" or DEV_ORIGIN.fullmatch(origin):
        return
    raise HTTPException(403, detail="仅允许本地 ProofVault 界面访问")


def get_repository(request: Request) -> Repository:
    return request.app.state.repository


def get_settings_store(request: Request) -> SettingsStore:
    return request.app.state.settings_store


Repo = Annotated[Repository, Depends(get_repository)]
SettingsDep = Annotated[SettingsStore, Depends(get_settings_store)]

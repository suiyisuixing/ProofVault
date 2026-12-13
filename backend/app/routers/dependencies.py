import re
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.config import SettingsStore
from app.db.repository import Repository


DEV_ORIGIN = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\]):(?:5173|5178|8788)")


async def require_local_origin(request: Request) -> None:
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, detail="仅允许本地 ProofVault 界面访问")
    origin = request.headers.get("origin")
    if origin is None or origin == f"{request.url.scheme}://{request.url.netloc}" or DEV_ORIGIN.fullmatch(origin):
        return
    raise HTTPException(403, detail="仅允许本地 ProofVault 界面访问")


def valid_secret(request: Request, header: str, expected: str | None) -> bool:
    values = request.headers.getlist(header)
    return bool(expected and len(values) == 1 and values[0].isascii() and compare_digest(values[0], expected))


async def require_write_session(request: Request) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if not valid_secret(request, "X-ProofVault-Session", request.app.state.write_token):
        raise HTTPException(403, detail="写入会话无效。请从 ProofVault 应用或启动脚本重新打开。")


def get_repository(request: Request) -> Repository:
    return request.app.state.repository


def get_settings_store(request: Request) -> SettingsStore:
    return request.app.state.settings_store


Repo = Annotated[Repository, Depends(get_repository)]
SettingsDep = Annotated[SettingsStore, Depends(get_settings_store)]

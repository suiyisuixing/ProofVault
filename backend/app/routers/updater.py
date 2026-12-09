from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request

from app.updater.models import CheckUpdate, InstallResult, UpdateError, UpdaterStatus
from app.updater.service import Updater

router = APIRouter(prefix="/updater")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def require_local_update_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is None and request.headers.get("sec-fetch-site") != "cross-site":
        return
    if origin:
        try:
            parts = urlsplit(origin)
            if (parts.scheme in {"http", "https"} and parts.hostname in LOCAL_HOSTS
                    and "@" not in parts.netloc and not parts.path and not parts.query and not parts.fragment):
                return
        except ValueError:
            pass
    raise HTTPException(403, detail="更新操作仅允许来自本地 ProofVault 界面")


def service(request: Request) -> Updater:
    return request.app.state.updater


@router.get("/status")
def status(request: Request) -> UpdaterStatus:
    return service(request).read()


@router.post("/check", dependencies=[Depends(require_local_update_origin)])
def check(request: Request, payload: CheckUpdate | None = None) -> UpdaterStatus:
    try:
        return service(request).check(payload.repo if payload else "")
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None


@router.post("/download", dependencies=[Depends(require_local_update_origin)])
def download(request: Request) -> UpdaterStatus:
    try:
        return service(request).download()
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None


@router.post("/install", dependencies=[Depends(require_local_update_origin)])
def install(request: Request) -> InstallResult:
    try:
        return service(request).install()
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None

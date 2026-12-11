from fastapi import APIRouter, HTTPException, Request

from app.updater.models import CheckUpdate, InstallResult, UpdateError, UpdaterStatus
from app.updater.service import Updater

router = APIRouter(prefix="/updater")


def service(request: Request) -> Updater:
    return request.app.state.updater


@router.get("/status", response_model_exclude_none=True)
def status(request: Request) -> UpdaterStatus:
    return service(request).read()


@router.post("/check", response_model_exclude_none=True)
def check(request: Request, payload: CheckUpdate | None = None) -> UpdaterStatus:
    try:
        return service(request).check(payload.repo if payload else "")
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None


@router.post("/download", response_model_exclude_none=True)
def download(request: Request) -> UpdaterStatus:
    try:
        return service(request).download()
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None


@router.post("/install")
def install(request: Request) -> InstallResult:
    try:
        return service(request).install()
    except UpdateError as error:
        raise HTTPException(error.status, detail=str(error)) from None

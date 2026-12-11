from fastapi import APIRouter, HTTPException

from app.obsidian.service import ObsidianStatus, SyncRequest, SyncResult
from app.routers.dependencies import Repo

router = APIRouter(prefix="/obsidian")


@router.get("/status")
def obsidian_status(repository: Repo) -> ObsidianStatus:
    return repository.obsidian.status()


@router.post("/sync")
def sync_obsidian(repository: Repo, payload: SyncRequest | None = None) -> SyncResult:
    try:
        return repository.obsidian.sync(payload or SyncRequest())
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from None
    except (OSError, RuntimeError):
        raise HTTPException(422, detail="无法写入 Obsidian 知识库，请检查目录与权限") from None

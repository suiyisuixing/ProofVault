from fastapi import APIRouter, HTTPException

from app.archives.models import DailyDetail, DailyIndex
from app.local_time import validate_day
from app.routers.dependencies import Repo
from app.schemas import ContentSection

router = APIRouter(prefix="/archives/daily")


def requested_day(value: str) -> str:
    try:
        return validate_day(value)
    except ValueError:
        raise HTTPException(422, detail="日期须为有效的 YYYY-MM-DD") from None


@router.get("")
def list_daily(repository: Repo) -> DailyIndex:
    return repository.archives.list()


@router.get("/{date}")
def read_daily(date: str, repository: Repo, section: ContentSection = "all") -> DailyDetail:
    detail = repository.archives.get(requested_day(date), section)
    if detail is None:
        raise HTTPException(404, detail="当日归档不存在")
    return detail

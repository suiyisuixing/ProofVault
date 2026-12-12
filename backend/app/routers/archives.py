from fastapi import APIRouter, HTTPException, Query

from app.archives.models import DailyDetail, DailyIndex
from app.archives.service import ArchiveScope
from app.local_time import validate_day
from app.routers.dependencies import Repo
from app.schemas import DEFAULT_SECTIONS, ConcreteSection, ContentSection, RegionScope

router = APIRouter(prefix="/archives/daily")


def requested_day(value: str) -> str:
    try:
        return validate_day(value)
    except ValueError:
        raise HTTPException(422, detail="日期须为有效的 YYYY-MM-DD") from None


def requested_sections(sections: str | None) -> tuple[ConcreteSection, ...] | None:
    if sections is None:
        return None
    selected = {value.strip() for value in sections.split(",") if value.strip()}
    if selected.difference(DEFAULT_SECTIONS):
        raise HTTPException(422, detail="归档板块筛选无效")
    return tuple(key for key in DEFAULT_SECTIONS if key in selected)


@router.get("")
def list_daily(repository: Repo, section: ContentSection = "all",
               region: RegionScope = "all", sections: str | None = None,
               early_research: bool = Query(False, alias="earlyResearch"),
               software_only: bool = Query(False, alias="softwareOnly")) -> DailyIndex:
    return repository.archives.list(ArchiveScope(section, region, requested_sections(sections),
                                                early_research=early_research, software_only=software_only))


@router.get("/{date}")
def read_daily(date: str, repository: Repo, section: ContentSection = "all",
               region: RegionScope = "all", sections: str | None = None,
               early_research: bool = Query(False, alias="earlyResearch"),
               software_only: bool = Query(False, alias="softwareOnly")) -> DailyDetail:
    allowed = requested_sections(sections)
    try:
        detail = repository.archives.get(requested_day(date), section, region=region, sections=allowed,
                                         strict=True, early_research=early_research, software_only=software_only)
    except OSError:
        raise HTTPException(503, detail="每日归档暂时无法读写，请检查存储后重试") from None
    if detail is None:
        raise HTTPException(404, detail="当日归档不存在")
    return detail

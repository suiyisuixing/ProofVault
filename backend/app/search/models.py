from typing import Literal

from pydantic import Field, field_validator

from app.analytics.noise_filter import NoiseCategory
from app.provenance_gate import normalize_text
from app.schemas import ConcreteSection, ContentSection, Region, RegionScope, WireModel


class LiveSearchRequest(WireModel):
    query: str = Field(min_length=1, max_length=240)
    region: RegionScope = "all"
    section: ContentSection = "all"
    limit: int = Field(default=30, ge=5, le=60)
    force_refresh: bool = False
    early_research: bool = False

    @field_validator("query")
    @classmethod
    def clean_query(cls, value: str) -> str:
        normalized = normalize_text(value)
        if not normalized or any(ord(char) < 32 for char in normalized):
            raise ValueError("请输入非空搜索词")
        return normalized


class SearchItem(WireModel):
    id: str
    origin: Literal["local_vault", "live_web"] = "live_web"
    in_vault_project_id: str = ""
    section: ConcreteSection
    region: Region
    source_name: str
    title: str
    url: str
    extra_urls: list[str] = Field(default_factory=list)
    snippet: str = ""
    highlights: list[str] = Field(default_factory=list)
    published_at: str = ""
    research_category: NoiseCategory = "unreviewed"


class LiveSearchResponse(WireModel):
    query: str
    expanded_queries: list[str]
    duration_ms: int
    local_matches_count: int
    web_matches_count: int
    sources_queried: list[str]
    items: list[SearchItem]

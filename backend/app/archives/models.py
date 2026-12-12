from typing import Literal

from pydantic import Field
from app.analytics.award_state import Vitality
from app.analytics.noise_filter import NoiseCategory
from app.analytics.software_track import SoftwareTrack

from app.audit.models import RunSummary
from app.schemas import ConcreteSection, MetricItem, OutputLanguage, Region, SourceEvidence, WireModel


class DailyArticleLink(WireModel):
    label: str
    url: str
    domain: str = ""


class DailyArticleCard(WireModel):
    id: str
    section: ConcreteSection | None
    section_label: str
    region: Region
    region_label: str
    title: str
    primary_url: str
    paragraphs: list[str]
    highlights: list[str]
    metric_highlight_refs: dict[str, int] = Field(default_factory=dict)
    sources: list[SourceEvidence] = Field(default_factory=list)
    metrics: list[MetricItem] = Field(default_factory=list)
    unverified_metrics: list[MetricItem] = Field(default_factory=list)
    editorial_origin: Literal["public_source", "model_summary"] | None = None
    links: list[DailyArticleLink]
    updated_badge: str = ""
    timestamp: str = ""
    research_category: NoiseCategory = "unreviewed"
    software_track: SoftwareTrack = "unknown"
    award_headline: str = ""
    award_date: str = ""
    event_date: str = ""
    first_captured_at: str = ""
    latest_activity_at: str = ""
    latest_commit_at: str = ""
    latest_release_at: str = ""
    commits_30d: int | None = Field(default=None, alias="commits30d")
    active_weeks_90d: int | None = Field(default=None, alias="activeWeeks90d")
    activity_observed_at: str = ""
    activity_limits: list[str] = Field(default_factory=list)
    vitality: Vitality = "no_public_repo_found"


class DailySummary(WireModel):
    date: str
    run_count: int
    project_count: int
    cn_count: int
    global_count: int
    last_run_at: str
    md_path: str
    size_bytes: int
    project_ids: list[str]


class DailyIndex(WireModel):
    archive_dir: str
    items: list[DailySummary]


class DailyDetail(WireModel):
    watched_project_ids: list[str] = Field(default_factory=list)
    date: str
    md_path: str
    updated_at: str
    project_count: int
    run_count: int
    markdown: str
    project_ids: list[str]
    articles: list[DailyArticleCard]
    runs: list[RunSummary]
    archive_language: OutputLanguage = Field(default="zh", exclude=True)
    archive_sections: list[ConcreteSection] = Field(default_factory=list, exclude=True)

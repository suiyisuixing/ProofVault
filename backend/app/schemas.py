from pathlib import Path
from typing import Annotated, Literal, TypeAlias
from urllib.parse import parse_qsl, urlunsplit

from croniter import croniter
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer
from pydantic.alias_generators import to_camel

from app.analytics.award_state import Vitality
from app.analytics.software_track import SoftwareTrack
from app.local_endpoints import DEFAULT_LOCAL_MODEL, DEFAULT_LOCAL_URL, local_endpoint
from app.local_time import validate_day
from app.research_feed_config import MAX_RESEARCH_FEEDS
from app.updater.repo import DEFAULT_GITHUB_UPDATE_REPO, normalize_update_repo
from app.version import current_version

Region: TypeAlias = Literal["cn", "global"]
RegionScope: TypeAlias = Literal["all", "cn", "global"]
AiProviderMode: TypeAlias = Literal[
    "deepseek_primary", "google_primary", "deepseek_only", "google_only", "local_only", "local_primary", "rules_only"
]
OutputLanguage: TypeAlias = Literal["zh", "en", "original"]
ConcreteSection: TypeAlias = Literal["papers", "awards", "github"]
ContentSection: TypeAlias = Literal["all", "papers", "awards", "github"]
DEFAULT_SECTIONS: tuple[ConcreteSection, ...] = ("papers", "awards", "github")
DEFAULT_UPDATE_MAX_ITEMS = 18
MAX_UPDATE_ITEMS = 40
UpdateSize: TypeAlias = Annotated[int, Field(ge=1, le=MAX_UPDATE_ITEMS)]
CollectionMode: TypeAlias = Literal["radar", "topic", "target"]
ProjectSort: TypeAlias = Literal["updated", "stars", "year"]
JobStatus: TypeAlias = Literal["running", "done", "failed"]
JobStage: TypeAlias = Literal["discover", "extract", "github_telemetry", "verify_persist"]
ExportFormat: TypeAlias = Literal["markdown", "csv", "json", "zip"]
AutoRefreshMinutes: TypeAlias = Literal[0, 15, 60, 360, 1440]

REGION_LABELS: dict[Region, str] = {
    "cn": "国内信源 · CN",
    "global": "海外信源 · Global",
}
ALL_TOPICS = "全部课题"

Rating: TypeAlias = Annotated[int, Field(ge=0, le=5)]
NetworkTimeout: TypeAlias = Annotated[int, Field(ge=1, le=120)]


class WireModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, extra="forbid", strict=True
    )


class AwardInfo(WireModel):
    short_event: str = ""
    event: str = ""
    track: str = ""
    tier: str = ""
    year: str = ""
    org: str = ""
    date: str = ""
    published_at: str = ""


class GithubTelemetry(WireModel):
    has_repo: bool = False
    repo: str = "暂未关联开源仓库"
    url: str = ""
    stars: int = Field(default=0, ge=0)
    stars_delta: str = ""
    forks: int = Field(default=0, ge=0)
    issues: int = Field(default=0, ge=0)
    license: str = ""
    stack: list[str] = Field(default_factory=list)
    last_commit: str = ""
    last_commit_iso: str = ""
    post_award_active: bool = False
    vitality_note: str = "暂未关联开源仓库"


class MetricEvidence(WireModel):
    status: Literal["matched", "insufficient_evidence"]
    reason: str
    origin: Literal["public_source", "legacy"]
    subject: str = ""
    metric: str = ""
    quote: str = ""
    anchor: str = ""
    condition: str = ""
    polarity: Literal["affirmative", "unknown"] = "unknown"
    checked_at: str = ""


class MetricItem(WireModel):
    label: str
    value: str
    ref_idx: int
    evidence: MetricEvidence | None = None

    @model_serializer(mode="wrap")
    def omit_empty_evidence(self, handler):
        data = handler(self)
        if self.evidence is None:
            data.pop("evidence", None)
        return data


class SourceEvidence(WireModel):
    title: str
    domain: str
    url: str
    http_code: int = Field(ge=100, le=599)
    status: str
    fetched_at: str
    quote: str
    snapshot_path: str
    raw_sha256: str = ""
    anchor: str = ""

    @model_serializer(mode="wrap")
    def omit_empty_anchors(self, handler, info):
        data = handler(self)
        if not self.raw_sha256:
            data.pop("rawSha256" if info.by_alias else "raw_sha256", None)
        if not self.anchor:
            data.pop("anchor", None)
        return data


class CurationInfo(WireModel):
    bookmarked: bool = False
    rating: Rating = 0
    notes: str = ""
    tags: list[str] = Field(default_factory=list)


class CurationPatch(WireModel):
    bookmarked: bool | None = None
    rating: Rating | None = None
    notes: str | None = None
    tags: list[str] | None = None


class PaperInfo(WireModel):
    arxiv_id: str
    version: str = Field(default="", pattern=r"^(?:v[1-9][0-9]*)?$")
    previous_version: str = ""
    is_updated: bool = False
    authors: list[str] = Field(default_factory=list)
    venue: str = ""
    published_at: str = ""
    updated_at: str = ""
    revision_note: str = ""
    pdf_url: str
    abs_url: str
    code_url: str = ""


class RepositoryCandidate(WireModel):
    url: str
    role: Literal["project", "dependency", "reference", "comparison", "unknown"]
    status: Literal["matched", "insufficient", "not_checked", "fetch_failed"]
    reason: str
    origin: Literal["public_source", "user", "legacy"] = "public_source"
    evidence_urls: list[str] = Field(default_factory=list)
    source_url: str = ""
    quote: str = ""
    anchor: str = ""
    checked_at: str = ""


class IntelligenceRecord(WireModel):
    id: str = Field(min_length=1)
    region: Region
    region_label: str = ""
    topic: str
    name: str = Field(min_length=1)
    subtitle: str = ""
    summary: str = ""
    summary_origin: Literal["public_source", "model_summary"] | None = None
    demo_url: str = ""
    video_url: str = ""
    award: AwardInfo = Field(default_factory=AwardInfo)
    github: GithubTelemetry = Field(default_factory=GithubTelemetry)
    metrics: list[MetricItem] = Field(default_factory=list)
    unverified_metrics: list[MetricItem] = Field(default_factory=list)
    sources: list[SourceEvidence]
    curation: CurationInfo = Field(default_factory=CurationInfo)
    created_at: str = ""
    updated_at: str = ""
    section: ConcreteSection | None = None
    output_language: OutputLanguage | None = None
    editorial_title: str = ""
    editorial_body: str = ""
    editorial_origin: Literal["public_source", "model_summary"] | None = None
    paper: PaperInfo | None = None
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
    software_track: SoftwareTrack = "unknown"
    verified_repository_url: str = ""
    repository_candidates: list[RepositoryCandidate] = Field(default_factory=list)


    @model_serializer(mode="wrap")
    def omit_empty_annotations(self, handler, info):
        data = handler(self)
        if not self.repository_candidates:
            data.pop("repositoryCandidates" if info.by_alias else "repository_candidates", None)
        if not self.unverified_metrics:
            data.pop("unverifiedMetrics" if info.by_alias else "unverified_metrics", None)
        if self.editorial_origin is None:
            data.pop("editorialOrigin" if info.by_alias else "editorial_origin", None)
        if self.summary_origin is None:
            data.pop("summaryOrigin" if info.by_alias else "summary_origin", None)
        return data

class RegionCounts(WireModel):
    all: int
    cn: int
    global_: int = Field(alias="global")


class ProjectsResponse(WireModel):
    items: list[IntelligenceRecord]
    total: int
    counts: RegionCounts
    topics: list[str]


class ManualProject(WireModel):
    url: str
    extra_urls: list[str] = Field(default_factory=list, max_length=12)
    region: Literal["auto", "cn", "global"] = "auto"
    topic: str = ""
    section: ConcreteSection | None = None


class DeletedResponse(WireModel):
    deleted: Literal[True] = True
    id: str


def safe_subfolder(value: str) -> str:
    parts = value.strip().split("/")
    if (len(parts) > 8 or len(value) > 240 or any(
            not part or part in {".", ".."} or any(c in part for c in "\\[]|#:%")
            or any(ord(c) < 32 for c in part) for part in parts)):
        raise ValueError("Obsidian 子目录须为安全的相对路径")
    return "/".join(parts)


class GenerationOptions(WireModel):
    auto_try_model_versions: bool = True
    deepseek_candidate_models: list[str] = Field(default_factory=lambda: [
        "deepseek-flash", "deepseek-v4-pro", "deepseek-reasoner",
    ], max_length=20)
    google_candidate_models: list[str] = Field(default_factory=lambda: [
        "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen", "gemini-3.1-pro",
        "gemini-4-neon", "gemini-4-carbon",
    ], max_length=20)
    local_llm_base_url: str = DEFAULT_LOCAL_URL
    local_llm_model: str = DEFAULT_LOCAL_MODEL
    default_region_scope: RegionScope = "all"
    default_update_max_items: UpdateSize = DEFAULT_UPDATE_MAX_ITEMS
    output_language: OutputLanguage = "zh"
    enabled_sections: list[ConcreteSection] = Field(default_factory=lambda: list(DEFAULT_SECTIONS), min_length=1, max_length=3)
    confirm_before_update: bool = True
    audit_default_expanded: bool = False
    obsidian_enabled: bool = False
    obsidian_vault_path: str = ""
    obsidian_subfolder: str = "ProofVault"
    research_feed_urls: list[str] | None = Field(default=None, max_length=MAX_RESEARCH_FEEDS)

    @field_validator("research_feed_urls")
    @classmethod
    def public_research_feeds(cls, urls: list[str] | None) -> list[str] | None:
        if urls is None:
            return None
        from app.fetching import validate_fetch_target

        canonical = []
        for raw in urls:
            url = raw.strip()
            if len(url) > 2000:
                raise ValueError("公开订阅地址过长")
            parsed = validate_fetch_target(url)
            if any(key.casefold() in {"token", "access_token", "api_key", "apikey", "password", "secret", "authorization"}
                   for key, _ in parse_qsl(parsed.query, max_num_fields=80)):
                raise ValueError("须填写无需认证的公开订阅地址")
            canonical.append(urlunsplit(parsed._replace(fragment="")))
        return list(dict.fromkeys(canonical))

    @field_validator("deepseek_candidate_models", "google_candidate_models")
    @classmethod
    def model_candidates(cls, models: list[str]) -> list[str]:
        values = [value.strip() for value in models]
        if any(not value or len(value) > 160 or any(ord(c) < 33 for c in value) for value in values):
            raise ValueError("候选模型名称无效")
        return list(dict.fromkeys(values))

    @field_validator("local_llm_base_url")
    @classmethod
    def local_base(cls, value: str) -> str:
        return local_endpoint(value) if value.strip() else ""

    @field_validator("local_llm_model")
    @classmethod
    def local_model(cls, value: str) -> str:
        model = value.strip()
        if len(model) > 200 or any(ord(c) < 32 for c in model):
            raise ValueError("本地模型名称无效")
        return model

    @field_validator("enabled_sections")
    @classmethod
    def unique_sections(cls, value: list[ConcreteSection]) -> list[ConcreteSection]:
        return list(dict.fromkeys(value))

    @field_validator("obsidian_vault_path")
    @classmethod
    def vault_path(cls, value: str) -> str:
        if value and (not Path(value).is_absolute() or any(ord(c) < 32 for c in value) or len(value) > 4096):
            raise ValueError("Obsidian 知识库须使用本地绝对路径")
        return value

    @field_validator("obsidian_subfolder")
    @classmethod
    def subfolder(cls, value: str) -> str:
        return safe_subfolder(value)


class SettingsPatch(GenerationOptions):
    github_token: str | None = None
    ai_provider_mode: AiProviderMode | None = None
    deepseek_base_url: str | None = None
    deepseek_model: str | None = None
    deepseek_api_key: str | None = None
    google_base_url: str | None = None
    google_model: str | None = None
    google_api_key: str | None = None
    outbound_proxy: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    enable_cn_sources: bool | None = None
    enable_global_sources: bool | None = None
    request_timeout_sec: NetworkTimeout | None = None
    github_leaderboard_auto_minutes: AutoRefreshMinutes | None = None
    github_update_repo: str = ""
    auto_update_check: bool = False
    auto_update_download: bool = False
    local_llm_api_key: str | None = None

    @field_validator("github_update_repo")
    @classmethod
    def update_repo(cls, value: str) -> str:
        return normalize_update_repo(value)

    @field_validator("github_leaderboard_auto_minutes", mode="before")
    @classmethod
    def require_integer_interval(cls, value):
        if value is not None and type(value) is not int:
            raise ValueError("自动刷新分钟数须为整数")
        return value
    @field_validator("github_token", "llm_api_key", "deepseek_api_key", "google_api_key", "local_llm_api_key")
    @classmethod
    def clean_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if value and (not value.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in value)):
            raise ValueError("密钥须为无空格的可打印 ASCII 字符")
        return value


class SettingsView(GenerationOptions):
    research_feed_defaults: list[str] = Field(default_factory=list)
    github_token_masked: str
    has_github_token: bool
    ai_provider_mode: AiProviderMode
    deepseek_base_url: str
    deepseek_model: str
    has_deepseek_api_key: bool
    deepseek_api_key_masked: str
    google_base_url: str
    google_model: str
    has_google_api_key: bool
    google_api_key_masked: str
    outbound_proxy: str
    llm_base_url: str
    llm_model: str
    has_llm_api_key: bool
    llm_api_key_masked: str
    enable_cn_sources: bool
    enable_global_sources: bool
    request_timeout_sec: NetworkTimeout
    github_leaderboard_auto_minutes: AutoRefreshMinutes = 0
    github_update_repo: str = DEFAULT_GITHUB_UPDATE_REPO
    auto_update_check: bool = False
    auto_update_download: bool = False
    local_llm_api_key_masked: str = ""
    has_local_llm_api_key: bool = False


class HealthResponse(WireModel):
    offline: Literal[True] | None = None
    release_channel: Literal["trial"] | None = None
    status: Literal["ok"] = "ok"
    version: str = Field(default_factory=current_version)
    build_id: str | None = None
    db_projects_count: int
    active_schedules_count: int
    llm_configured: bool
    github_token_configured: bool


def validate_cron(value: str) -> str:
    value = " ".join(value.split())
    if len(value.split()) != 5 or not croniter.is_valid(value, strict=True):
        raise ValueError("cronExpr 须为有效的五字段 Cron 表达式")
    return value


class ScheduleCreate(WireModel):
    name: str = Field(min_length=1)
    region: RegionScope
    topics: list[str] = Field(default_factory=list)
    cron_expr: str
    enabled: bool = True

    _check_cron = field_validator("cron_expr")(validate_cron)


class SchedulePatch(WireModel):
    name: str | None = Field(default=None, min_length=1)
    region: RegionScope | None = None
    topics: list[str] | None = None
    cron_expr: str | None = None
    enabled: bool | None = None

    @field_validator("cron_expr")
    @classmethod
    def check_cron(cls, value: str | None) -> str | None:
        return validate_cron(value) if value is not None else None


class ScheduleRule(ScheduleCreate):
    id: str
    last_run_at: str = ""
    last_success_at: str = ""
    next_run_at: str = ""


class SchedulesResponse(WireModel):
    items: list[ScheduleRule]


class CollectJobCreate(WireModel):
    mode: CollectionMode
    region: RegionScope = "all"
    query: str = ""
    max_items: UpdateSize = DEFAULT_UPDATE_MAX_ITEMS
    section: ContentSection = "all"
    sections: list[ConcreteSection] | None = Field(default=None, min_length=1, max_length=3)
    language: OutputLanguage | None = None


class JobIdResponse(WireModel):
    job_id: str


class CollectJob(JobIdResponse):
    status: JobStatus = "running"
    mode: CollectionMode
    region: RegionScope
    query: str
    created_at: str


class JobsResponse(WireModel):
    items: list[CollectJob]


class JobEvent(JobIdResponse):
    step: int = Field(ge=1, le=4)
    total_steps: Literal[4] = 4
    stage: JobStage
    status: JobStatus
    progress: int = Field(ge=0, le=100)
    message: str
    added_count: int = Field(default=0, ge=0)
    added_ids: list[str] = Field(default_factory=list)


class ExportRequest(WireModel):
    project_ids: list[str] = Field(default_factory=list)
    format: ExportFormat
    sections: list[ConcreteSection] | None = None
    dates: list[str] = Field(default_factory=list)
    group_by_date: bool = False
    include_audit_trail: bool = False
    section: ContentSection = "all"
    region: RegionScope = "all"
    early_research: bool = False
    software_only: bool = False

    @field_validator("dates")
    @classmethod
    def valid_dates(cls, days: list[str]) -> list[str]:
        return sorted({validate_day(day) for day in days}, reverse=True)


class ExportResponse(WireModel):
    filename: str
    mime_type: str
    content: str
    encoding: Literal["utf-8", "base64"] = "utf-8"


class LinkCheckItem(WireModel):
    url: str
    alive: bool
    http_code: int
    detail: str
    has_local_snapshot: bool


class LinkCheckResponse(WireModel):
    project_id: str
    checked_at: str
    alive_count: int
    dead_count: int
    results: list[LinkCheckItem]

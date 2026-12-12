from typing import Literal, TypeAlias

from pydantic import Field, field_validator, model_validator

from app.analytics.award_state import LEGACY_ACTIVITY_LIMIT, Vitality
from app.analytics.software_track import SoftwareTrack
from app.schemas import Region, WireModel

ResearchStatus: TypeAlias = Literal["confirmed", "provisional", "lead"]
AssociationKind: TypeAlias = Literal["repository", "demo"]
EvidenceKind: TypeAlias = Literal["notice", "attachment", "feed", "rendered", "repository", "demo"]


class ResearchEvidence(WireModel):
    url: str
    label: str
    kind: EvidenceKind
    sha256: str
    anchor: str = ""
    quote: str = ""
    mime_type: str
    fetched_at: str = ""
    http_status: int = 200


class Association(WireModel):
    url: str
    title: str
    kind: AssociationKind
    status: Literal["candidate", "verified"]
    reason: str


class Observation(WireModel):
    observed_at: str
    evidence_sha256: str
    stars: int | None = Field(default=None, ge=0)
    latest_commit_at: str = ""
    latest_release_at: str = ""
    commit_count_30d: int | None = Field(default=None, ge=0, alias="commitCount30d")
    active_weeks_90d: int | None = Field(default=None, ge=0, le=13, alias="activeWeeks90d")
    commit_week_latest_at: list[str] = Field(default_factory=list)
    recent_commit_evidence: list[str] = Field(default_factory=list)
    activity_limits: list[str] = Field(default_factory=list)
    license: str = ""


class InvestorSignals(WireModel):
    stars: int | None = None
    delta_24h: int | None = Field(default=None, alias="delta24h")
    delta_7d: int | None = Field(default=None, alias="delta7d")
    observation: Literal["none", "baseline", "history"] = "none"
    observed_at: str = ""
    latest_commit_at: str = ""
    latest_release_at: str = ""
    latest_activity_at: str = ""
    vitality: Vitality = "no_public_repo_found"
    license: str = ""
    license_review: Literal["unknown", "permissive", "copyleft", "restricted", "review"] = "unknown"
    evidence_count: int = 0
    commit_count_30d: int | None = Field(default=None, alias="commitCount30d")

    active_weeks_90d: int | None = Field(default=None, alias="activeWeeks90d")
    recent_commit_evidence: list[str] = Field(default_factory=list)
    activity_limits: list[str] = Field(default_factory=list)

    post_award_weeks_90d: int | None = Field(default=None, alias="postAwardWeeks90d")

    @model_validator(mode="after")
    def require_commit_coverage(self) -> "InvestorSignals":
        counts = (self.commit_count_30d, self.active_weeks_90d, self.post_award_weeks_90d)
        if not self.recent_commit_evidence and any(value is not None for value in counts):
            self.commit_count_30d = None
            self.active_weeks_90d = None
            self.post_award_weeks_90d = None
            if LEGACY_ACTIVITY_LIMIT not in self.activity_limits:
                self.activity_limits.append(LEGACY_ACTIVITY_LIMIT)
        return self

    @field_validator("vitality", mode="before")
    @classmethod
    def legacy_vitality(cls, value):
        if value in ("unverified", "recent", "post_award_active", "stale"):
            return "insufficient_evidence"
        return value


class ResearchItem(WireModel):
    id: str
    title: str
    region: Region
    status: ResearchStatus
    captured_at: str
    project_id: str = ""
    description: str = ""
    published_at: str = ""
    publisher: str = ""
    reported_competition_result: str = ""
    repository_latest_commit_at: str = ""
    award_date: str = ""
    software_track: SoftwareTrack = "unknown"
    event: str = ""
    edition: str = ""
    track: str = ""
    tier: str = ""
    institution: str = ""
    people: list[str] = Field(default_factory=list)
    evidence: list[ResearchEvidence] = Field(default_factory=list)
    associations: list[Association] = Field(default_factory=list)
    signals: InvestorSignals = Field(default_factory=InvestorSignals)
    enriched_at: str = ""


class FeedSourceState(WireModel):
    url: str
    final_url: str = ""
    status: str
    http_status: int | None = None
    elapsed_ms: int = 0
    articles: int = 0
    detail: str = ""


class SourceState(WireModel):
    status: str
    updated_at: str = ""
    detail: str = ""
    feeds: list[FeedSourceState] = Field(default_factory=list)


class ResearchSources(WireModel):
    official: SourceState
    crawl4ai: SourceState = Field(alias="crawl4ai")
    public_feeds: SourceState
    wechat_public: SourceState
    wechat_exporter: SourceState
    open_competitions: SourceState = Field(default_factory=lambda: SourceState(status="pending"))
    award_repositories: SourceState = Field(default_factory=lambda: SourceState(status="pending"))


class ResearchResponse(WireModel):
    items: list[ResearchItem]
    total: int
    sources: ResearchSources

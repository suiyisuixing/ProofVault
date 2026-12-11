from typing import Literal, TypeAlias

from pydantic import Field, field_validator

from app.analytics.award_state import Vitality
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
    license: str = ""


class InvestorSignals(WireModel):
    stars: int | None = None
    delta_24h: int | None = Field(default=None, alias="delta24h")
    delta_7d: int | None = Field(default=None, alias="delta7d")
    observation: Literal["none", "baseline", "history"] = "none"
    observed_at: str = ""
    latest_commit_at: str = ""
    latest_activity_at: str = ""
    vitality: Vitality = "no_public_repo_found"
    license: str = ""
    license_review: Literal["unknown", "permissive", "copyleft", "restricted", "review"] = "unknown"
    evidence_count: int = 0
    commit_count_30d: int | None = Field(default=None, alias="commitCount30d")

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


class SourceState(WireModel):
    status: str
    updated_at: str = ""
    detail: str = ""


class ResearchSources(WireModel):
    official: SourceState
    crawl4ai: SourceState = Field(alias="crawl4ai")
    public_feeds: SourceState
    wechat_public: SourceState
    wechat_exporter: SourceState


class ResearchResponse(WireModel):
    items: list[ResearchItem]
    total: int
    sources: ResearchSources

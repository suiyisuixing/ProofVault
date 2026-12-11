from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.analytics.award_state import Vitality
from app.analytics.noise_filter import NoiseCategory
from app.research.models import InvestorSignals, ResearchEvidence
from app.schemas import WireModel


class DiligenceSignal(WireModel):
    label: str
    value: str
    detail: str
    url: str = ""
    evidence: list[str] = Field(default_factory=list)


class DiligenceFacts(WireModel):
    stars: int | None = None
    commits_30d: int | None = Field(default=None, alias="commits30d")
    latest_commit_at: str = ""
    latest_release: str = ""
    latest_release_kind: Literal["prerelease", "release", ""] = ""
    releases: list[str] | None = None
    license: str = ""
    license_review: str = "unknown"
    owner: str = ""
    homepage: str = ""
    readme_sha256: str = ""
    readme_signals: list[str] = Field(default_factory=list)


class PublicLink(WireModel):
    label: str
    url: str
    evidence_sha256: str


class TeamEvidence(WireModel):
    name: str
    role: str
    affiliation: str = ""
    profile_url: str = ""
    public_links: list[PublicLink] = Field(default_factory=list)
    representative_repositories: list[PublicLink] = Field(default_factory=list)
    evidence_sha256: str


class RelatedEvidence(WireModel):
    title: str
    url: str
    kind: Literal["paper", "award", "demo", "repository"]
    status: Literal["verified", "candidate"] = "candidate"
    reason: str
    evidence_sha256: str


class DiligenceReport(WireModel):
    key: str
    query: str
    title: str
    kind: Literal["repository", "paper", "award", "article"]
    url: str
    captured_at: str
    description: str = ""
    publisher: str = ""
    shape: str = "证据不足"
    award_status: Literal["confirmed", "provisional", "unverified", ""] = ""
    award_tier: str = ""
    award_event: str = ""
    award_institution: str = ""
    award_date: str = ""
    event_date: str = ""
    first_captured_at: str = ""
    latest_activity_at: str = ""
    vitality: Vitality = "insufficient_evidence"
    software_track: Literal["software", "other", "unknown"] = "unknown"
    research_category: NoiseCategory = "unreviewed"
    observed_repository: str = ""
    investor_signals: InvestorSignals | None = None
    signals: list[DiligenceSignal] = Field(default_factory=list)
    facts: DiligenceFacts = Field(default_factory=DiligenceFacts)
    evidence: list[ResearchEvidence] = Field(default_factory=list)
    team: list[TeamEvidence] = Field(default_factory=list)
    related: list[RelatedEvidence] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from app.analytics.award_claims import AwardFinding
from app.analytics.award_state import (
    LEGACY_ACTIVITY_LIMIT, Vitality, assess_vitality, observed_timestamp,
)
from app.analytics.noise_filter import NoiseCategory
from app.analytics.claim_models import ClaimDecision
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
    latest_release_at: str = ""
    active_weeks_90d: int | None = Field(default=None, alias="activeWeeks90d")
    post_award_weeks_90d: int | None = Field(default=None, alias="postAwardWeeks90d")
    recent_commit_evidence: list[str] = Field(default_factory=list)
    activity_observed_at: str = ""
    activity_limits: list[str] = Field(default_factory=list)
    latest_release: str = ""
    latest_release_kind: Literal["prerelease", "release", ""] = ""
    releases: list[str] | None = None
    license: str = ""
    license_review: str = "unknown"
    owner: str = ""
    homepage: str = ""
    readme_sha256: str = ""
    readme_signals: list[str] = Field(default_factory=list)


    @model_validator(mode="after")
    def require_commit_coverage(self) -> DiligenceFacts:
        if not self.recent_commit_evidence and any(value is not None for value in (
            self.commits_30d, self.active_weeks_90d, self.post_award_weeks_90d,
        )):
            self.commits_30d = None
            self.active_weeks_90d = None
            self.post_award_weeks_90d = None
            if LEGACY_ACTIVITY_LIMIT not in self.activity_limits:
                self.activity_limits.append(LEGACY_ACTIVITY_LIMIT)
        return self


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
    award_findings: list[AwardFinding] = Field(default_factory=list)
    award_date: str = ""
    event_date: str = ""
    first_captured_at: str = ""
    latest_activity_at: str = ""
    vitality: Vitality = "insufficient_evidence"
    software_track: Literal["software", "other", "unknown"] = "unknown"
    research_category: NoiseCategory = "unreviewed"
    observed_repository: str = ""
    investor_signals: InvestorSignals | None = None
    claims: list[ClaimDecision] = Field(default_factory=list)
    signals: list[DiligenceSignal] = Field(default_factory=list)
    facts: DiligenceFacts = Field(default_factory=DiligenceFacts)
    evidence: list[ResearchEvidence] = Field(default_factory=list)
    team: list[TeamEvidence] = Field(default_factory=list)
    related: list[RelatedEvidence] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)

    def record_award_date(self, award: ResearchEvidence, proofs: list[ResearchEvidence]) -> None:
        # An award document may contain several projects, editions or prizes.
        self.signals.append(DiligenceSignal(
            label="获奖公布日", value=self.award_date,
            detail=" · ".join((self.title, self.award_event, self.award_tier)),
            url=award.url.partition("#")[0] + ("#" + award.anchor if award.anchor else ""),
            evidence=[proof.sha256 for proof in proofs],
        ))

    @model_validator(mode="after")
    def review_saved_activity(self) -> DiligenceReport:
        if self.facts.activity_observed_at:
            return self
        historical = {"confirmed_post_award_active", "pre_award_only_stalled", "recent_post_award_maintenance"}
        if self.vitality in historical:
            observed = observed_timestamp(self.captured_at)
            self.vitality = assess_vitality(
                repository_found=True, repository_verified=True, award_date=self.award_date,
                last_activity_at=self.facts.latest_commit_at, latest_release_at=self.facts.latest_release_at,
                observed_at=observed,
            ) if observed else "insufficient_evidence"
            if LEGACY_ACTIVITY_LIMIT not in self.facts.activity_limits:
                self.facts.activity_limits.append(LEGACY_ACTIVITY_LIMIT)
        return self

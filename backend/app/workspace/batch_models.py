from typing import Literal

from pydantic import Field

from app.analytics.claim_models import ClaimDecision
from app.analytics.diligence_models import DiligenceReport
from app.schemas import WireModel
from app.workspace.models import TrackingState

MAX_INPUT_BYTES = 20 * 1024 * 1024


class BatchImport(WireModel):
    text: str = Field(default="", max_length=250_000)
    filename: str = Field(default="", max_length=180)
    content: str = Field(default="", max_length=((MAX_INPUT_BYTES + 2) // 3) * 4)


class BatchLink(WireModel):
    url: str
    kind: Literal["devpost", "github", "gitee", "source", "unsupported"]
    disposition: Literal["source", "candidate", "unused"]
    reason: str


class BatchRow(WireModel):
    title: str
    institution: str = ""
    award: str = ""
    anchor: str
    software_track: Literal["software", "other", "unknown"]
    status: str = "待核验"
    repository_url: str = ""
    report: DiligenceReport | None = None
    error: str = ""
    project_url: str = ""
    project_id: str = ""
    tracking_state: TrackingState | None = None
    original_text: str = ""
    disposition: Literal["valid", "duplicate", "excluded"] = "valid"
    event: str = ""
    edition: str = ""
    year: str = ""
    track: str = ""
    tier: str = ""
    team: str = ""
    award_source: str = ""
    repository_hint: str = ""
    links: list[BatchLink] = Field(default_factory=list)
    check_status: Literal["pending", "complete", "failed", "unchecked"] = "unchecked"
    check_reason: str = ""
    checked_at: str = ""
    award_claim: ClaimDecision = Field(default_factory=ClaimDecision)
    repository_claims: list[ClaimDecision] = Field(default_factory=list)
    activity_claim: ClaimDecision = Field(default_factory=ClaimDecision)
    repository_urls: list[str] = Field(default_factory=list)
    project_identity: str = ""
    awaiting_review: bool = False


class BatchTotals(WireModel):
    total: int = 0
    software: int = 0
    verified_repositories: int = 0
    post_award_active: int = 0
    stalled: int = 0
    unresolved: int = 0
    valid: int = 0
    duplicate: int = 0
    excluded: int = 0
    unknown: int = 0
    independent_projects: int = 0
    award_matches: int = 0
    award_conflicts: int = 0
    awaiting_review: int = 0
    failed: int = 0
    recent_maintenance: int = 0


class BatchHistoryItem(WireModel):
    id: str
    captured_at: str
    input_filename: str
    parent_id: str = ""
    status: Literal["queued", "running", "done"] = "queued"
    completed_at: str = ""


class BatchReport(BatchHistoryItem):
    input_sha256: str
    input_mime_type: str
    reused: bool = False
    verification_state: Literal["pending", "complete", "partial", "failed", "unchecked"] = "pending"
    processed: int = 0
    total_to_check: int = 0
    rows: list[BatchRow] = Field(default_factory=list)
    totals: BatchTotals = Field(default_factory=BatchTotals)


class BatchRetry(WireModel):
    mode: Literal["failed", "all", "row"]
    row_index: int | None = Field(default=None, ge=0)
    software_track: Literal["software", "other", "unknown"] | None = None
    source_url: str | None = Field(default=None, max_length=2048)
    repository_url: str | None = Field(default=None, max_length=2048)
    # One ID per user action. Omit it to retain the legacy deterministic request key.
    operation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")

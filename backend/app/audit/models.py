from typing import Literal, TypeAlias

from pydantic import Field

from app.schemas import JobStatus, RegionScope, SourceEvidence, WireModel

RunMode: TypeAlias = Literal["radar", "topic", "target", "manual"]
AuditPhase: TypeAlias = Literal["discover", "extract", "github_telemetry"]
ActiveProvider: TypeAlias = Literal["deepseek", "google", "local", "rules_fallback", "rules_only"]


class RunSummary(WireModel):
    job_id: str
    mode: RunMode
    region: RegionScope
    query: str
    status: JobStatus = "running"
    started_at: str
    finished_at: str = ""
    duration_ms: int = 0
    discovered_urls_count: int = 0
    fetched_ok_count: int = 0
    rejected_count: int = 0
    ai_provider_used: ActiveProvider = "rules_only"
    added_count: int = 0
    updated_count: int = 0


class UrlLog(WireModel):
    phase: AuditPhase
    url: str
    http_code: int
    outcome: Literal["accepted", "rejected"]
    bytes: int
    duration_ms: int
    reason: str
    snapshot_path: str = ""
    snapshot_sha256: str = ""
    fetched_at: str


class AiAudit(WireModel):
    project_id: str
    project_name: str
    attempted_providers: list[str] = Field(default_factory=list)
    active_provider: ActiveProvider = "rules_only"
    status: Literal["refined", "fallback_rules", "skipped_rules_only"] = "skipped_rules_only"
    accepted_fields: list[str] = Field(default_factory=list)
    rejected_hallucinations: list[str] = Field(default_factory=list)
    note: str = ""


class AuditDetail(WireModel):
    summary: RunSummary
    queries_executed: list[str]
    url_logs: list[UrlLog]
    ai_audits: list[AiAudit]


class AuditRuns(WireModel):
    items: list[RunSummary]


class ProjectAudit(WireModel):
    project_id: str
    url_logs: list[UrlLog]
    ai_audits: list[AiAudit]
    sources: list[SourceEvidence]


class RawSnapshot(WireModel):
    snapshot_match: Literal["exact", "latest"]
    snapshot_sha256: str
    url: str
    snapshot_path: str
    revision_count: int
    latest_text: str

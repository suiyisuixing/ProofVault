from typing import Literal

from pydantic import Field

from app.analytics.diligence_models import DiligenceReport
from app.schemas import WireModel

MAX_INPUT_BYTES = 20 * 1024 * 1024


class BatchImport(WireModel):
    text: str = Field(default="", max_length=250_000)
    filename: str = Field(default="", max_length=180)
    content: str = Field(default="", max_length=((MAX_INPUT_BYTES + 2) // 3) * 4)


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


class BatchTotals(WireModel):
    total: int = 0
    software: int = 0
    verified_repositories: int = 0
    post_award_active: int = 0
    stalled: int = 0
    unresolved: int = 0


class BatchReport(WireModel):
    id: str
    captured_at: str
    input_sha256: str
    input_filename: str
    input_mime_type: str
    status: Literal["queued", "running", "done"] = "queued"
    processed: int = 0
    total_to_check: int = 0
    rows: list[BatchRow] = Field(default_factory=list)
    totals: BatchTotals = Field(default_factory=BatchTotals)

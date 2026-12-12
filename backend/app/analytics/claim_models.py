from typing import Literal

from pydantic import Field

from app.research.models import ResearchEvidence
from app.schemas import WireModel


class ClaimInput(WireModel):
    origin: Literal["user"] = "user"
    quote: str = ""
    anchor: str = ""


class ClaimDecision(WireModel):
    kind: str = ""
    verdict: Literal["match", "conflict", "insufficient", "unchecked", "failed"] = "unchecked"
    reason: str = "尚未检查"
    value: str = ""
    label: str = ""
    evidence: list[ResearchEvidence] = Field(default_factory=list)
    input: ClaimInput | None = None
    decided_at: str = ""

CLAIM_LABELS = {
    "match": "匹配",
    "conflict": "冲突",
    "insufficient": "证据不足",
    "unchecked": "未检查",
    "failed": "采集失败",
}

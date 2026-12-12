from typing import Literal

from pydantic import Field, field_validator

from app.analytics.snapshot_diff import Change
from app.provenance_gate import normalize_text
from app.schemas import WireModel

TrackingState = Literal["unread", "review", "watching", "contacted", "pass"]


class DiligenceRequest(WireModel):
    query: str = Field(min_length=1, max_length=500)
    project_id: str | None = Field(default=None, max_length=160)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        value = normalize_text(value)
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("输入项目名称或来源链接")
        return value


class TrackingPatch(WireModel):
    watching: bool | None = None
    watch_paused: bool | None = None
    state: TrackingState | None = None
    notes: str | None = Field(default=None, max_length=14000)
    pass_reasons: list[str] | None = Field(default=None, max_length=12)
    interval_hours: int | None = Field(default=None, ge=0, le=720)

    @field_validator("pass_reasons")
    @classmethod
    def normalize_reasons(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        return list(dict.fromkeys(clean for item in values if (clean := normalize_text(item)[:80])))


class Entry(WireModel):
    id: str
    title: str
    query: str
    watching: bool = False
    watch_paused: bool = False
    state: TrackingState = "unread"
    notes: str = ""
    notes_revision: int = 0
    pass_reasons: list[str] = Field(default_factory=list)
    interval_hours: int = 0
    last_checked_at: str = ""
    last_attempt_at: str = ""
    last_refresh_error: str = ""
    next_check_at: str = ""
    report: dict[str, object] | None = None
    changes: list[Change] = Field(default_factory=list)


class WatchError(WireModel):
    id: str
    detail: str


class Watchlist(WireModel):
    items: list[Entry]
    errors: list[WatchError] = Field(default_factory=list)

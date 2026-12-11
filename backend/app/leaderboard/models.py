import re
from typing import Literal, TypeAlias

from pydantic import field_validator

from app.schemas import AutoRefreshMinutes, WireModel

Board: TypeAlias = Literal["total_stars", "star_growth"]
BoardSource: TypeAlias = Literal["live", "tracked"]
Window: TypeAlias = Literal["daily", "weekly", "monthly"]

WINDOW_DAYS: dict[Window, int] = {"daily": 1, "weekly": 7, "monthly": 30}


class BoardQuery(WireModel):
    board: Board = "total_stars"
    window: Window = "weekly"
    language: str = ""

    @field_validator("language")
    @classmethod
    def valid_language(cls, value: str) -> str:
        language = value.strip()
        if not re.fullmatch(r"[a-zA-Z0-9.+# _-]{0,40}", language):
            raise ValueError("语言筛选无效")
        return language

    def key(self) -> tuple[Board, Window, str]:
        window = "weekly" if self.board == "total_stars" else self.window
        return self.board, window, self.language.casefold()


class RefreshBoardQuery(BoardQuery):
    source: BoardSource = "live"


class LeaderboardItem(WireModel):
    rank: int = 0
    repo: str
    name: str
    url: str
    description: str = ""
    language: str = ""
    license: str = ""
    stars: int
    growth_stars: int = 0
    growth_label: str = ""
    forks: int
    last_activity: str = ""
    in_vault_project_id: str = ""
    source_url: str


class LeaderboardResponse(WireModel):
    board: Board
    source: BoardSource
    window: Window
    language: str
    refreshed_at: str
    auto_refresh_minutes: AutoRefreshMinutes
    ai_tokens_used: Literal[0] = 0
    items: list[LeaderboardItem]

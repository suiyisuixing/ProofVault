from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.leaderboard.models import Board, BoardQuery, BoardSource, LeaderboardResponse, Window

router = APIRouter(prefix="/github/leaderboard")


@router.get("")
def read_leaderboard(
    request: Request, board: Board = "total_stars", source: BoardSource = "live",
    window: Window = "weekly", language: str = "", limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> LeaderboardResponse:
    try:
        query = BoardQuery(board=board, window=window, language=language)
    except ValueError:
        raise HTTPException(422, detail="榜单语言筛选无效") from None
    return request.app.state.leaderboard.read(query, source, limit)


@router.post("/refresh")
def refresh_leaderboard(payload: BoardQuery, request: Request) -> LeaderboardResponse:
    return request.app.state.leaderboard.refresh(payload)

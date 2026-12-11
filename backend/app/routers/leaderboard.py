from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.leaderboard.models import Board, BoardQuery, BoardSource, LeaderboardResponse, RefreshBoardQuery, Window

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
def refresh_leaderboard(payload: RefreshBoardQuery, request: Request) -> LeaderboardResponse:
    board = request.app.state.leaderboard.refresh(payload, payload.source)
    if payload.source == "live" and not board.refreshed_at:
        raise HTTPException(503, detail="暂时无法获取 GitHub 榜单且本地没有缓存，请检查网络或代理后重试")
    return board

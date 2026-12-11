import json
import re
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from app.db.entity_merge import is_github_search_source
from app.leaderboard.github import api_item, github_count, repo_name
from app.leaderboard.models import WINDOW_DAYS, BoardQuery, LeaderboardItem, Window
from app.provenance_gate import iso_utc, parse_timestamp
from app.schemas import IntelligenceRecord


def observe(db: sqlite3.Connection, item: LeaderboardItem, when: str) -> None:
    db.execute(
        """INSERT INTO github_star_observations(repo, stars, forks, observed_at, metadata_json) VALUES (?,?,?,?,?)
           ON CONFLICT(repo, observed_at) DO UPDATE SET stars=excluded.stars, forks=excluded.forks,
           metadata_json=excluded.metadata_json""",
        (item.repo, item.stars, item.forks, when, item.model_dump_json(by_alias=True)),
    )


def observe_project(
    db: sqlite3.Connection, record: IntelligenceRecord, captures: Mapping[str, str] | None, now: datetime,
) -> None:
    repo = repo_name(record.github.url)
    if not repo or not captures:
        return
    for source in record.sources:
        if source.url not in captures or not (
            repo_name(source.url).casefold() == repo.casefold() or is_github_search_source(source.url)
        ):
            continue
        text = captures[source.url]
        if urlsplit(source.url).hostname == "api.github.com":
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                continue
            item = api_item(data, source.url, now)
        else:
            counts = {
                field: github_count(value) for field, value in re.findall(
                    r"(?m)^(stars|forks): [^\r\n]*?(?<![\w.])([0-9][0-9,]*)(?![\d.kmKMB])", text,
                )
            }
            if counts.get("stars") != record.github.stars or counts.get("forks") != record.github.forks:
                continue
            item = LeaderboardItem(
                repo=repo, name=repo.split("/", 1)[1], url=record.github.url,
                stars=record.github.stars, forks=record.github.forks, source_url=source.url,
            )
        if item and item.repo.casefold() == repo.casefold() and (item.stars, item.forks) == (
            record.github.stars, record.github.forks
        ):
            observe(db, item, iso_utc(parse_timestamp(source.fetched_at)))
            return


def history(db: sqlite3.Connection, repos: list[str], now: datetime, window: Window) -> dict[str, tuple]:
    end = iso_utc(now)
    start = iso_utc(now - timedelta(days=WINDOW_DAYS[window]))
    rows = db.execute(
        """WITH requested AS (SELECT value AS repo FROM json_each(?))
           SELECT requested.repo, newest.stars, newest.forks, newest.observed_at, newest.metadata_json,
                  oldest.stars AS baseline, oldest.observed_at AS baseline_at
           FROM requested
           JOIN github_star_observations newest
             ON newest.repo = requested.repo AND newest.observed_at = (
               SELECT observed_at FROM github_star_observations WHERE repo = requested.repo AND observed_at <= ?
               ORDER BY observed_at DESC LIMIT 1
             )
           LEFT JOIN github_star_observations oldest
             ON oldest.repo = requested.repo AND oldest.observed_at = (
               SELECT observed_at FROM github_star_observations
               WHERE repo = requested.repo AND observed_at BETWEEN ? AND ?
               ORDER BY observed_at LIMIT 1
             )""", (json.dumps(repos), end, start, end),
    )
    return {row["repo"].casefold(): row for row in rows}


def saved_board(db: sqlite3.Connection, query: BoardQuery):
    return db.execute(
        """SELECT refreshed_at, items_json FROM github_leaderboard_cache WHERE board=? AND window=? AND language=?""",
        query.key(),
    ).fetchone()


def save_board(
    db: sqlite3.Connection, query: BoardQuery, when: str, path: str, items: list[LeaderboardItem],
) -> None:
    db.execute(
        """INSERT INTO github_leaderboard_cache(board, window, language, refreshed_at, snapshot_path, items_json)
           VALUES (?,?,?,?,?,?) ON CONFLICT(board,window,language) DO UPDATE SET
           refreshed_at=excluded.refreshed_at, snapshot_path=excluded.snapshot_path, items_json=excluded.items_json""",
        (*query.key(), when, path, json.dumps([item.model_dump(by_alias=True) for item in items], ensure_ascii=False)),
    )
    for item in items:
        observe(db, item, when)

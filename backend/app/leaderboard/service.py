import json
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from threading import Lock

import httpx

from app.audit.store import Redactor
from app.connectors.global_sources.github_connector import GITHUB_API, api_object
from app.db.repository import Repository
from app.fetching import PublicFetcher, open_fetcher
from app.leaderboard.github import api_item, repo_name, search, trending
from app.leaderboard.models import WINDOW_DAYS, BoardQuery, BoardSource, LeaderboardItem, LeaderboardResponse
from app.leaderboard.store import history, observe, saved_board, save_board
from app.local_time import local_stamp
from app.provenance_gate import iso_utc, parse_timestamp
from app.schemas import IntelligenceRecord

TRACKED_PER_REFRESH = 8
MERGE_REFRESH_SECONDS = 45


def projected_project(project: IntelligenceRecord, repo: str) -> LeaderboardItem:
    github = project.github
    return LeaderboardItem(
        repo=repo, name=repo.split("/", 1)[1], url=github.url,
        description=project.subtitle or project.summary,
        language=github.stack[0].split(" ", 1)[0] if github.stack else "",
        license=github.license, stars=github.stars, forks=github.forks, last_activity=github.last_commit,
        in_vault_project_id=project.id, source_url=github.url,
    )


class GithubLeaderboard:
    def __init__(self, repository: Repository, transport: httpx.BaseTransport | None = None):
        self.repository = repository
        self.transport = transport
        self.state_lock = Lock()
        self.refresh_lock = Lock()
        self.refresh_attempts = OrderedDict()
        self.tracked_attempt: datetime | None = None
        self.watched: BoardQuery | None = None
        self.interval = 0
        self.next_refresh: datetime | None = None

    def tracked_projects(self) -> dict[str, IntelligenceRecord]:
        projects = self.repository.projects_for_export([])
        tracked = {}
        for project in projects:
            if repo := repo_name(project.github.url):
                tracked.setdefault(repo.casefold(), project)
        return tracked

    def read(self, query: BoardQuery, source: BoardSource, limit: int = 20) -> LeaderboardResponse:
        settings = self.repository.settings.read()
        now = self.repository.clock()
        tracked = self.tracked_projects()
        if source == "live":
            with self.state_lock:
                self.watched = query
        with self.repository.db.transaction() as db:
            cached = saved_board(db, query) if source == "live" else None
            if source == "live":
                items = [LeaderboardItem.model_validate(row) for row in json.loads(cached["items_json"])] if cached else []
                stamp = cached["refreshed_at"] if cached else ""
            else:
                items = [projected_project(project, repo_name(project.github.url)) for project in tracked.values()]
                stamp = ""
            observations = history(db, [item.repo for item in items], now, query.window)
        ranked = {}
        for item in items:
            key = item.repo.casefold()
            project = tracked.get(key)
            if project:
                item.in_vault_project_id = project.id
            sample = observations.get(key)
            if source == "tracked" and sample:
                meta = json.loads(sample["metadata_json"])
                item = item.model_copy(update={
                    "stars": sample["stars"], "forks": sample["forks"],
                    **{field: meta[alias] for field, alias in (
                        ("language", "language"), ("license", "license"), ("description", "description"),
                        ("last_activity", "lastActivity"), ("source_url", "sourceUrl"),
                    ) if meta.get(alias)},
                })
                stamp = max(stamp, sample["observed_at"])
            elif source == "tracked" and project:
                if not item.stars:
                    # Legacy records also use zero for a missing count. Verified zeros use the observation branch.
                    continue
                stamp = max(stamp, *(evidence.fetched_at for evidence in project.sources))
            if not (cached and item.growth_label):
                paired = (
                    sample and sample["baseline_at"] is not None and sample["baseline_at"] < sample["observed_at"]
                    and sample["stars"] == item.stars
                )
                if paired:
                    value = sample["stars"] - sample["baseline"]
                    item.growth_stars = value
                    item.growth_label = f"{value:+,} stars（{WINDOW_DAYS[query.window]} 天内实测）"
                elif query.board == "star_growth":
                    continue
                else:
                    item.growth_label = "尚无足够历史观测"
            if not query.language or query.language.casefold() == item.language.casefold():
                ranked.setdefault(key, item)

        ordered = sorted(ranked.values(), key=lambda item: (
            -item.growth_stars if query.board == "star_growth" else 0, -item.stars, item.repo.casefold(),
        ))
        try:
            refreshed = local_stamp(parse_timestamp(stamp).astimezone(now.tzinfo)) if stamp else ""
        except (ValueError, OverflowError):
            refreshed = ""
        public = Redactor(settings)
        return LeaderboardResponse(
            board=query.board, source=source, window=query.window, language=query.language,
            refreshed_at=refreshed, auto_refresh_minutes=settings.github_leaderboard_auto_minutes,
            items=[
                LeaderboardItem.model_validate(public.data(item.model_dump() | {"rank": index}))
                for index, item in enumerate(ordered[:limit], start=1)
            ],
        )

    def refresh(self, query: BoardQuery, source: BoardSource = "live") -> LeaderboardResponse:
        self.refresh_boards([query] if source == "live" else [])
        return self.read(query, source)

    def refresh_boards(self, queries: list[BoardQuery], *, automatic: bool = False) -> None:
        with self.refresh_lock:
            settings = self.repository.settings.read()
            interval = settings.github_leaderboard_auto_minutes
            if automatic and not interval:
                return
            now = self.repository.clock()
            public = Redactor(settings)
            token = settings.github_token.get_secret_value()
            covered = set()
            with open_fetcher(settings, self.transport) as fetcher:
                fetcher = fetcher.limited(min(35, settings.request_timeout_sec * 2))
                for query in {query.key(): query for query in queries}.values():
                    key = query.key()
                    previous = self.refresh_attempts.get(key)
                    if interval and previous and (now - previous).total_seconds() < MERGE_REFRESH_SECONDS:
                        continue
                    result = search(fetcher, query, token, now) if query.board == "total_stars" else None
                    if result is None:
                        result = trending(fetcher, query)
                    if result is None:
                        continue
                    document, items, evidence = result
                    path = self.repository.snapshots.save_snapshot(
                        public.url(document.url), public.text(evidence), raw=True,
                    )
                    items = [LeaderboardItem.model_validate(public.data(item.model_dump())) for item in items]
                    with self.repository.db.transaction(write=True) as db:
                        save_board(db, query, iso_utc(self.repository.clock()), path, items)
                    self.refresh_attempts[key] = now
                    self.refresh_attempts.move_to_end(key)
                    if len(self.refresh_attempts) > 32:
                        self.refresh_attempts.popitem(last=False)
                    covered.update(item.repo.casefold() for item in items)
                if not (interval and self.tracked_attempt
                        and (now - self.tracked_attempt).total_seconds() < MERGE_REFRESH_SECONDS):
                    self.tracked_attempt = now
                    self.refresh_tracked(fetcher, token, public, covered)

    def refresh_tracked(self, fetcher: PublicFetcher, token: str, public: Redactor, covered: set[str]) -> None:
        tracked = self.tracked_projects()
        with self.repository.db.transaction() as db:
            samples = history(db, list(tracked), self.repository.clock(), "weekly")
        targets = sorted(tracked.keys() - covered, key=lambda key: (
            samples[key]["observed_at"] if key in samples else "", key,
        ))
        for key in targets[:TRACKED_PER_REFRESH]:
            project = tracked[key]
            url = f"{GITHUB_API}/repos/{repo_name(project.github.url)}"
            result = api_object(fetcher, url, token)
            if result is None:
                continue
            document, data = result
            now = self.repository.clock()
            item = api_item(data, document.url, now)
            if item is None or item.repo.casefold() != key:
                continue
            self.repository.snapshots.save_snapshot(public.url(document.url), public.text(document.body.decode(
                document.encoding or "utf-8", errors="replace",
            )), raw=True)
            public_item = LeaderboardItem.model_validate(public.data(item.model_dump()))
            with self.repository.db.transaction(write=True) as db:
                observe(db, public_item, iso_utc(now))

    def automatic_queries(self, now: datetime) -> list[BoardQuery]:
        interval = self.repository.settings.read().github_leaderboard_auto_minutes
        with self.state_lock:
            now = now.astimezone(UTC)
            if interval != self.interval:
                self.interval = interval
                self.next_refresh = now + timedelta(minutes=interval) if interval else None
            if self.next_refresh is None or now < self.next_refresh:
                return []
            self.next_refresh = now + timedelta(minutes=interval)
            defaults = [BoardQuery(), BoardQuery(board="star_growth")]
            if self.watched:
                defaults.append(self.watched)
            return defaults

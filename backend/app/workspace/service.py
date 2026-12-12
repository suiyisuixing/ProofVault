import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Lock

import httpx

from app.analytics.award_claims import AwardScope
from app.analytics.due_diligence import DiligenceReport, render_memo, run_due_diligence
from app.analytics.snapshot_diff import Observation
from app.audit.store import Redactor
from app.db.repository import Repository
from app.fetching import FetchError
from app.provenance_gate import ProvenanceError, normalize_text, repo_identity
from app.research.store import ResearchStore
from app.workspace.batches import BatchService
from app.workspace.models import DiligenceRequest, Entry, TrackingPatch, WatchError, Watchlist
from app.workspace.store import WorkspaceStore

LOGGER = logging.getLogger(__name__)


class WorkspaceBusy(Exception):
    pass


class ProjectMissing(Exception):
    pass


class ExportOutdated(Exception):
    pass


def query_key(value: str) -> str:
    repository = repo_identity(value)
    if repository:
        return "/".join(repository).casefold()
    return normalize_text(value).casefold()


class Workspace:
    def __init__(self, repository: Repository, transport: httpx.BaseTransport | None):
        self.repository = repository
        self.transport = transport
        self.store = WorkspaceStore(repository.db, repository.snapshots)
        self.research = ResearchStore(repository.db)
        self.refresh_lock = Lock()
        self.batches = BatchService(self)

    def entry(self, key: str) -> Entry:
        if item := self.store.get(key):
            return item
        project = self.repository.get_project(key)
        if project:
            query = project.github.url or (project.paper.abs_url if project.paper else "") or project.name
            return Entry(id=key, title=project.name, query=query)
        clue = self.research.get(key)
        if clue:
            repo = next((link.url for link in clue.associations
                         if link.status == "verified" and link.kind == "repository"), "")
            return Entry(id=key, title=clue.title, query=repo or clue.title)
        raise ProjectMissing

    def patch(self, key: str, payload: TrackingPatch) -> Entry:
        return self.store.patch(self.entry(key), payload, self.repository.clock())

    def linked_entry(self, url: str) -> Entry | None:
        identity = repo_identity(url)
        if not identity:
            return None
        for item in self.repository.list_projects().items:
            if item.github.url and repo_identity(item.github.url) == identity:
                return self.entry(item.id)
        return None

    def diligence(self, payload: DiligenceRequest, *, institution: str = "") -> Entry:
        entry, _ = self.inspect_diligence(payload, institution=institution)
        return entry

    def inspect_diligence(self, payload: DiligenceRequest, *, institution: str = "",
                          award_scope: AwardScope | None = None, award_tier: str = "", award_source: str = "",
                          repository_hints: tuple[str, ...] = (), refresh_award: bool = False) -> tuple[Entry, DiligenceReport]:
        requested = self.entry(payload.project_id) if payload.project_id else None
        if requested and query_key(payload.query) not in {query_key(requested.query), query_key(requested.title)}:
            raise ValueError("尽调输入与当前项目不一致，可从空白尽调台另行发起")
        settings = self.repository.settings.read()
        target = {}
        if award_scope or award_source or repository_hints or refresh_award:
            target.update(award_scope=award_scope, award_tier=award_tier, award_source=award_source,
                          repository_hints=repository_hints, refresh_award=refresh_award)
        report = run_due_diligence(payload.query, repository=self.repository, settings=settings, transport=self.transport,
                                   institution=institution, **target)
        existing = requested or self.linked_entry(report.url) or self.store.get(report.key)
        if existing and existing.report and existing.report.get("kind") == report.kind:
            prior = existing.report.get("firstCapturedAt") or existing.report.get("capturedAt")
            if isinstance(prior, str) and prior and prior < report.first_captured_at:
                report.first_captured_at = prior
        payload_json = report.model_dump_json(by_alias=True)
        digest = self.repository.snapshots.save_blob(payload_json.encode("utf-8"))
        facts = report.facts
        observation = Observation(
            observed_at=report.captured_at, sha256=digest, stars=facts.stars,
            observed_repository="/".join(repo_identity(report.observed_repository) or ()).casefold(),
            latest_commit_at=facts.latest_commit_at or "",
            latest_release=facts.latest_release if facts.latest_release or facts.releases is not None else None,
            latest_release_kind=facts.latest_release_kind,
            license=facts.license or "", readme_sha256=facts.readme_sha256 or "",
            readme_signals=getattr(facts, "readme_signals", []),
        )
        entry = (existing or Entry(id=report.key, title=report.title, query=report.query)).model_copy(update={
            "title": report.title,
            "query": existing.query if existing else report.url if report.kind != "award" else report.query,
            "report": report.model_dump(mode="json", by_alias=True),
        })
        return self.store.save_report(entry, observation, self.repository.clock()), report

    def has_due(self, now: datetime) -> bool:
        return self.store.due(now)

    def refresh_entry(self, target: Entry, *, automatic: bool) -> WatchError | None:
        entry = self.store.get(target.id)
        if not entry or not entry.watching or entry.watch_paused:
            return None
        if automatic and (not entry.interval_hours or entry.next_check_at != target.next_check_at):
            return None
        started = self.repository.clock()
        try:
            self.diligence(DiligenceRequest(query=entry.query, project_id=entry.id))
        except (FetchError, ProvenanceError, ProjectMissing, ValueError):
            error = "本次暂未取得可核验的新资料，保留上次观测"
        except Exception as exc:
            LOGGER.warning("盯盘复测失败（%s）", type(exc).__name__)
            error = "复测失败，原记录已保留"
        else:
            return None
        self.store.save_refresh_failure(entry, error, started, self.repository.clock(), automatic=automatic)
        return WatchError(id=entry.id, detail=error)

    def refresh(self, *, automatic: bool = False) -> Watchlist:
        if not self.refresh_lock.acquire(blocking=False):
            if automatic:
                return Watchlist(items=self.store.watched())
            raise WorkspaceBusy
        try:
            targets = self.store.claim_due(self.repository.clock(), 10) if automatic else self.store.watched()
            with ThreadPoolExecutor(max_workers=3) as pool:
                jobs = [pool.submit(self.refresh_entry, entry, automatic=automatic) for entry in targets]
                errors = [error for job in jobs if (error := job.result())]
            return Watchlist(items=self.store.watched(), errors=errors)
        finally:
            self.refresh_lock.release()

    def memo(self, key: str, include_notes: bool, *, expected_capture: str = "",
             notes_revision: int | None = None) -> str:
        entry = self.entry(key)
        if not entry.report:
            raise ProjectMissing
        report = DiligenceReport.model_validate(entry.report)
        if expected_capture and report.captured_at != expected_capture:
            raise ExportOutdated
        if include_notes and notes_revision is not None and entry.notes_revision != notes_revision:
            raise ExportOutdated
        body = render_memo(report, notes=entry.notes if include_notes else "")
        return Redactor(self.repository.settings.read()).text(body)

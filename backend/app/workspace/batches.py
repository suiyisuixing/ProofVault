import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event, Lock
from typing import TYPE_CHECKING

from app.analytics.claim_models import ClaimDecision
from app.fetching import FetchError
from app.provenance_gate import ProvenanceError, iso_utc, sha256_text
from app.research.enrichment import entity_key
from app.workspace.batch_claims import evaluate_award, project_identity, repository_key, row_decision, row_scope
from app.workspace.batch_models import BatchHistoryItem, BatchImport, BatchReport, BatchRetry, BatchRow, BatchTotals
from app.workspace.list_import import decode, link_kind, parse_rows
from app.workspace.models import DiligenceRequest

if TYPE_CHECKING:
    from app.workspace.service import Workspace

LOGGER = logging.getLogger(__name__)


class BatchMissing(Exception):
    pass


class BatchInProgress(Exception):
    pass


def checkable(row: BatchRow) -> bool:
    return row.disposition == "valid" and row.software_track == "software"


def awaiting_review(row: BatchRow) -> bool:
    if row.disposition != "valid":
        return False
    return row.software_track == "unknown" or (checkable(row) and (
        row.check_status != "complete" or not row.repository_urls or bool(row.award and row.award_claim.verdict != "match")
    ))


def marked_for_check(row: BatchRow) -> BatchRow:
    return row.model_copy(update={
        "status": "待核验", "check_status": "pending" if checkable(row) else "unchecked",
        "check_reason": "" if checkable(row) else "分类为非软件或未知，未发起软件核验",
        "checked_at": "", "error": "", "report": None, "repository_url": "", "repository_urls": [],
        "project_id": "", "tracking_state": None,
        "award_claim": ClaimDecision(), "repository_claims": [], "activity_claim": ClaimDecision(), "project_identity": "",
    })


def restore_legacy(row: BatchRow, original: BatchRow) -> BatchRow:
    fields = ("original_text", "event", "edition", "year", "track", "tier", "team", "award_source",
              "links", "repository_hint", "check_reason")
    return row.model_copy(update={field: getattr(original, field) for field in fields})


def correct_row(row: BatchRow, payload: BatchRetry) -> BatchRow:
    if row.disposition != "valid":
        raise ValueError("请在原名单中的有效行发起复核")
    updates = {"software_track": payload.software_track} if payload.software_track else {}
    additions = []
    if payload.source_url is not None:
        url = payload.source_url.strip()
        link = link_kind(url) if url else None
        if link and link.disposition != "source":
            raise ValueError("请提供 Devpost 公开作品链接或支持的主办方公告")
        if link:
            additions.append(link)
        updates.update(project_url=url if link and link.kind == "devpost" else "",
                       award_source=url if link and link.kind == "source" else "")
    if payload.repository_url is not None:
        url = payload.repository_url.strip()
        link = link_kind(url) if url else None
        if link and link.disposition != "candidate":
            raise ValueError("候选仓库须为公开 GitHub 或 Gitee 仓库链接")
        if link:
            additions.append(link)
        updates["repository_hint"] = url
    links = []
    for old in row.links:
        if any(addition.url == old.url for addition in additions):
            continue
        if payload.source_url is not None and old.disposition == "source":
            old = old.model_copy(update={"disposition": "unused", "reason": "本次复核使用了人工指定的新来源"})
        links.append(old)
    return row.model_copy(update={**updates, "links": [*links, *additions]})


def row_counts(rows: list[BatchRow]) -> BatchTotals:
    valid = [row for row in rows if row.disposition == "valid"]
    targets = [row for row in valid if checkable(row)]
    observed = [row for row in targets if row.check_status == "complete"]
    projects = {row.project_identity for row in observed if row.project_identity}
    # Unresolved rows without linked identities retain their own projects.
    projects.update(f"row-{row.anchor}" for row in valid if not row.project_identity)
    repos = {repository_key(url) for row in observed for url in row.repository_urls} - {""}
    activity = [row for row in observed if row.activity_claim.verdict == "match"]
    post_award = {row.project_identity for row in activity}
    recent = {row.project_identity for row in activity if row.status == "recent_post_award_maintenance"}
    before_award = {row.project_identity for row in observed if row.status == "pre_award_only_stalled"} - post_award
    unresolved = [row for row in targets if row.status in {"no_public_repo_found", "insufficient_evidence"}]
    return BatchTotals(total=len(rows), valid=len(valid), software=len(targets), independent_projects=len(projects),
                       duplicate=sum(row.disposition == "duplicate" for row in rows),
                       excluded=sum(row.disposition == "excluded" for row in rows),
                       unknown=sum(row.software_track == "unknown" for row in valid),
                       verified_repositories=len(repos), post_award_active=len(post_award), recent_maintenance=len(recent),
                       stalled=len(before_award), unresolved=len(unresolved), awaiting_review=sum(map(awaiting_review, valid)),
                       award_matches=sum(row.award_claim.verdict == "match" for row in targets),
                       award_conflicts=sum(row.award_claim.verdict == "conflict" for row in targets),
                       failed=sum(row.check_status == "failed" for row in targets))


class BatchService:
    def __init__(self, workspace: "Workspace"):
        self.workspace = workspace
        self.repository = workspace.repository
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="award-list")
        self.stopping = Event()
        self.lock = Lock()
        self.scheduled: set[str] = set()
        self.running = ""

    def close(self) -> None:
        with self.lock:
            self.stopping.set()
            self.pool.shutdown(wait=False, cancel_futures=True)

    def resume_incomplete(self) -> None:
        with self.repository.db.transaction() as db:
            keys = [row[0] for row in db.execute("SELECT id FROM workspace_batches WHERE finished=0")]
        for key in keys:
            self.schedule(key)

    def schedule(self, key: str) -> None:
        with self.lock:
            if key in self.scheduled or self.stopping.is_set():
                return
            self.scheduled.add(key)
            self.pool.submit(self.run, key)

    def create(self, header: BatchReport, rows: list[BatchRow], pending: set[int]) -> BatchReport:
        with self.repository.db.transaction(write=True) as db:
            inserted = db.execute("INSERT OR IGNORE INTO workspace_batches (id, header_json) VALUES (?, ?)",
                                  (header.id, header.model_dump_json(by_alias=True))).rowcount
            if inserted:
                db.executemany("INSERT INTO workspace_batch_rows VALUES (?, ?, ?, ?)", [
                    (header.id, index, index in pending, row.model_dump_json(by_alias=True))
                    for index, row in enumerate(rows)
                ])
        if not (current := self.get(header.id)):
            raise RuntimeError("无法读取已保存的名单")
        current.reused = not inserted
        if current.status != "done":
            self.schedule(header.id)
        return current

    def submit(self, payload: BatchImport) -> BatchReport:
        filename, mime, raw = decode(payload)
        rows = parse_rows(filename, mime, raw)
        digest = self.repository.snapshots.save_blob(raw)
        key = "list-" + sha256_text(f"{mime}:{digest}")[:32]
        header = BatchReport(id=key, input_sha256=digest, input_filename=filename, input_mime_type=mime,
                             captured_at=iso_utc(self.repository.clock()))
        return self.create(header, rows, {index for index, row in enumerate(rows) if checkable(row)})

    def retry(self, key: str, payload: BatchRetry) -> BatchReport:
        parent = self.get(key)
        if not parent:
            raise BatchMissing
        if parent.status != "done":
            raise BatchInProgress
        rows = parent.rows.copy()
        index = payload.row_index
        if payload.mode == "row":
            if index is None or index >= len(rows):
                raise ValueError("找不到该名单行")
            rows[index] = correct_row(rows[index], payload)
            selected = {index}
        else:
            if index is not None or any(value is not None for value in (payload.software_track, payload.source_url,
                                                                       payload.repository_url)):
                raise ValueError("只有单行复核可补充分类和来源")
            selected = {position for position, row in enumerate(rows) if checkable(row) and (
                payload.mode == "all" or row.check_status == "failed"
            )}
            if not selected:
                raise ValueError("此批次没有可重试的相应条目")
        for position in selected:
            rows[position] = marked_for_check(rows[position])
        # The optional operation ID distinguishes a fresh click from a replay of
        # the same request, even when reopening an unchanged historical parent.
        token = sha256_text(key + "\n" + payload.model_dump_json(exclude_none=True))[:32]
        header = BatchReport(id="list-" + token, parent_id=key, input_sha256=parent.input_sha256,
                             input_filename=parent.input_filename, input_mime_type=parent.input_mime_type,
                             captured_at=iso_utc(self.repository.clock()))
        return self.create(header, rows, {position for position in selected if checkable(rows[position])})

    def history(self) -> list[BatchHistoryItem]:
        with self.repository.db.transaction() as db:
            records = db.execute("SELECT id, finished, header_json FROM workspace_batches ORDER BY rowid DESC").fetchall()
        items = []
        for raw in records:
            header = BatchReport.model_validate_json(raw["header_json"])
            item = BatchHistoryItem.model_validate(header.model_dump(include=set(BatchHistoryItem.model_fields)))
            item.status = "done" if raw["finished"] else "running" if raw["id"] == self.running else "queued"
            items.append(item)
        return items

    def get(self, key: str) -> BatchReport | None:
        with self.repository.db.transaction() as db:
            meta = db.execute("SELECT finished, header_json FROM workspace_batches WHERE id=?", (key,)).fetchone()
            if not meta:
                return None
            raw_rows = db.execute(
                """SELECT batch.row_json, batch.pending, json_extract(entry.entry_json, '$.state') AS tracking_state
                   FROM workspace_batch_rows AS batch LEFT JOIN workspace_entries AS entry
                     ON entry.id=json_extract(batch.row_json, '$.projectId')
                   WHERE batch.batch_id=? ORDER BY batch.position""", (key,),
            ).fetchall()
        header = BatchReport.model_validate_json(meta["header_json"])
        rows = []
        original_rows = None
        for raw in raw_rows:
            row = BatchRow.model_validate_json(raw["row_json"])
            if not row.original_text:
                if original_rows is None:
                    original_rows = self.reconstruct_original_rows(header)
                if original := original_rows.get(row.anchor):
                    row = restore_legacy(row, original)
            row.tracking_state = raw["tracking_state"]
            # Some R2 retries retained their parent's project ID after losing
            # the report. Keep the original history intact but unlink this view.
            if not checkable(row) or not row.report or raw["pending"] or row.check_status == "failed":
                row.project_id, row.tracking_state = "", None
            if raw["pending"] and row.check_status == "unchecked":
                row.check_status = "pending"
            elif not raw["pending"] and checkable(row) and row.check_status == "unchecked":
                row.check_reason = "旧版待复核"
                row.status, row.repository_url = "insufficient_evidence", ""
                row.award_claim = row_decision(row, "", reason="旧版待复核，缺少逐项判定")
            row.awaiting_review = awaiting_review(row)
            rows.append(row)
        header.rows = rows
        header.status = "done" if meta["finished"] else "running" if key == self.running else "queued"
        header.totals = row_counts(rows)
        header.total_to_check = header.totals.software
        header.processed = header.total_to_check - sum(raw["pending"] for raw in raw_rows)
        if header.status == "done":
            totals = header.totals
            header.verification_state = ("unchecked" if not totals.software else "failed" if totals.failed == totals.software
                                         else "partial" if totals.awaiting_review else "complete")
        return header

    def reconstruct_original_rows(self, header: BatchReport) -> dict[str, BatchRow]:
        try:
            body = self.repository.snapshots.read_blob(header.input_sha256)
            if body is not None:
                return {row.anchor: row for row in parse_rows(header.input_filename, header.input_mime_type, body)}
        except (ValueError, ProvenanceError):
            pass
        return {}

    def inspect(self, row: BatchRow, *, refresh: bool = False) -> BatchRow:
        def incomplete(state: str, reason: str) -> BatchRow:
            stamp = iso_utc(self.repository.clock())
            verdict = "failed" if state == "failed" else "insufficient"
            return row.model_copy(update={
                "status": "insufficient_evidence", "check_status": state, "error": reason, "check_reason": reason,
                "checked_at": stamp, "award_claim": row_decision(row, stamp, verdict=verdict, reason=reason),
                "activity_claim": ClaimDecision(kind="activity", label="赛后开发活动", verdict=verdict,
                                                reason=reason, decided_at=stamp),
            })

        try:
            institution = row.institution
            hints = tuple(dict.fromkeys(filter(None, (row.repository_hint,
                                                     *(link.url for link in row.links if link.disposition == "candidate")))))
            if row.award_source and row.project_url:
                # A selected organizer notice takes priority over a separate submission-page link.
                query = row.title
            else:
                query = row.project_url or row.title
            entry, report = self.workspace.inspect_diligence(DiligenceRequest(query=query), institution=institution,
                                                            award_scope=row_scope(row) if row.event else None,
                                                            award_tier=row.tier, award_source=row.award_source,
                                                            repository_hints=hints, refresh_award=refresh)
            if entity_key(row.title) != entity_key(report.title):
                return incomplete("complete", "公开作品名称与原名单不一致，归属和奖项待核验")
        except FetchError:
            return incomplete("failed", "公开来源采集未完成，可以重试")
        except (ProvenanceError, ValueError):
            return incomplete("complete", "公开材料不足以核验输入身份或奖项")
        except Exception as exc:
            LOGGER.warning("名单尽调条目暂未完成（%s）", type(exc).__name__)
            return incomplete("failed", "本次读取遇到异常，可以重试")
        stamp = iso_utc(self.repository.clock())
        award = evaluate_award(row, report, stamp)
        repository_claims = [claim for claim in report.claims if claim.kind.startswith("repository-") or claim.kind == "repository"]
        repositories = {repository_key(claim.value): claim.value for claim in repository_claims
                        if claim.kind != "repository" and claim.verdict == "match" and claim.value and repository_key(claim.value)}
        activity = next((claim for claim in report.claims if claim.kind == "activity"), ClaimDecision(
            kind="activity", label="赛后开发活动", verdict="insufficient", reason="尚未观测到可归属的赛后活动", decided_at=stamp,
        ))
        status = report.vitality
        if award.verdict != "match":
            status = "insufficient_evidence"
            activity = ClaimDecision(kind="activity", label="赛后开发活动", verdict="unchecked", decided_at=stamp,
                                     reason="原名单的获奖基准尚未核验，其他赛事的开发观测另列")
        return row.model_copy(update={
            "report": report, "status": status, "repository_url": next(iter(repositories.values()), ""),
            "repository_urls": list(repositories.values()), "repository_claims": repository_claims, "activity_claim": activity,
            "award_claim": award, "project_id": entry.id, "project_identity": project_identity(row, report),
            "check_status": "complete", "check_reason": "公开核验任务已完成", "checked_at": stamp, "error": "",
        })

    def run(self, key: str) -> None:
        self.running = key
        try:
            with self.repository.db.transaction() as db:
                header = BatchReport.model_validate_json(db.execute("SELECT header_json FROM workspace_batches WHERE id=?",
                                                                    (key,)).fetchone()[0])
            original_rows = None
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="award-row") as workers:
                while not self.stopping.is_set():
                    with self.repository.db.transaction() as db:
                        batch = db.execute("SELECT position, row_json FROM workspace_batch_rows WHERE batch_id=? AND pending=1 "
                                           "ORDER BY position LIMIT 3", (key,)).fetchall()
                    if not batch:
                        stamp = iso_utc(self.repository.clock())
                        with self.repository.db.transaction(write=True) as db:
                            db.execute("UPDATE workspace_batches SET finished=1, header_json=json_set(header_json, '$.completedAt', ?) WHERE id=?",
                                       (stamp, key))
                        return
                    tasks = {}
                    for position, body in batch:
                        row = BatchRow.model_validate_json(body)
                        if not row.original_text:
                            if original_rows is None:
                                original_rows = self.reconstruct_original_rows(header)
                            if original := original_rows.get(row.anchor):
                                row = restore_legacy(row, original)
                        tasks[workers.submit(self.inspect, row, refresh=bool(header.parent_id))] = position
                    for task in as_completed(tasks):
                        result = task.result()
                        with self.repository.db.transaction(write=True) as db:
                            db.execute("UPDATE workspace_batch_rows SET row_json=?, pending=0 WHERE batch_id=? AND position=?",
                                       (result.model_dump_json(by_alias=True), key, tasks[task]))
        except Exception as exc:
            LOGGER.warning("批量名单运行中断，保留已完成条目（%s）", type(exc).__name__)
        finally:
            with self.lock:
                self.scheduled.discard(key)
                self.running = ""

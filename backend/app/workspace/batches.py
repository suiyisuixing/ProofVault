import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event, Lock
from typing import TYPE_CHECKING

from app.analytics.award_state import assess_vitality
from app.analytics.diligence_models import DiligenceReport
from app.fetching import FetchError
from app.provenance_gate import ProvenanceError, iso_utc, sha256_text
from app.research.enrichment import entity_key
from app.workspace.batch_models import BatchImport, BatchReport, BatchRow, BatchTotals
from app.workspace.list_import import decode, parse_rows
from app.workspace.models import DiligenceRequest

if TYPE_CHECKING:
    from app.workspace.service import Workspace

LOGGER = logging.getLogger(__name__)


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

    def submit(self, payload: BatchImport) -> BatchReport:
        filename, mime, raw = decode(payload)
        rows = parse_rows(filename, mime, raw)
        digest = self.repository.snapshots.save_blob(raw)
        key = "list-" + sha256_text(f"{mime}:{digest}")[:32]
        header = BatchReport(id=key, input_sha256=digest, input_filename=filename, input_mime_type=mime,
                             captured_at=iso_utc(self.repository.clock()))
        with self.repository.db.transaction(write=True) as db:
            inserted = db.execute("INSERT OR IGNORE INTO workspace_batches (id, header_json) VALUES (?, ?)",
                                  (key, header.model_dump_json(by_alias=True))).rowcount
            if inserted:
                db.executemany("INSERT INTO workspace_batch_rows VALUES (?, ?, ?, ?)", [
                    (key, index, row.software_track == "software", row.model_dump_json(by_alias=True))
                    for index, row in enumerate(rows)
                ])
        if not (current := self.get(key)):
            raise RuntimeError("无法读取已保存的名单")
        if current.status != "done":
            self.schedule(key)
        return current

    def get(self, key: str) -> BatchReport | None:
        with self.repository.db.transaction() as db:
            meta = db.execute("SELECT finished, header_json FROM workspace_batches WHERE id=?", (key,)).fetchone()
            if not meta:
                return None
            raw_rows = db.execute("SELECT row_json, pending FROM workspace_batch_rows WHERE batch_id=? ORDER BY position", (key,)).fetchall()
        header = BatchReport.model_validate_json(meta["header_json"])
        rows = [BatchRow.model_validate_json(raw[0]) for raw in raw_rows]
        targets = [row for row in rows if row.software_track == "software"]
        completed = len(targets) - sum(raw[1] for raw in raw_rows)
        states = [row.report.vitality if row.report else row.status for row in targets]
        no_repo = {"no_public_repo_found", "insufficient_evidence"}
        header.rows = rows
        header.status = "done" if meta["finished"] else "running" if key == self.running else "queued"
        header.processed, header.total_to_check = completed, len(targets)
        header.totals = BatchTotals(total=len(rows), software=len(targets), verified_repositories=sum(bool(row.repository_url) for row in targets),
                                    post_award_active=states.count("confirmed_post_award_active"), stalled=states.count("pre_award_only_stalled"),
                                    unresolved=sum(state in no_repo for state in states))
        return header

    def inspect(self, row: BatchRow) -> BatchRow:
        pending = assess_vitality(repository_found=True, repository_verified=False, award_date="", last_activity_at="",
                                  observed_at=self.repository.clock())
        try:
            entry = self.workspace.diligence(DiligenceRequest(query=row.project_url or row.title),
                                              institution=row.institution)
            report = DiligenceReport.model_validate(entry.report)
            if entity_key(row.title) != entity_key(report.title):
                raise ValueError("官方作品名称与名单不一致")
        except (FetchError, ProvenanceError, ValueError):
            return row.model_copy(update={"status": pending, "error": "公开材料待核验，尚不能确认奖项或归属"})
        except Exception as exc:
            LOGGER.warning("名单尽调条目暂未完成（%s）", type(exc).__name__)
            return row.model_copy(update={"status": pending, "error": "本次读取遇到异常，需单独复核"})
        repository = next((part.url for part in report.related if part.kind == "repository" and part.status == "verified"), "")
        return row.model_copy(update={"report": report, "status": report.vitality, "repository_url": repository})

    def run(self, key: str) -> None:
        self.running = key
        try:
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="award-row") as workers:
                while not self.stopping.is_set():
                    with self.repository.db.transaction() as db:
                        batch = db.execute("SELECT position, row_json FROM workspace_batch_rows WHERE batch_id=? AND pending=1 "
                                           "ORDER BY position LIMIT 3", (key,)).fetchall()
                    if not batch:
                        with self.repository.db.transaction(write=True) as db:
                            db.execute("UPDATE workspace_batches SET finished=1 WHERE id=?", (key,))
                        return
                    tasks = {workers.submit(self.inspect, BatchRow.model_validate_json(raw[1])): raw[0] for raw in batch}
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

import hashlib
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, quote_plus, urldefrag, urlsplit, urlunsplit

from app.audit.models import AiAudit, AuditDetail, AuditPhase, ProjectAudit, RunMode, RunSummary, UrlLog
from app.config import SECRET_FIELDS, Settings
from app.db.database import Database
from app.local_time import local_stamp
from app.provenance_gate import iso_utc, parse_timestamp
from app.schemas import IntelligenceRecord, JobStatus, RegionScope

TOKEN = re.compile(r"\b(?:github_pat_|gh[pousr]_|sk-|AIza)[a-z0-9_-]{20,}", re.I)
CREDENTIAL = re.compile(
    r"""(?i)(\b(?:authorization|x-goog-api-key|api[_-]?key|access[_-]?token|temp_clone_token|github[_-]?token)
    \b["']?\s*[:=]\s*["']?)(?:(?:bearer|basic)\s+)?[^"'&\s,;}]+""", re.X,
)


class Redactor:
    def __init__(self, settings: Settings):
        forms = set()
        for field in SECRET_FIELDS:
            value = getattr(settings, field).get_secret_value()
            if value:
                forms.update((value, quote(value, safe=""), quote_plus(value, safe="")))
        self.secrets = sorted(forms, key=len, reverse=True)

    def text(self, value: str) -> str:
        for secret in self.secrets:
            value = value.replace(secret, "[已脱敏]")
        return CREDENTIAL.sub(r"\1[已脱敏]", TOKEN.sub("[已脱敏]", value))

    def url(self, value: str) -> str:
        try:
            parts = urlsplit(value)
            value = urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1]))
        except ValueError:
            pass
        return self.text(value)

    def data(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.data(item) for item in value]
        if isinstance(value, dict):
            return {key: self.data(item) for key, item in value.items()}
        return value


def url_key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


@dataclass(frozen=True)
class RunProject:
    job_id: str
    accepted_at: datetime
    audit: AiAudit
    redactor: Redactor


class AuditStore:
    def __init__(self, db: Database, clock: Callable[[], datetime]):
        self.db = db
        self.clock = clock

    def start(
        self, db: sqlite3.Connection, job_id: str, mode: RunMode, region: RegionScope, query: str,
    ) -> None:
        now = self.clock()
        summary = RunSummary(job_id=job_id, mode=mode, region=region, query=query, started_at=local_stamp(now))
        db.execute(
            "INSERT OR IGNORE INTO audit_runs(job_id, started_utc, local_date, status, summary_json) VALUES (?,?,?,?,?)",
            (job_id, iso_utc(now), now.date().isoformat(), "running", summary.model_dump_json(by_alias=True)),
        )

    def found(self, job_id: str, urls: list[str]) -> None:
        if urls:
            with self.db.transaction(write=True) as db:
                db.executemany(
                    "INSERT OR IGNORE INTO audit_discovered(job_id, url_key) VALUES (?,?)",
                    ((job_id, url_key(url)) for url in urls),
                )

    def log_url(self, job_id: str, key: str, entry: UrlLog, query: str = "") -> None:
        with self.db.transaction(write=True) as db:
            db.execute(
                "INSERT INTO audit_url_logs(job_id, phase, url_key, log_json) VALUES (?,?,?,?)",
                (job_id, entry.phase, key, entry.model_dump_json(by_alias=True)),
            )
            if query:
                db.execute("INSERT OR IGNORE INTO audit_queries(job_id, query) VALUES (?,?)", (job_id, query))

    def reject(self, job_id: str, phase: AuditPhase, url: str, reason: str) -> None:
        with self.db.transaction(write=True) as db:
            row = db.execute(
                """SELECT id, log_json FROM audit_url_logs WHERE job_id = ? AND phase = ? AND url_key = ?
                   ORDER BY id DESC LIMIT 1""", (job_id, phase, url_key(url)),
            ).fetchone()
            if row:
                entry = UrlLog.model_validate_json(row["log_json"])
                entry.outcome, entry.reason = "rejected", reason
                db.execute("UPDATE audit_url_logs SET log_json = ? WHERE id = ?",
                           (entry.model_dump_json(by_alias=True), row["id"]))

    @staticmethod
    def link_project(db: sqlite3.Connection, run: RunProject, record: IntelligenceRecord, added: bool) -> None:
        day = run.accepted_at.date().isoformat()
        first = db.execute(
            "SELECT 1 FROM archive_run_projects WHERE job_id = ? AND project_id = ?", (run.job_id, record.id),
        ).fetchone() is None
        db.execute(
            """INSERT INTO archive_run_projects(job_id, local_date, project_id, record_json, saved_at, region)
               VALUES (?,?,?,?,?,?) ON CONFLICT(job_id, local_date, project_id) DO UPDATE SET
               record_json=excluded.record_json, saved_at=excluded.saved_at, region=excluded.region""",
            (run.job_id, day, record.id, record.model_validate(
                run.redactor.data(record.model_dump(by_alias=True))
            ).model_dump_json(by_alias=True), local_stamp(run.accepted_at),
             record.region),
        )
        db.execute("INSERT OR IGNORE INTO archive_dirty(local_date) VALUES (?)", (day,))
        AuditStore.add_ai(db, run.job_id, run.audit.model_copy(update={"project_id": record.id}))
        if not first:
            return
        row = db.execute("SELECT summary_json FROM audit_runs WHERE job_id = ?", (run.job_id,)).fetchone()
        summary = RunSummary.model_validate_json(row[0])
        if added:
            summary.added_count += 1
        else:
            summary.updated_count += 1
        db.execute("UPDATE audit_runs SET summary_json = ? WHERE job_id = ?",
                   (summary.model_dump_json(by_alias=True), run.job_id))

    @staticmethod
    def add_ai(db: sqlite3.Connection, job_id: str, entry: AiAudit) -> None:
        db.execute("INSERT INTO audit_ai_logs(job_id, project_id, log_json) VALUES (?,?,?)",
                   (job_id, entry.project_id, entry.model_dump_json(by_alias=True)))

    def finish(self, db: sqlite3.Connection, job_id: str, status: JobStatus) -> None:
        row = db.execute(
            "SELECT * FROM audit_runs WHERE job_id = ? AND status = 'running'", (job_id,)
        ).fetchone()
        if row is None:
            return
        now = self.clock()
        summary = self.populate(db, row)
        summary.status = status
        summary.finished_at = local_stamp(now)
        summary.duration_ms = max(0, round((now.astimezone(UTC) - parse_timestamp(row["started_utc"])).total_seconds() * 1000))
        db.execute("UPDATE audit_runs SET status = ?, summary_json = ? WHERE job_id = ?",
                   (status, summary.model_dump_json(by_alias=True), job_id))
        db.execute(
            """INSERT OR IGNORE INTO archive_dirty(local_date)
               SELECT DISTINCT local_date FROM archive_run_projects WHERE job_id = ?""", (job_id,),
        )
        db.execute(
            "INSERT OR IGNORE INTO archive_dirty SELECT local_date FROM archive_run_projects WHERE local_date = ?",
            (row["local_date"],),
        )

    @staticmethod
    def populate(db: sqlite3.Connection, row: sqlite3.Row) -> RunSummary:
        summary = RunSummary.model_validate_json(row["summary_json"])
        if summary.status != "running":
            return summary
        job_id = row["job_id"]
        fetched, rejected = db.execute(
            """SELECT COUNT(CASE WHEN json_extract(log_json, '$.outcome') = 'accepted'
                                           AND json_extract(log_json, '$.httpCode') = 200 THEN 1 END),
                      COUNT(CASE WHEN json_extract(log_json, '$.outcome') = 'rejected' THEN 1 END)
               FROM audit_url_logs WHERE job_id = ?""", (job_id,)
        ).fetchone()
        summary.discovered_urls_count = db.execute(
            "SELECT COUNT(*) FROM audit_discovered WHERE job_id = ?", (job_id,)
        ).fetchone()[0]
        summary.fetched_ok_count, summary.rejected_count = fetched, rejected
        for provider in db.execute(
            """SELECT json_extract(log_json, '$.activeProvider') AS provider
               FROM audit_ai_logs WHERE job_id = ?
               ORDER BY CASE provider WHEN 'rules_only' THEN 2 WHEN 'rules_fallback' THEN 1 ELSE 0 END, id DESC
               LIMIT 1""", (job_id,),
        ):
            summary.ai_provider_used = provider[0]
        return summary

    @staticmethod
    def run_rows(db: sqlite3.Connection, day: str = "", limit: int = -1) -> list[sqlite3.Row]:
        return db.execute(
            """SELECT a.* FROM audit_runs a WHERE ? = '' OR a.local_date = ? OR EXISTS (
                   SELECT 1 FROM archive_run_projects p WHERE p.job_id = a.job_id AND p.local_date = ?
               ) ORDER BY a.started_utc DESC, a.rowid DESC LIMIT ?""", (day, day, day, limit),
        ).fetchall()

    def runs(self, day: str, limit: int = 50) -> list[RunSummary]:
        with self.db.transaction() as db:
            return [self.populate(db, row) for row in self.run_rows(db, day, limit)]

    def detail(self, job_id: str) -> AuditDetail | None:
        with self.db.transaction() as db:
            row = db.execute("SELECT * FROM audit_runs WHERE job_id = ?", (job_id,)).fetchone()
            return self._detail(db, row) if row else None

    def details_for_day(self, day: str) -> list[AuditDetail]:
        with self.db.transaction() as db:
            return [self._detail(db, row) for row in self.run_rows(db, day)]

    def _detail(self, db: sqlite3.Connection, row: sqlite3.Row) -> AuditDetail:
        args = (row["job_id"],)
        return AuditDetail(
            summary=self.populate(db, row),
            queries_executed=[item[0] for item in db.execute(
                "SELECT query FROM audit_queries WHERE job_id = ? ORDER BY id", args,
            )],
            url_logs=[UrlLog.model_validate_json(item[0]) for item in db.execute(
                "SELECT log_json FROM audit_url_logs WHERE job_id = ? ORDER BY id", args,
            )],
            ai_audits=[AiAudit.model_validate_json(item[0]) for item in db.execute(
                "SELECT log_json FROM audit_ai_logs WHERE job_id = ? ORDER BY id", args,
            )],
        )

    def project(self, record: IntelligenceRecord) -> ProjectAudit:
        with self.db.transaction() as db:
            logged = db.execute(
                """SELECT l.job_id, l.log_json FROM audit_url_logs l WHERE l.job_id IN (
                       SELECT job_id FROM archive_run_projects WHERE project_id = ?
                   ) ORDER BY l.id DESC""", (record.id,),
            ).fetchall()
            by_job: dict[str, set[str]] = {}
            for job_id, url in db.execute(
                """SELECT DISTINCT p.job_id, json_extract(s.value, '$.url')
                   FROM archive_run_projects p, json_each(p.record_json, '$.sources') s
                   WHERE p.project_id = ?""", (record.id,),
            ):
                by_job.setdefault(job_id, set()).add(urldefrag(url).url)
            ai = db.execute("SELECT log_json FROM audit_ai_logs WHERE project_id = ? ORDER BY id DESC",
                            (record.id,)).fetchall()
        url_logs = []
        for job_id, raw in logged:
            entry = UrlLog.model_validate_json(raw)
            if urldefrag(entry.url).url in by_job[job_id]:
                url_logs.append(entry)
        return ProjectAudit(
            project_id=record.id, sources=record.sources, url_logs=url_logs,
            ai_audits=[AiAudit.model_validate_json(row[0]) for row in ai],
        )

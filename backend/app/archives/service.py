import json
import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from app.archives.models import DailyDetail, DailyIndex, DailySummary
from app.archives.rendering import markdown_text, render_markdown
from app.audit.models import AuditDetail, RunSummary
from app.audit.store import AuditStore
from app.filesystem import write_text_atomically
from app.schemas import IntelligenceRecord

LOGGER = logging.getLogger(__name__)


@dataclass
class ArchiveBatch:
    summary: RunSummary
    records: list[IntelligenceRecord]


def batch_markdown(batch: ArchiveBatch) -> list[str]:
    run = batch.summary
    return [
        f"## {run.started_at} · {run.mode}",
        "",
        f"- 运行 ID · {run.job_id}",
        f"- 检索词 · {markdown_text(run.query) or '（无）'}",
        f"- 状态 · {run.status} · 耗时 {run.duration_ms} ms",
        f"- 发现 URL {run.discovered_urls_count} · 抓取成功 {run.fetched_ok_count} · 拒收 {run.rejected_count}",
        f"- 新增 {run.added_count} · 更新 {run.updated_count}",
        "",
        *nested_markdown(render_markdown(batch.records), 2, drop_title=True),
    ]


def nested_markdown(text: str, levels: int, *, drop_title: bool = False) -> list[str]:
    lines = text.splitlines()
    if drop_title:
        lines = lines[2:]
    return ["#" * levels + line if line.startswith("#") else line for line in lines]


def render_day(day: str, batches: list[ArchiveBatch], remaining: list[IntelligenceRecord]) -> str:
    lines = [f"# {day} ProofVault 每日真实情报核验归档", ""]
    for batch in batches:
        lines.extend(batch_markdown(batch))
    if remaining:
        lines.extend((
            "## 按项目时间归入当日",
            "",
            *nested_markdown(render_markdown(remaining), 2, drop_title=True),
        ))
    if not batches and not remaining:
        lines.append("当日暂无已核验的项目。")
    return "\n".join(lines).rstrip() + "\n"


def render_audit_summary(audits: list[AuditDetail]) -> str:
    lines = ["## 当日运行与防幻觉审计摘要", ""]
    for entry in audits:
        run = entry.summary
        lines.append(
            f"- {run.started_at} · {run.mode} · {run.status} · 发现 {run.discovered_urls_count} · "
            f"抓取成功 {run.fetched_ok_count} · 拒收 {run.rejected_count} · {run.ai_provider_used}"
        )
        for item in entry.ai_audits:
            if item.accepted_fields:
                lines.append(f"  - {markdown_text(item.project_name)}通过 · " +
                             markdown_text("；".join(item.accepted_fields)))
            if item.rejected_hallucinations:
                lines.append(f"  - {markdown_text(item.project_name)}拦截 · " +
                             markdown_text("；".join(item.rejected_hallucinations)))
    if not audits:
        lines.append("当日暂无已记录的运行审计。")
    return "\n".join(lines)


class Archives:
    def __init__(self, audit: AuditStore):
        self.audit = audit
        self.db = audit.db
        self.data_dir = self.db.path.parent

    @staticmethod
    def relative_path(day: str) -> Path:
        return Path("daily_archives", day[:7], f"{day}.md")

    def dirty(self, job_id: str | None = None) -> None:
        with self.db.transaction() as db:
            if job_id is None:
                rows = db.execute("SELECT local_date FROM archive_dirty ORDER BY local_date").fetchall()
            else:
                rows = db.execute(
                    """SELECT DISTINCT p.local_date FROM archive_run_projects p
                       JOIN archive_dirty d USING (local_date) WHERE p.job_id = ?""", (job_id,),
                ).fetchall()
        for row in rows:
            self.sync(row[0])

    def sync(self, day: str) -> None:
        relative = self.relative_path(day)
        path = self.data_dir / relative
        try:
            # Keep the writer lock until the projected file and its dirty flag agree.
            with self.db.transaction(write=True) as db:
                dirty = db.execute("SELECT 1 FROM archive_dirty WHERE local_date = ?", (day,)).fetchone()
                if not dirty and path.is_file():
                    return
                batches = self._batches(db, day)
                if batches:
                    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    write_text_atomically(path, render_day(day, batches, []))
                    db.execute("DELETE FROM archive_dirty WHERE local_date = ?", (day,))
        except OSError as error:
            LOGGER.warning("每日归档 %s 暂未生成（%s）", day, type(error).__name__)

    def batches(self, day: str) -> list[ArchiveBatch]:
        with self.db.transaction() as db:
            return self._batches(db, day)

    def _batches(self, db: sqlite3.Connection, day: str) -> list[ArchiveBatch]:
        records = defaultdict(list)
        for item in db.execute(
            """SELECT job_id, record_json FROM archive_run_projects WHERE local_date = ?
               ORDER BY saved_at, project_id""", (day,),
        ):
            records[item["job_id"]].append(IntelligenceRecord.model_validate_json(item["record_json"]))
        rows = db.execute(
            """SELECT a.* FROM audit_runs a WHERE EXISTS (
                   SELECT 1 FROM archive_run_projects p WHERE p.job_id = a.job_id AND p.local_date = ?
               ) ORDER BY a.started_utc, a.job_id""", (day,),
        )
        return [ArchiveBatch(self.audit.populate(db, row), records[row["job_id"]]) for row in rows]

    @staticmethod
    def _index_rows(db: sqlite3.Connection, day: str = "") -> list[sqlite3.Row]:
        return db.execute(
            """WITH latest AS (
                   SELECT local_date, project_id, region, ROW_NUMBER() OVER (
                       PARTITION BY local_date, project_id ORDER BY saved_at DESC, rowid DESC
                   ) AS position FROM archive_run_projects WHERE ? = '' OR local_date = ?
               ), runs AS (
                   SELECT local_date, COUNT(DISTINCT job_id) AS run_count, MAX(saved_at) AS stamp
                   FROM archive_run_projects WHERE ? = '' OR local_date = ? GROUP BY local_date
               )
               SELECT local_date, COUNT(*) AS project_count, SUM(region = 'cn') AS cn_count,
                      SUM(region = 'global') AS global_count, json_group_array(project_id) AS project_ids,
                      run_count, stamp
               FROM latest JOIN runs USING (local_date) WHERE position = 1
               GROUP BY local_date ORDER BY local_date DESC""", (day, day, day, day),
        ).fetchall()

    def _summary(self, row: sqlite3.Row) -> DailySummary | None:
        day = row["local_date"]
        relative = self.relative_path(day)
        path = self.data_dir / relative
        if not path.is_file():
            self.sync(day)
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return None
        return DailySummary(
            date=day, project_count=row["project_count"], cn_count=row["cn_count"],
            global_count=row["global_count"], run_count=row["run_count"], last_run_at=row["stamp"],
            md_path=relative.as_posix(), size_bytes=size, project_ids=sorted(json.loads(row["project_ids"])),
        )

    def list(self) -> DailyIndex:
        self.dirty()
        with self.db.transaction() as db:
            rows = self._index_rows(db)
        items = [summary for row in rows if (summary := self._summary(row))]
        return DailyIndex(archive_dir=str(self.data_dir / "daily_archives"), items=items)

    def get(self, day: str) -> DailyDetail | None:
        self.sync(day)
        with self.db.transaction() as db:
            rows = self._index_rows(db, day)
        summary = self._summary(rows[0]) if rows else None
        if summary is None:
            return None
        return DailyDetail(
            date=day, md_path=summary.md_path, updated_at=summary.last_run_at, project_count=summary.project_count,
            run_count=summary.run_count, project_ids=summary.project_ids,
            markdown=(self.data_dir / summary.md_path).read_text(encoding="utf-8"),
        )

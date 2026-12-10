import json
import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urldefrag

from app.archives.models import DailyDetail, DailyIndex, DailySummary
from app.archives.rendering import make_article, render_articles, render_audit
from app.audit.models import AuditDetail, RunSummary
from app.audit.store import AuditStore, Redactor
from app.config import Settings, SettingsStore
from app.editorial import SECTION_NAMES, classified_record
from app.filesystem import write_text_atomically
from app.provenance_gate import SnapshotStore
from app.schemas import DEFAULT_SECTIONS, ContentSection, IntelligenceRecord, OutputLanguage

LOGGER = logging.getLogger(__name__)


@dataclass
class ArchiveBatch:
    summary: RunSummary
    records: list[IntelligenceRecord]
    positions: dict[str, tuple[str, int]] = field(default_factory=dict)


def latest_projects(batches: list[ArchiveBatch]) -> list[IntelligenceRecord]:
    latest = {}
    for batch in batches:
        for record in batch.records:
            position = batch.positions.get(record.id, (record.updated_at, 0))
            previous = latest.get(record.id)
            if previous is None or position >= previous[0]:
                latest[record.id] = position, record
    return [entry[1] for entry in latest.values()]


def nested_markdown(text: str, levels: int) -> list[str]:
    return ["#" * levels + line if line.startswith("#") else line for line in text.splitlines()]


def render_day(
    day: str, records: list[IntelligenceRecord], audits: list[AuditDetail],
    *, language: OutputLanguage, opened: bool, section: ContentSection = "all",
    evidence_records: list[IntelligenceRecord] | None = None,
) -> str:
    languages = {record.output_language or language for record in records}
    english = (next(iter(languages)) if len(languages) == 1 else language) == "en"
    title = ("Daily content" if english else "每日内容") if section == "all" else SECTION_NAMES[section][int(english)]
    cards = [make_article(record, language) for record in records]
    body = render_articles(cards) if cards else [("No verified entries." if english else "当日暂无已核验的项目。"), ""]
    return "\n".join([f"# {day} ProofVault {title}", "", *body,
                      *render_audit(evidence_records if evidence_records is not None else records,
                                    audits, opened=opened, english=english)]) + "\n"


class Archives:
    def __init__(self, audit: AuditStore, settings: SettingsStore, snapshots: SnapshotStore):
        self.audit = audit
        self.db = audit.db
        self.settings = settings
        self.snapshots = snapshots
        self.data_dir = self.db.path.parent

    @staticmethod
    def relative_path(day: str, section: ContentSection = "all") -> Path:
        base = Path("daily_archives")
        return (base / day[:7] if section == "all" else base / "sections" / section) / f"{day}.md"

    def invalidate(self) -> None:
        with self.db.transaction(write=True) as db:
            db.execute("INSERT OR IGNORE INTO archive_dirty SELECT DISTINCT local_date FROM archive_run_projects")
        self.dirty()

    def dirty(self, job_id: str | None = None) -> list[str]:
        with self.db.transaction() as db:
            if job_id is None:
                rows = db.execute("SELECT local_date FROM archive_dirty ORDER BY local_date").fetchall()
            else:
                rows = db.execute(
                    """SELECT local_date FROM archive_run_projects WHERE job_id = ?
                       UNION SELECT a.local_date FROM audit_runs a JOIN archive_dirty d USING(local_date) WHERE a.job_id = ?
                       ORDER BY local_date""", (job_id, job_id),
                ).fetchall()
        days = [row[0] for row in rows]
        for day in days:
            self.sync(day)
        return days

    def sync(self, day: str, *, section: ContentSection = "all") -> bool:
        path = self.data_dir / self.relative_path(day, section)
        config = self.settings.read()
        redactor = Redactor(config)
        try:
            # Commit the dirty flag only after all generated files agree with the same SQLite snapshot.
            with self.db.transaction(write=True) as db:
                dirty = db.execute("SELECT 1 FROM archive_dirty WHERE local_date = ?", (day,)).fetchone()
                if not dirty and section != "awards" and path.is_file():
                    return True
                batches = self._batches(db, day)
                if not batches:
                    return False
                audits = [self.audit._detail(db, row) for row in self.audit.run_rows(db, day)]
                keys = ("all", *DEFAULT_SECTIONS) if dirty or section == "all" else (section,)
                for key in keys:
                    chosen, records = self.select(batches, key)
                    document = self.data_dir / self.relative_path(day, key)
                    if key == "awards" and any(folder.is_symlink() for folder in list(document.parents)[:3]):
                        raise OSError("赛事分章目录包含符号链接")
                    if not records:
                        if key == "awards":
                            document.unlink(missing_ok=True)
                        continue
                    visible = self.relevant_audits(audits, chosen, key)
                    markdown = redactor.text(render_day(
                        day, records, visible, language=config.output_language, opened=config.audit_default_expanded,
                        section=key, evidence_records=[record for batch in chosen for record in batch.records],
                    ))
                    existing = document.is_file() and not document.is_symlink()
                    if dirty or not existing or document.read_bytes() != markdown.encode("utf-8"):
                        document.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        write_text_atomically(document, markdown)
                if dirty:
                    db.execute("DELETE FROM archive_dirty WHERE local_date = ?", (day,))
                return path.is_file()
        except OSError as error:
            LOGGER.warning("每日归档 %s 暂未生成（%s）", day, type(error).__name__)
            return False

    @staticmethod
    def select(batches: list[ArchiveBatch], section: ContentSection) -> tuple[list[ArchiveBatch], list[IntelligenceRecord]]:
        chosen = []
        for batch in batches:
            rows = [record for record in batch.records if section == "all" or record.section == section]
            if rows:
                chosen.append(ArchiveBatch(batch.summary, rows, batch.positions))
        return chosen, latest_projects(chosen)

    @staticmethod
    def relevant_audits(audits: list[AuditDetail], batches: list[ArchiveBatch], section: ContentSection) -> list[AuditDetail]:
        if section == "all":
            return audits
        records_by_job = {batch.summary.job_id: batch.records for batch in batches}
        visible = []
        for entry in audits:
            records = records_by_job.get(entry.summary.job_id)
            if not records:
                continue
            if section == "awards":
                ids = {record.id for record in records}
                urls = {urldefrag(source.url).url for record in records for source in record.sources}
                entry = entry.model_copy(update={
                    "ai_audits": [item for item in entry.ai_audits if item.project_id in ids],
                    "url_logs": [item for item in entry.url_logs if urldefrag(item.url).url in urls],
                })
            visible.append(entry)
        return visible

    def batches(self, day: str) -> list[ArchiveBatch]:
        with self.db.transaction() as db:
            return self._batches(db, day)

    def _batches(self, db: sqlite3.Connection, day: str) -> list[ArchiveBatch]:
        records = defaultdict(list)
        positions = defaultdict(dict)
        for item in db.execute(
            """SELECT rowid, job_id, project_id, record_json, saved_at FROM archive_run_projects WHERE local_date = ?
               ORDER BY saved_at, rowid""", (day,),
        ):
            record = IntelligenceRecord.model_validate_json(item["record_json"])
            records[item["job_id"]].append(classified_record(record, self.snapshots))
            positions[item["job_id"]][item["project_id"]] = item["saved_at"], item["rowid"]
        rows = db.execute(
            """SELECT a.* FROM audit_runs a WHERE EXISTS (
                   SELECT 1 FROM archive_run_projects p WHERE p.job_id = a.job_id AND p.local_date = ?
               ) ORDER BY a.started_utc, a.rowid""", (day,),
        )
        return [
            ArchiveBatch(self.audit.populate(db, row), records[row["job_id"]], positions[row["job_id"]])
            for row in rows
        ]

    @staticmethod
    def _index_rows(db: sqlite3.Connection) -> list[sqlite3.Row]:
        return db.execute(
            """WITH latest AS (
                   SELECT local_date, project_id, region, ROW_NUMBER() OVER (
                       PARTITION BY local_date, project_id ORDER BY saved_at DESC, rowid DESC
                   ) AS position FROM archive_run_projects
               ), runs AS (
                   SELECT local_date, COUNT(DISTINCT job_id) AS run_count, MAX(saved_at) AS stamp
                   FROM archive_run_projects GROUP BY local_date
               )
               SELECT local_date, COUNT(*) AS project_count, SUM(region = 'cn') AS cn_count,
                      SUM(region = 'global') AS global_count, json_group_array(project_id) AS project_ids,
                      run_count, stamp
               FROM latest JOIN runs USING (local_date) WHERE position = 1
               GROUP BY local_date ORDER BY local_date DESC""",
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

    def get(self, day: str, section: ContentSection = "all") -> DailyDetail | None:
        if not self.sync(day, section=section):
            return None
        relative = self.relative_path(day, section)
        config = self.settings.read()
        redactor = Redactor(config)
        with self.db.transaction() as db:
            batches, records = self.select(self._batches(db, day), section)
            if not records:
                return None
            path = self.data_dir / relative
            if not path.is_file():
                return None
            markdown = path.read_text(encoding="utf-8")
            audit_rows = self.audit.run_rows(db, day)
            runs = [self.audit.populate(db, row) for row in audit_rows]
        ids = {batch.summary.job_id for batch in batches}
        if section != "all":
            runs = [run for run in runs if run.job_id in ids]
        articles = [make_article(record, config.output_language) for record in records]
        languages = {record.output_language or config.output_language for record in records}
        return DailyDetail(
            date=day, md_path=relative.as_posix(),
            updated_at=max(batch.summary.finished_at or batch.summary.started_at for batch in batches),
            project_count=len(records), run_count=len(batches), project_ids=sorted(record.id for record in records),
            markdown=markdown, articles=[type(card).model_validate(redactor.data(card.model_dump())) for card in articles],
            runs=runs, archive_language=next(iter(languages)) if len(languages) == 1 else "original",
            archive_sections=[key for key in DEFAULT_SECTIONS if any(record.section == key for record in records)],
        )

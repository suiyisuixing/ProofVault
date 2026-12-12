import json
import logging
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urldefrag

from app.analytics.noise_filter import RepositorySet, known_documentation, project_category
from app.analytics.project_trust import project_trust, workspace_award_review
from app.archives.models import DailyDetail, DailyIndex, DailySummary
from app.archives.rendering import make_article, render_articles, render_audit
from app.audit.models import AuditDetail, RunSummary
from app.audit.store import AuditStore, Redactor
from app.config import SettingsStore
from app.editorial import SECTION_NAMES, classified_record
from app.filesystem import write_text_atomically
from app.provenance_gate import SnapshotStore
from app.research.store import ResearchStore
from app.schemas import DEFAULT_SECTIONS, ConcreteSection, ContentSection, IntelligenceRecord, OutputLanguage, RegionScope

LOGGER = logging.getLogger(__name__)


@dataclass
class ArchiveBatch:
    summary: RunSummary
    records: list[IntelligenceRecord]
    positions: dict[str, tuple[str, int]] = field(default_factory=dict)


# Earlier collectors used the bare ID; section-aware collectors append the section to that same digest.
COLLECT_ID = re.compile(r"(collect-[0-9a-f]{24})(?:-(?:papers|awards|github))?")


def collect_base_id(project_id: str) -> str:
    match = COLLECT_ID.fullmatch(project_id)
    return match[1] if match else project_id


def article_key(record: IntelligenceRecord) -> tuple[str, str | None]:
    return collect_base_id(record.id), record.section


def latest_projects(batches: list[ArchiveBatch]) -> list[IntelligenceRecord]:
    latest = {}
    for batch in batches:
        for record in batch.records:
            position = batch.positions.get(record.id, (record.updated_at, 0))
            previous = latest.get(record.id)
            if previous is None or position >= previous[0]:
                latest[record.id] = position, record
    articles = {}
    for position, record in latest.values():
        key = article_key(record)
        if key not in articles or position >= articles[key][0]:
            articles[key] = position, record
    return [record for _, record in articles.values()]


@dataclass(frozen=True)
class ArchiveScope:
    section: ContentSection = "all"
    region: RegionScope = "all"
    sections: tuple[ConcreteSection, ...] | None = None
    project_ids: frozenset[str] = frozenset()
    early_research: bool = False
    documentation_repos: RepositorySet = frozenset()
    software_only: bool = False

    @property
    def filtered(self) -> bool:
        return (self.section != "all" or self.region != "all" or bool(self.project_ids) or self.early_research
                or self.software_only
                or (self.sections is not None and not set(DEFAULT_SECTIONS).issubset(self.sections)))

    def matches(self, record: IntelligenceRecord) -> bool:
        # The reader hides only known non-software items. Unknown tracks remain reviewable.
        if self.software_only and record.software_track == "other":
            return False
        if self.early_research and project_category(record, self.documentation_repos) != "early":
            return False
        if self.region != "all" and self.region != record.region:
            return False
        if self.project_ids and record.id not in self.project_ids:
            return False
        if self.section != "all":
            return record.section == self.section
        return self.sections is None or record.section is None or record.section in self.sections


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
        self.research = ResearchStore(self.db)
        self.data_dir = self.db.path.parent

    @staticmethod
    def relative_path(day: str, section: ContentSection = "all") -> Path:
        base = Path("daily_archives")
        return (base / day[:7] if section == "all" else base / "sections" / section) / f"{day}.md"

    def document(self, day: str, section: ContentSection = "all") -> Path:
        relative = self.relative_path(day, section)
        document = self.data_dir / relative
        if document.is_symlink() or any((self.data_dir / parent).is_symlink() for parent in relative.parents):
            raise OSError("归档路径包含符号链接")
        return document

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

    def sync(self, day: str, *, section: ContentSection = "all", strict: bool = False) -> bool:
        config = self.settings.read()
        redactor = Redactor(config)
        try:
            path = self.document(day, section)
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
                    chosen, records = self.select(batches, ArchiveScope(section=key))
                    document = self.document(day, key)
                    if not records:
                        if key != "all":
                            document.unlink(missing_ok=True)
                        continue
                    visible = self.relevant_audits(audits, chosen, filtered=key != "all")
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
            if strict:
                raise
            LOGGER.warning("每日归档 %s 暂未生成（%s）", day, type(error).__name__)
            return False

    @staticmethod
    def select(batches: list[ArchiveBatch], scope: ArchiveScope) -> tuple[list[ArchiveBatch], list[IntelligenceRecord]]:
        if scope.project_ids:
            batches = [ArchiveBatch(batch.summary, [r for r in batch.records if r.id in scope.project_ids],
                                    batch.positions) for batch in batches]
        records = [record for record in latest_projects(batches) if scope.matches(record)]
        if not scope.filtered:
            return batches, records
        ids = {record.id for record in records}
        articles = {article_key(record) for record in records}
        chosen = []
        for batch in batches:
            rows = [record for record in batch.records if scope.matches(record)
                    and (record.id in ids or article_key(record) in articles)]
            if rows:
                chosen.append(ArchiveBatch(batch.summary, rows, batch.positions))
        return chosen, records

    @staticmethod
    def relevant_audits(audits: list[AuditDetail], batches: list[ArchiveBatch], *, filtered: bool) -> list[AuditDetail]:
        if not filtered:
            return audits
        records_by_job = {batch.summary.job_id: batch.records for batch in batches}
        visible = []
        for entry in audits:
            records = records_by_job.get(entry.summary.job_id)
            if not records:
                continue
            ids = {record.id for record in records}
            urls = {urldefrag(source.url).url for record in records for source in record.sources}
            visible.append(entry.model_copy(update={
                "ai_audits": [item for item in entry.ai_audits if item.project_id in ids],
                "url_logs": [item for item in entry.url_logs if urldefrag(item.url).url in urls],
            }))
        return visible

    def dates(self) -> list[str]:
        with self.db.transaction() as db:
            return [row[0] for row in db.execute(
                "SELECT DISTINCT local_date FROM archive_run_projects ORDER BY local_date DESC"
            )]

    def batches(self, day: str) -> list[ArchiveBatch]:
        with self.db.transaction() as db:
            return self._batches(db, day)

    def _batches(self, db: sqlite3.Connection, day: str) -> list[ArchiveBatch]:
        records = defaultdict(list)
        positions = defaultdict(dict)
        reviews = {}
        for item in db.execute(
            """SELECT rowid, job_id, project_id, record_json, saved_at FROM archive_run_projects WHERE local_date = ?
               ORDER BY saved_at, rowid""", (day,),
        ):
            record = IntelligenceRecord.model_validate_json(item["record_json"])
            record = classified_record(record, self.snapshots)
            now = self.audit.clock()
            if record.award.tier and record.id not in reviews:
                research = self.research.get(record.id)
                review = self.research.projected_item(research, self.snapshots, now=now) if research else None
                if not review or not review.award_date:
                    review = workspace_award_review(db, record, self.snapshots) or review
                reviews[record.id] = review
            records[item["job_id"]].append(project_trust(record, self.snapshots, now=now, review=reviews.get(record.id)))
            positions[item["job_id"]][record.id] = item["saved_at"], item["rowid"]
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
               ), run_days AS (
                   SELECT local_date, job_id FROM archive_run_projects
                   UNION SELECT local_date, job_id FROM audit_runs
               ), runs AS (
                   SELECT d.local_date, COUNT(*) AS run_count,
                          MAX(COALESCE(NULLIF(json_extract(a.summary_json, '$.finishedAt'), ''),
                                       json_extract(a.summary_json, '$.startedAt'))) AS stamp
                   FROM run_days d JOIN audit_runs a USING (job_id) GROUP BY d.local_date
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

    def list(self, scope: ArchiveScope = ArchiveScope()) -> DailyIndex:
        self.dirty()
        with self.db.transaction() as db:
            rows = self._index_rows(db)
            if scope.early_research:
                scope = replace(scope, documentation_repos=known_documentation(db))
        items = []
        for row in rows:
            summary = self._summary(row)
            if not summary:
                continue
            bases = {collect_base_id(project_id) for project_id in summary.project_ids}
            if scope.filtered or len(bases) < len(summary.project_ids):
                batches, records = self.select(self.batches(summary.date), scope)
                if not records:
                    continue
                summary = summary.model_copy(update={
                    "project_count": len(records),
                    "cn_count": sum(record.region == "cn" for record in records),
                    "global_count": sum(record.region == "global" for record in records),
                    "project_ids": sorted(record.id for record in records),
                    "run_count": len(batches) if scope.filtered else summary.run_count,
                    "last_run_at": (max(batch.summary.finished_at or batch.summary.started_at for batch in batches)
                                    if scope.filtered else summary.last_run_at),
                })
            items.append(summary)
        return DailyIndex(archive_dir=str(self.data_dir / "daily_archives"), items=items)

    def get(self, day: str, section: ContentSection = "all", *, region: RegionScope = "all",
            sections: tuple[ConcreteSection, ...] | None = None, strict: bool = False,
            early_research: bool = False, software_only: bool = False) -> DailyDetail | None:
        scope = ArchiveScope(section, region, sections, early_research=early_research, software_only=software_only)
        if not self.sync(day, section=section, strict=strict):
            return None
        relative = self.relative_path(day, section)
        config = self.settings.read()
        redactor = Redactor(config)
        with self.db.transaction() as db:
            scope = replace(scope, documentation_repos=known_documentation(db))
            batches, records = self.select(self._batches(db, day), scope)
            if not records:
                return None
            audit_rows = self.audit.run_rows(db, day)
            audits = self.relevant_audits([self.audit._detail(db, row) for row in audit_rows],
                                         batches, filtered=scope.filtered)
            markdown = redactor.text(render_day(
                day, records, audits, language=config.output_language, opened=config.audit_default_expanded,
                section=section, evidence_records=[record for batch in batches for record in batch.records],
            ))
            runs = [entry.summary for entry in audits]
            # Watch membership is live metadata. Never serialize notes into a dated archive.
            project_ids = sorted(record.id for record in records)
            watched_ids = [row[0] for row in db.execute(
                """SELECT id FROM workspace_entries
                   WHERE watched=1 AND id IN (SELECT value FROM json_each(?)) ORDER BY id""",
                (json.dumps(project_ids),),
            )]
        articles = [make_article(record, config.output_language, scope.documentation_repos) for record in records]
        languages = {record.output_language or config.output_language for record in records}
        return DailyDetail(
            date=day, md_path=relative.as_posix(),
            updated_at=max(run.finished_at or run.started_at for run in runs),
            project_count=len(records), run_count=len(runs), project_ids=project_ids, watched_project_ids=watched_ids,
            markdown=markdown, articles=[type(card).model_validate(redactor.data(card.model_dump())) for card in articles],
            runs=runs, archive_language=next(iter(languages)) if len(languages) == 1 else "original",
            archive_sections=[key for key in DEFAULT_SECTIONS if any(record.section == key for record in records)],
        )

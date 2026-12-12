import json
import sqlite3
from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.analytics.noise_filter import RepositorySet, known_documentation, project_category
from app.analytics.project_trust import project_trust, workspace_award_review
from app.archives.service import Archives
from app.audit.store import AuditStore, Redactor, RunProject
from app.config import SettingsStore
from app.connectors.papers import version_number
from app.db.database import Database
from app.db.entity_merge import combine_project, project_name_key, project_repo_key
from app.editorial import classified_record
from app.leaderboard.store import observe_project
from app.local_time import system_zone
from app.obsidian.service import Obsidian
from app.provenance_gate import (
    SnapshotStore,
    iso_utc,
    normalize_text,
    parse_timestamp,
    validate_record,
)
from app.research.store import ResearchStore
from app.schemas import (
    ALL_TOPICS,
    REGION_LABELS,
    CollectJob,
    CollectJobCreate,
    MAX_UPDATE_ITEMS,
    ContentSection,
    CurationPatch,
    IntelligenceRecord,
    JobEvent,
    ProjectsResponse,
    ProjectSort,
    RegionCounts,
    RegionScope,
    ScheduleCreate,
    SchedulePatch,
    ScheduleRule,
)

SORT_ORDER = {
    "updated": "updated_at DESC, id",
    "stars": "stars DESC, updated_at DESC, id",
    "year": "award_year DESC, updated_at DESC, id",
}



@dataclass(frozen=True)
class ScheduleDispatch:
    job_id: str
    created: bool


class Repository:
    def __init__(
        self, db: Database, snapshots: SnapshotStore, *, clock: Callable[[], datetime] | None = None,
        settings: SettingsStore | None = None,
    ):
        self.db = db
        self.snapshots = snapshots
        zone = system_zone()
        self.clock = clock or (lambda: datetime.now(zone))
        self.settings = settings or SettingsStore(db.path.parent)
        self.audit = AuditStore(db, self.clock)
        self.archives = Archives(self.audit, self.settings, self.snapshots)
        self.research = ResearchStore(db)
        self.obsidian = Obsidian(self.archives)

    def finish_archives(self, job_id: str, *, success: bool) -> None:
        days = self.archives.dirty(job_id)
        if success:
            self.obsidian.auto_sync(days)

    def local_day(self, timestamp: str) -> str:
        try:
            return parse_timestamp(timestamp).astimezone(self.clock().tzinfo).date().isoformat()
        except (ValueError, OverflowError, TypeError):
            return ""

    def health_counts(self) -> tuple[int, int]:
        with self.db.transaction() as db:
            projects, schedules = db.execute(
                """
                SELECT (SELECT COUNT(*) FROM projects),
                       (SELECT COUNT(*) FROM schedules WHERE enabled = 1)
                """
            ).fetchone()
        return projects, schedules

    def upsert_project(
        self,
        record: IntelligenceRecord,
        *,
        captures: Mapping[str, str] | None = None,
        awarded_at: str | None = None,
        run: RunProject | None = None,
    ) -> IntelligenceRecord:
        record = IntelligenceRecord.model_validate(record.model_dump())
        validate_record(record, self.snapshots, captures)
        with self.db.transaction(write=True) as db:
            row = db.execute(
                "SELECT record_json, awarded_at FROM projects WHERE id = ?", (record.id,)
            ).fetchone()
            if row:
                previous = IntelligenceRecord.model_validate_json(row["record_json"])
                record = record.model_copy(update={"created_at": previous.created_at, "curation": previous.curation})
                if awarded_at is None:
                    awarded_at = row["awarded_at"]
            else:
                record = record.model_copy(update={"created_at": ""})
            self._save_captures(record, captures)
            saved = self._write_project(db, record, awarded_at)
            observe_project(db, record, captures, self.clock())
            if run:
                self.audit.link_project(db, run, saved, row is None)
            return saved

    def merge_project(
        self, record: IntelligenceRecord, *, captures: Mapping[str, str] | None = None,
        refresh_prose: Set[str] = frozenset(),
        run: RunProject | None = None,
        separate_section: bool = False,
    ) -> tuple[IntelligenceRecord, bool]:
        """Resolve identities and write the combined evidence under one SQLite writer lock."""
        record = IntelligenceRecord.model_validate(record.model_dump())
        validate_record(record, self.snapshots, captures)
        with self.db.transaction(write=True) as db:
            if record.paper:
                return self._merge_paper(db, record, captures, run)
            db.create_function("project_name_key", 1, project_name_key, deterministic=True)
            db.create_function("project_repo_key", 1, project_repo_key, deterministic=True)
            incoming_repo = project_repo_key(record.github.url)
            incoming_name = project_name_key(record.name)
            rows = db.execute(
                """
                SELECT id, record_json, awarded_at,
                       project_repo_key(json_extract(record_json, '$.github.url')) AS repo_key
                FROM projects
                WHERE json_type(record_json, '$.paper') IS NOT 'object' AND (
                    id = ? OR (? != '' AND repo_key = ?)
                    OR (length(?) >= 2 AND project_name_key(json_extract(record_json, '$.name')) = ?))
                ORDER BY rowid
                """,
                (record.id, incoming_repo, incoming_repo, incoming_name, incoming_name),
            ).fetchall()
            rows = [row for row in rows if row["id"] == record.id or not row["id"].startswith("research-award-")]
            if separate_section:
                record = classified_record(record, self.snapshots, captures)
                rows = [row for row in rows if row["id"] == record.id or
                        classified_record(IntelligenceRecord.model_validate_json(row["record_json"]),
                                          self.snapshots).section == record.section]
            known = {row["repo_key"] for row in rows if row["repo_key"]}
            matches = [
                row for row in rows
                if row["id"] == record.id
                or (incoming_repo and row["repo_key"] in {"", incoming_repo})
                or (not incoming_repo and (len(known) <= 1 or not row["repo_key"]))
            ]
            self._save_captures(record, captures)
            observe_project(db, record, captures, self.clock())
            if not matches:
                new = record.model_copy(update={"created_at": ""})
                saved = self._write_project(db, new, None)
                if run:
                    self.audit.link_project(db, run, saved, True)
                return saved, True
            primary, *duplicates = matches
            combined = IntelligenceRecord.model_validate_json(primary["record_json"])
            award_date = primary["awarded_at"]
            for row in duplicates:
                other = IntelligenceRecord.model_validate_json(row["record_json"])
                combined = combine_project(combined, other, self.snapshots)
                award_date = award_date or row["awarded_at"]
            combined = combine_project(combined, record, self.snapshots)
            if refresh_prose:
                fields = {field: getattr(record, field) for field in ("summary", "subtitle") if field in refresh_prose}
                if "summary" in fields:
                    fields["summary_origin"] = record.summary_origin
                combined = combined.model_copy(update=fields)
            validate_record(combined, self.snapshots)
            combined = self._write_project(db, combined, award_date)
            if run:
                self.audit.link_project(db, run, combined, False)
            for row in duplicates:
                db.execute(
                    """UPDATE OR IGNORE archive_run_projects SET project_id = ? WHERE project_id = ?""",
                    (combined.id, row["id"]),
                )
                db.execute("UPDATE audit_ai_logs SET project_id = ? WHERE project_id = ?",
                           (combined.id, row["id"]))
            db.executemany("DELETE FROM projects WHERE id = ?", ((row["id"],) for row in duplicates))
            return combined, False

    def _merge_paper(
        self, db: sqlite3.Connection, record: IntelligenceRecord, captures: Mapping[str, str] | None,
        run: RunProject | None,
    ) -> tuple[IntelligenceRecord, bool]:
        row = db.execute("SELECT record_json FROM projects WHERE id = ?", (record.id,)).fetchone()
        old = IntelligenceRecord.model_validate_json(row[0]) if row else None
        paper = record.paper
        previous = old.paper if old else None
        self._save_captures(record, captures)
        if previous and (version_number(previous.version), previous.updated_at) > (
            version_number(paper.version), paper.updated_at
        ):
            saved = old
        else:
            if previous and version_number(previous.version) < version_number(paper.version):
                paper.previous_version = previous.version or paper.previous_version
            elif previous and previous.version == paper.version:
                paper.previous_version = previous.previous_version
            if paper.is_updated:
                change = f"{paper.previous_version} → {paper.version} 版本迭代"
                paper.revision_note = f"{change}：{paper.revision_note}" if paper.revision_note else change
            record = record.model_copy(update={"created_at": old.created_at, "curation": old.curation} if old else {})
            saved = self._write_project(db, record, None)
        if run:
            self.audit.link_project(db, run, saved, old is None)
        return saved, old is None

    def _save_captures(
        self, record: IntelligenceRecord, captures: Mapping[str, str] | None,
    ) -> None:
        if captures:
            for url in dict.fromkeys(source.url for source in record.sources):
                if url in captures:
                    self.snapshots.save_snapshot(url, captures[url])

    def _write_project(
        self, db: sqlite3.Connection, record: IntelligenceRecord, exact_award_date: str | None,
    ) -> IntelligenceRecord:
        record = classified_record(record, self.snapshots)
        now = self.clock().astimezone(UTC)
        stamp = iso_utc(now)
        record = record.model_copy(update={
            "region_label": REGION_LABELS[record.region],
            "created_at": record.created_at or stamp,
            "updated_at": stamp,
        })
        record = project_trust(record, self.snapshots, now=now)
        github = record.github
        year = record.award.year
        sort_year = int(year) if len(year) == 4 and year.isascii() and year.isdigit() else 0
        db.execute(
            """
            INSERT INTO projects (
                id, record_json, region, topic, post_award_active, stars,
                award_year, awarded_at, updated_at, search_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                record_json = excluded.record_json,
                region = excluded.region,
                topic = excluded.topic,
                post_award_active = excluded.post_award_active,
                stars = excluded.stars,
                award_year = excluded.award_year,
                awarded_at = excluded.awarded_at,
                updated_at = excluded.updated_at,
                search_text = excluded.search_text
            """,
            (
                record.id, record.model_dump_json(by_alias=True), record.region, record.topic,
                github.post_award_active, github.stars, sort_year, record.award_date or exact_award_date,
                record.updated_at, self._search_text(record),
            ),
        )
        return record

    def _present_project(self, data: str | IntelligenceRecord) -> IntelligenceRecord:
        record = IntelligenceRecord.model_validate_json(data) if isinstance(data, str) else data
        record = classified_record(record, self.snapshots)
        now = self.clock()
        research = self.research.get(record.id) if record.award.tier else None
        review = self.research.projected_item(research, self.snapshots, now=now) if research else None
        if record.award.tier and (not review or not review.award_date):
            with self.db.transaction() as db:
                review = workspace_award_review(db, record, self.snapshots) or review
        return project_trust(record, self.snapshots, now=now, review=review)

    @staticmethod
    def _search_text(record: IntelligenceRecord) -> str:
        fields = [
            record.name, record.subtitle, record.summary, record.topic, record.award.event,
            record.award.short_event, record.award.track, record.award.tier, record.award.org,
            record.github.repo, record.editorial_title, record.editorial_body,
            record.paper.arxiv_id if record.paper else "", *record.github.stack, *(source.quote for source in record.sources),
        ]
        return "\n".join(normalize_text(field).casefold() for field in fields)

    def documentation_repos(self) -> RepositorySet:
        with self.db.transaction() as db:
            return known_documentation(db)

    def list_projects(
        self,
        *,
        region: RegionScope = "all",
        topic: str = "",
        q: str = "",
        only_active: bool = False,
        sort: ProjectSort = "updated",
        dates: list[str] | None = None,
        section: ContentSection = "all",
        early_research: bool = False,
    ) -> ProjectsResponse:
        conditions: list[str] = []
        params: list[str] = []
        where_dates = ""
        date_args: tuple[str, ...] = ()
        if dates:
            where_dates = """(pv_local_date(updated_at) IN (SELECT value FROM json_each(?))
                OR pv_local_date(json_extract(record_json, '$.createdAt')) IN (SELECT value FROM json_each(?))
                OR EXISTS (SELECT 1 FROM archive_run_projects p WHERE p.project_id = projects.id
                           AND p.local_date IN (SELECT value FROM json_each(?))))"""
            date_args = (json.dumps(dates),) * 3
            conditions.append(where_dates)
            params.extend(date_args)
        if region != "all":
            conditions.append("region = ?")
            params.append(region)
        if topic and topic != ALL_TOPICS:
            conditions.append("topic = ?")
            params.append(topic)
        keyword = normalize_text(q.replace("\x00", "")).casefold()
        if len(keyword) >= 3:
            conditions.append("rowid IN (SELECT rowid FROM projects_fts WHERE projects_fts MATCH ?)")
            escaped = keyword.replace('"', '""')
            params.append(f'"{escaped}"')
        elif keyword:
            conditions.append("instr(search_text, ?) > 0")
            params.append(keyword)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""

        with self.db.transaction() as db:
            if dates:
                db.create_function("pv_local_date", 1, self.local_day)
            rows = db.execute(
                f"SELECT record_json FROM projects{where} ORDER BY {SORT_ORDER[sort]}", params
            ).fetchall()
            count_where = " WHERE " + where_dates if dates else ""
            counts = dict(db.execute(
                f"SELECT region, COUNT(*) FROM projects{count_where} GROUP BY region", date_args,
            ))
            topics = db.execute(
                f"""
                SELECT DISTINCT topic FROM projects
                WHERE topic NOT IN ('', ?) {"AND " + where_dates if dates else ""}
                ORDER BY topic COLLATE NOCASE, topic
                """,
                (ALL_TOPICS, *date_args),
            ).fetchall()
        items = [self._present_project(row[0]) for row in rows]
        if only_active:
            items = [item for item in items if item.vitality == "recent_post_award_maintenance"]
        if section != "all":
            items = [item for item in items if item.section == section]
        if early_research:
            docs = self.documentation_repos()
            items = [item for item in items if project_category(item, docs) == "early"]
        return ProjectsResponse(
            items=items,
            total=len(items),
            counts=RegionCounts(all=sum(counts.values()), cn=counts.get("cn", 0),
                                global_=counts.get("global", 0)),
            topics=[ALL_TOPICS, *(row[0] for row in topics)],
        )

    def get_project(self, project_id: str) -> IntelligenceRecord | None:
        with self.db.transaction() as db:
            row = db.execute(
                "SELECT record_json FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return self._present_project(row[0]) if row else None

    def patch_curation(self, project_id: str, patch: CurationPatch) -> IntelligenceRecord | None:
        changes = patch.model_dump(exclude_unset=True, exclude_none=True)
        with self.db.transaction(write=True) as db:
            row = db.execute(
                "SELECT record_json FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if row is None:
                return None
            record = IntelligenceRecord.model_validate_json(row[0])
            curation = record.curation.model_copy(update=changes)
            if curation != record.curation:
                record.curation = curation
                record.updated_at = iso_utc(datetime.now(UTC))
                db.execute(
                    "UPDATE projects SET record_json = ?, updated_at = ? WHERE id = ?",
                    (record.model_dump_json(by_alias=True), record.updated_at, project_id),
                )
            return self._present_project(record)

    def delete_project(self, project_id: str) -> bool:
        with self.db.transaction(write=True) as db:
            return db.execute("DELETE FROM projects WHERE id = ?", (project_id,)).rowcount == 1

    def projects_for_export(self, project_ids: list[str]) -> list[IntelligenceRecord]:
        with self.db.transaction() as db:
            if project_ids:
                rows = db.execute(
                    """
                    SELECT p.record_json FROM projects AS p JOIN (
                        SELECT value AS id, MIN(key) AS position
                        FROM json_each(?) GROUP BY value
                    ) AS requested USING (id) ORDER BY requested.position
                    """,
                    (json.dumps(project_ids),),
                ).fetchall()
            else:
                rows = db.execute("SELECT record_json FROM projects ORDER BY updated_at DESC, id").fetchall()
        return [self._present_project(row[0]) for row in rows]

    def list_schedules(self) -> list[ScheduleRule]:
        with self.db.transaction() as db:
            rows = db.execute("""
                SELECT rule_json, COALESCE(last_success_at, '') AS last_success_at
                FROM schedules LEFT JOIN schedule_progress ON schedule_progress.schedule_id = schedules.id
                ORDER BY schedules.rowid
            """).fetchall()
        return [ScheduleRule.model_validate_json(row["rule_json"]).model_copy(
            update={"last_success_at": row["last_success_at"]},
        ) for row in rows]

    def create_schedule(self, payload: ScheduleCreate) -> ScheduleRule:
        rule = ScheduleRule(id=f"sched_{uuid4().hex}", **payload.model_dump())
        with self.db.transaction(write=True) as db:
            self._insert_schedule(db, rule)
            self._initial_schedule_progress(db, rule.id, self.clock())
        return rule

    def seed_default_schedules(self, rules: tuple[ScheduleRule, ...]) -> None:
        with self.db.transaction(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS app_metadata (key TEXT PRIMARY KEY NOT NULL)")
            first = db.execute(
                "INSERT OR IGNORE INTO app_metadata(key) VALUES ('default_schedules_initialized')"
            ).rowcount
            if first and db.execute("SELECT 1 FROM schedules LIMIT 1").fetchone() is None:
                for rule in rules:
                    self._insert_schedule(db, rule)
                    self._initial_schedule_progress(db, rule.id, self.clock())

    @staticmethod
    def _insert_schedule(db: sqlite3.Connection, rule: ScheduleRule) -> None:
        db.execute(
            "INSERT INTO schedules(id, enabled, rule_json) VALUES (?, ?, ?)",
            (rule.id, rule.enabled, rule.model_dump_json(by_alias=True)),
        )

    def patch_schedule(self, schedule_id: str, patch: SchedulePatch) -> ScheduleRule | None:
        with self.db.transaction(write=True) as db:
            rule = self._load_schedule(db, schedule_id)
            if rule is None:
                return None
            updated = rule.model_copy(update=patch.model_dump(exclude_unset=True, exclude_none=True))
            now = self.clock()
            progress = self._initial_schedule_progress(db, schedule_id, now)
            if (updated.cron_expr, updated.enabled, updated.region, updated.topics) != (
                rule.cron_expr, rule.enabled, rule.region, rule.topics,
            ):
                db.execute(
                    """UPDATE schedule_progress
                       SET effective_at = ?, last_automatic_due_at = '', last_automatic_attempt_at = ''
                       WHERE schedule_id = ?""", (iso_utc(now), schedule_id),
                )
            self._update_schedule(db, updated)
            return updated.model_copy(update={"last_success_at": progress["last_success_at"]})

    def delete_schedule(self, schedule_id: str) -> bool:
        with self.db.transaction(write=True) as db:
            return db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,)).rowcount == 1

    @staticmethod
    def _load_schedule(db: sqlite3.Connection, schedule_id: str) -> ScheduleRule | None:
        row = db.execute("SELECT rule_json FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        return ScheduleRule.model_validate_json(row[0]) if row else None

    @staticmethod
    def _update_schedule(db: sqlite3.Connection, rule: ScheduleRule) -> None:
        db.execute(
            "UPDATE schedules SET enabled = ?, rule_json = ? WHERE id = ?",
            (rule.enabled, rule.model_dump_json(by_alias=True), rule.id),
        )

    @staticmethod
    def _initial_schedule_progress(db: sqlite3.Connection, schedule_id: str, now: datetime) -> sqlite3.Row:
        statement = "SELECT * FROM schedule_progress WHERE schedule_id = ?"
        if progress := db.execute(statement, (schedule_id,)).fetchone():
            return progress
        # Existing libraries have an attempt history but no schedule cursor.
        # Start at known history, or at this first observed launch for a new rule.
        previous = db.execute("""
            SELECT started_utc FROM collect_jobs JOIN audit_runs USING (job_id)
            WHERE schedule_id = ?
            ORDER BY started_utc DESC LIMIT 1
        """, (schedule_id,)).fetchone()
        finished = db.execute("""
            SELECT started_utc, json_extract(summary_json, '$.durationMs') AS elapsed
            FROM collect_jobs JOIN audit_runs USING (job_id)
            WHERE schedule_id = ? AND collect_jobs.status = 'done' AND audit_runs.status = 'done'
            ORDER BY started_utc DESC LIMIT 1
        """, (schedule_id,)).fetchone()
        last_success = iso_utc(parse_timestamp(finished["started_utc"])
                               + timedelta(milliseconds=finished["elapsed"] or 0)) if finished else ""
        db.execute("""
            INSERT INTO schedule_progress(schedule_id, effective_at, last_success_at) VALUES (?, ?, ?)
        """, (schedule_id, last_success or (previous["started_utc"] if previous else iso_utc(now)), last_success))
        return db.execute(statement, (schedule_id,)).fetchone()

    def start_job(self, payload: CollectJobCreate) -> CollectJob:
        default_fields = {"region", "max_items"} - payload.model_fields_set
        if default_fields:
            config = self.settings.read()
            defaults = {"region": config.default_region_scope, "max_items": config.default_update_max_items}
            payload = payload.model_copy(update={field: defaults[field] for field in default_fields})
        with self.db.transaction(write=True) as db:
            return self._insert_job(db, payload, schedule_id=None)

    def start_schedule_job(
        self, schedule_id: str, *, now: datetime, expected_cron: str | None = None,
        scheduled_for: datetime | None = None,
    ) -> ScheduleDispatch | None:
        with self.db.transaction(write=True) as db:
            rule = self._load_schedule(db, schedule_id)
            if rule is None or (expected_cron is not None and (not rule.enabled or expected_cron != rule.cron_expr)):
                return None
            running = db.execute(
                "SELECT job_id FROM collect_jobs WHERE schedule_id = ? AND status = 'running' LIMIT 1",
                (schedule_id,),
            ).fetchone()
            if running:
                return ScheduleDispatch(running["job_id"], created=False)
            progress = self._initial_schedule_progress(db, schedule_id, now)
            if scheduled_for is not None:
                due = iso_utc(scheduled_for)
                if due > iso_utc(now) or due <= max(progress["effective_at"], progress["last_success_at"]):
                    return None
                if (due == progress["last_automatic_due_at"]
                        and progress["last_automatic_attempt_at"] > iso_utc(now - timedelta(minutes=15))):
                    return None
                db.execute("""
                    UPDATE schedule_progress SET last_automatic_due_at = ?, last_automatic_attempt_at = ?
                    WHERE schedule_id = ?
                """, (due, iso_utc(now), schedule_id))
            config = self.settings.read()
            scope = config.default_region_scope if rule.region == "all" else rule.region
            topics = [term.strip() for term in rule.topics if term.strip() and term.strip() != ALL_TOPICS]
            payload = CollectJobCreate(mode="radar", region=scope, query="；".join(topics),
                                       max_items=config.default_update_max_items,
                                       section="all", language=config.output_language)
            job = self._insert_job(db, payload, schedule_id=rule.id)
            rule.last_run_at = now.strftime("%Y-%m-%d %H:%M")
            self._update_schedule(db, rule)
            return ScheduleDispatch(job.job_id, created=True)

    def _insert_job(
        self, db: sqlite3.Connection, payload: CollectJobCreate, schedule_id: str | None
    ) -> CollectJob:
        now = datetime.now(UTC)
        job = CollectJob(
            job_id=f"job_{now:%Y%m%d_%H%M%S}_{uuid4().hex[:12]}",
            mode=payload.mode,
            region=payload.region,
            query=Redactor(self.settings.read()).text(payload.query),
            created_at=iso_utc(now),
        )
        db.execute(
            """
            INSERT INTO collect_jobs(job_id, schedule_id, status, mode, region, query, max_items, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (job.job_id, schedule_id, job.status, job.mode, job.region, job.query,
             payload.max_items, job.created_at),
        )
        options = payload.model_dump(include={"section", "sections", "language"}, exclude_unset=True, exclude_none=True)
        db.execute("INSERT INTO collect_job_options VALUES (?, ?)", (job.job_id, json.dumps(options)))
        Repository._insert_event(
            db, JobEvent(job_id=job.job_id, step=1, stage="discover", status="running",
                         progress=0, message="已接收采集任务")
        )
        self.audit.start(db, job.job_id, payload.mode, payload.region, job.query)
        return job

    @staticmethod
    def _insert_event(db: sqlite3.Connection, event: JobEvent) -> None:
        db.execute(
            "INSERT INTO collect_events(job_id, event_json) VALUES (?, ?)",
            (event.job_id, event.model_dump_json(by_alias=True)),
        )

    def record_job_event(self, event: JobEvent) -> None:
        with self.db.transaction(write=True) as db:
            updated = db.execute(
                "UPDATE collect_jobs SET status = ? WHERE job_id = ? AND status = 'running'",
                (event.status, event.job_id),
            )
            if updated.rowcount == 1:
                self._insert_event(db, event)
                if event.status != "running":
                    self.audit.finish(db, event.job_id, event.status)
                if event.status == "done":
                    now = iso_utc(self.clock())
                    db.execute("""
                        UPDATE schedule_progress SET last_success_at = MAX(last_success_at, ?)
                        WHERE schedule_id = (SELECT schedule_id FROM collect_jobs WHERE job_id = ?)
                    """, (now, event.job_id))

    def fail_interrupted_jobs(self) -> None:
        with self.db.transaction(write=True) as db:
            jobs = db.execute("SELECT job_id FROM collect_jobs WHERE status = 'running'").fetchall()
            for row in jobs:
                self._insert_event(db, JobEvent(
                    job_id=row["job_id"], step=4, stage="verify_persist", status="failed",
                    progress=0, message="本地服务重启，采集任务中断",
                ))
            db.execute("UPDATE collect_jobs SET status = 'failed' WHERE status = 'running'")
            for row in db.execute("SELECT job_id FROM audit_runs WHERE status = 'running'").fetchall():
                self.audit.finish(db, row["job_id"], "failed")

    def list_jobs(self) -> list[CollectJob]:
        with self.db.transaction() as db:
            rows = db.execute(
                """
                SELECT job_id, status, mode, region, query, created_at FROM collect_jobs
                ORDER BY created_at DESC, job_id LIMIT 20
                """
            ).fetchall()
        return [CollectJob.model_validate(dict(row)) for row in rows]

    def job_request(self, job_id: str) -> CollectJobCreate | None:
        with self.db.transaction() as db:
            row = db.execute(
                """SELECT mode, region, query, max_items, options_json FROM collect_jobs
                   LEFT JOIN collect_job_options USING (job_id) WHERE job_id = ? AND status = 'running'""",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        values = dict(row)
        options = json.loads(values.pop("options_json") or "{}")
        # A pre-upgrade queued job can have a larger historical limit.
        values["max_items"] = min(values["max_items"], MAX_UPDATE_ITEMS)
        return CollectJobCreate.model_validate(values | options)

    def job_exists(self, job_id: str) -> bool:
        with self.db.transaction() as db:
            return db.execute(
                "SELECT 1 FROM collect_jobs WHERE job_id = ?", (job_id,)
            ).fetchone() is not None

    def job_events_after(self, job_id: str, cursor: int) -> list[tuple[int, JobEvent]]:
        with self.db.transaction() as db:
            rows = db.execute(
                """
                SELECT id, event_json FROM collect_events
                WHERE job_id = ? AND id > ? ORDER BY id
                """,
                (job_id, cursor),
            ).fetchall()
        return [(row[0], JobEvent.model_validate_json(row[1])) for row in rows]

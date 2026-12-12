import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA = """
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT NOT NULL UNIQUE,
    record_json TEXT NOT NULL CHECK (
        json_type(record_json, '$.sources') IS 'array'
        AND json_array_length(record_json, '$.sources') >= 1
    ),
    region TEXT NOT NULL CHECK (region IN ('cn', 'global')),
    topic TEXT NOT NULL,
    post_award_active INTEGER NOT NULL CHECK (post_award_active IN (0, 1)),
    stars INTEGER NOT NULL CHECK (stars >= 0),
    award_year INTEGER NOT NULL,
    awarded_at TEXT,
    updated_at TEXT NOT NULL,
    search_text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS projects_region_topic ON projects(region, topic);
CREATE INDEX IF NOT EXISTS projects_updated ON projects(updated_at DESC, id);

CREATE VIRTUAL TABLE IF NOT EXISTS projects_fts USING fts5(
    search_text, content='projects', content_rowid='rowid', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS projects_fts_insert AFTER INSERT ON projects BEGIN
    INSERT INTO projects_fts(rowid, search_text) VALUES (new.rowid, new.search_text);
END;
CREATE TRIGGER IF NOT EXISTS projects_fts_update AFTER UPDATE OF search_text ON projects
WHEN old.search_text != new.search_text BEGIN
    INSERT INTO projects_fts(projects_fts, rowid, search_text)
        VALUES ('delete', old.rowid, old.search_text);
    INSERT INTO projects_fts(rowid, search_text) VALUES (new.rowid, new.search_text);
END;
CREATE TRIGGER IF NOT EXISTS projects_fts_delete AFTER DELETE ON projects BEGIN
    INSERT INTO projects_fts(projects_fts, rowid, search_text)
        VALUES ('delete', old.rowid, old.search_text);
END;

CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    rule_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS collect_jobs (
    job_id TEXT PRIMARY KEY NOT NULL,
    schedule_id TEXT REFERENCES schedules(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    mode TEXT NOT NULL CHECK (mode IN ('radar', 'topic', 'target')),
    region TEXT NOT NULL CHECK (region IN ('all', 'cn', 'global')),
    query TEXT NOT NULL,
    max_items INTEGER NOT NULL CHECK (max_items > 0),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS collect_jobs_created ON collect_jobs(created_at DESC, job_id);
CREATE TABLE IF NOT EXISTS collect_events (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES collect_jobs(job_id) ON DELETE CASCADE,
    event_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS collect_events_job ON collect_events(job_id, id);

INSERT INTO projects_fts(projects_fts) VALUES ('rebuild');
PRAGMA user_version = 1;
COMMIT;
"""


PHASE05_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS audit_runs (
    job_id TEXT PRIMARY KEY NOT NULL,
    started_utc TEXT NOT NULL,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running','done','failed')),
    summary_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_runs_recent ON audit_runs(started_utc DESC, job_id);
CREATE INDEX IF NOT EXISTS audit_runs_date ON audit_runs(local_date, started_utc DESC);
CREATE TABLE IF NOT EXISTS audit_queries (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES audit_runs(job_id),
    query TEXT NOT NULL,
    UNIQUE (job_id, query)
);
CREATE TABLE IF NOT EXISTS audit_discovered (
    job_id TEXT NOT NULL REFERENCES audit_runs(job_id),
    url_key TEXT NOT NULL,
    PRIMARY KEY (job_id, url_key)
);
CREATE TABLE IF NOT EXISTS audit_url_logs (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES audit_runs(job_id),
    phase TEXT NOT NULL,
    url_key TEXT NOT NULL,
    log_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_url_job ON audit_url_logs(job_id, id);
CREATE INDEX IF NOT EXISTS audit_url_lookup ON audit_url_logs(job_id, phase, url_key, id);
CREATE TABLE IF NOT EXISTS audit_ai_logs (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES audit_runs(job_id),
    project_id TEXT NOT NULL,
    log_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_ai_job ON audit_ai_logs(job_id, id);
CREATE INDEX IF NOT EXISTS audit_ai_project ON audit_ai_logs(project_id, id);
CREATE TABLE IF NOT EXISTS archive_run_projects (
    job_id TEXT NOT NULL REFERENCES audit_runs(job_id),
    local_date TEXT NOT NULL,
    project_id TEXT NOT NULL,
    record_json TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    region TEXT NOT NULL,
    PRIMARY KEY (job_id, local_date, project_id)
);
CREATE INDEX IF NOT EXISTS archive_day_projects ON archive_run_projects(local_date, project_id, saved_at DESC);
CREATE INDEX IF NOT EXISTS archive_project_runs ON archive_run_projects(project_id, job_id);
CREATE TABLE IF NOT EXISTS archive_dirty (
    local_date TEXT PRIMARY KEY NOT NULL
);
CREATE TABLE IF NOT EXISTS github_star_observations (
    repo TEXT NOT NULL COLLATE NOCASE,
    stars INTEGER NOT NULL CHECK (stars >= 0),
    forks INTEGER NOT NULL CHECK (forks >= 0),
    observed_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (repo, observed_at)
);
CREATE TABLE IF NOT EXISTS github_leaderboard_cache (
    board TEXT NOT NULL,
    window TEXT NOT NULL,
    language TEXT NOT NULL COLLATE NOCASE,
    refreshed_at TEXT NOT NULL,
    snapshot_path TEXT NOT NULL,
    items_json TEXT NOT NULL,
    PRIMARY KEY (board, window, language)
);
COMMIT;
"""

ARCHIVE_FORMAT_VERSION = 10
CONTENT_SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS collect_job_options (
    job_id TEXT PRIMARY KEY NOT NULL REFERENCES collect_jobs(job_id) ON DELETE CASCADE,
    options_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_progress (
    schedule_id TEXT PRIMARY KEY NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
    effective_at TEXT NOT NULL,
    last_success_at TEXT NOT NULL DEFAULT '',
    last_automatic_due_at TEXT NOT NULL DEFAULT '',
    last_automatic_attempt_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS archive_format (version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS research_items (
    id TEXT PRIMARY KEY NOT NULL,
    captured_at TEXT NOT NULL,
    item_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_items_recent ON research_items(captured_at DESC, id);
CREATE TABLE IF NOT EXISTS research_sources (
    source TEXT PRIMARY KEY NOT NULL,
    status_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_observations (
    item_id TEXT NOT NULL REFERENCES research_items(id) ON DELETE CASCADE,
    repo_url TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    observation_json TEXT NOT NULL,
    PRIMARY KEY (item_id, repo_url, observed_at)
);
CREATE TABLE IF NOT EXISTS workspace_entries (
    id TEXT PRIMARY KEY NOT NULL,
    watched INTEGER NOT NULL CHECK (watched IN (0, 1)),
    due_at TEXT,
    entry_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS workspace_entries_due ON workspace_entries(watched, due_at);
CREATE TABLE IF NOT EXISTS workspace_observations (
    entry_id TEXT NOT NULL REFERENCES workspace_entries(id) ON DELETE CASCADE,
    observed_at TEXT NOT NULL,
    observation_json TEXT NOT NULL,
    PRIMARY KEY (entry_id, observed_at)
);
CREATE TABLE IF NOT EXISTS workspace_batches (
    id TEXT PRIMARY KEY NOT NULL,
    finished INTEGER NOT NULL DEFAULT 0,
    header_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_batch_rows (
    batch_id TEXT NOT NULL REFERENCES workspace_batches(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    pending INTEGER NOT NULL,
    row_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, position)
);
INSERT OR IGNORE INTO archive_dirty(local_date)
    SELECT DISTINCT local_date FROM archive_run_projects
    WHERE NOT EXISTS(SELECT 1 FROM archive_format WHERE version = {ARCHIVE_FORMAT_VERSION});
INSERT OR IGNORE INTO archive_format(version) VALUES ({ARCHIVE_FORMAT_VERSION});
COMMIT;
"""


class Database:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "proofvault.db"

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            journal_mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if journal_mode != "wal":
                raise RuntimeError("ProofVault 数据库无法启用 SQLite WAL")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                connection.executescript(SCHEMA)
            elif version != 1:
                raise RuntimeError(f"无法打开 ProofVault 数据库版本 {version}")
            # Additive tables also initialize on an existing v1 library.
            connection.executescript(PHASE05_SCHEMA)
            connection.executescript(CONTENT_SCHEMA)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection

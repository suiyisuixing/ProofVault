import sqlite3
from datetime import datetime, timedelta

from app.analytics.snapshot_diff import Observation, compare
from app.db.database import Database
from app.provenance_gate import ProvenanceError, SnapshotStore, iso_utc
from app.workspace.models import Entry, TrackingPatch


def lookup(db: sqlite3.Connection, key: str) -> Entry | None:
    row = db.execute("SELECT entry_json FROM workspace_entries WHERE id=?", (key,)).fetchone()
    return Entry.model_validate_json(row[0]) if row else None


def write(db: sqlite3.Connection, entry: Entry) -> None:
    db.execute(
        """
        INSERT INTO workspace_entries(id, watched, due_at, entry_json) VALUES (?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET watched=excluded.watched, due_at=excluded.due_at, entry_json=excluded.entry_json
        """, (entry.id, int(entry.watching), entry.next_check_at or None, entry.model_dump_json(by_alias=True)),
    )


def next_check(entry: Entry, now: datetime) -> str:
    if entry.watching and not entry.watch_paused and entry.interval_hours:
        return iso_utc(now + timedelta(hours=entry.interval_hours))
    return ""


class WorkspaceStore:
    def __init__(self, db: Database, snapshots: SnapshotStore):
        self.db = db
        self.snapshots = snapshots
        self.restore_legacy_watch_intent()

    def restore_legacy_watch_intent(self) -> None:
        with self.db.transaction(write=True) as db:
            rows = db.execute(
                """SELECT entry_json FROM workspace_entries
                   WHERE watched=0 AND json_extract(entry_json, '$.state')='watching'""",
            ).fetchall()
            for row in rows:
                entry = Entry.model_validate_json(row[0])
                entry.watching = True
                entry.watch_paused = bool(entry.interval_hours)
                entry.next_check_at = ""
                write(db, entry)

    def get(self, key: str) -> Entry | None:
        with self.db.transaction() as db:
            return lookup(db, key)

    def patch(self, initial: Entry, patch: TrackingPatch, now: datetime) -> Entry:
        with self.db.transaction(write=True) as db:
            old = lookup(db, initial.id) or initial
            entry = old.model_copy(update=patch.model_dump(exclude_none=True))
            if patch.watching is False:
                if entry.state == "watching":
                    entry.state = "review"
                entry.watch_paused = bool(entry.interval_hours)
            elif patch.state == "watching":
                entry.watching = True
            if entry.notes != old.notes:
                entry.notes_revision += 1
            changed_schedule = (
                entry.interval_hours != old.interval_hours or entry.watching != old.watching
                or entry.watch_paused != old.watch_paused
            )
            if changed_schedule:
                entry.next_check_at = next_check(entry, now)
            write(db, entry)
            return entry

    def watched(self) -> list[Entry]:
        with self.db.transaction() as db:
            rows = db.execute("SELECT entry_json FROM workspace_entries WHERE watched=1").fetchall()
        records = [Entry.model_validate_json(row[0]) for row in rows]
        return sorted(records, key=lambda item: (
            item.changes[0].observed_at if item.changes else "",
            item.changes[0].priority if item.changes else 0, item.last_checked_at, item.id,
        ), reverse=True)

    def due(self, now: datetime) -> bool:
        with self.db.transaction() as db:
            return db.execute(
                "SELECT 1 FROM workspace_entries WHERE watched=1 AND due_at<=? LIMIT 1", (iso_utc(now),),
            ).fetchone() is not None

    def claim_due(self, now: datetime, limit: int) -> list[Entry]:
        with self.db.transaction(write=True) as db:
            rows = db.execute(
                """SELECT entry_json FROM workspace_entries WHERE watched=1 AND due_at<=?
                   ORDER BY due_at LIMIT ?""", (iso_utc(now), limit),
            ).fetchall()
            entries = [Entry.model_validate_json(row[0]) for row in rows]
            for entry in entries:
                # Claim for a short retry window, even if the application stops mid-fetch.
                entry.next_check_at = iso_utc(now + timedelta(minutes=15))
                write(db, entry)
            return entries

    def save_refresh_failure(self, target: Entry, detail: str, started: datetime, now: datetime,
                             *, automatic: bool) -> None:
        with self.db.transaction(write=True) as db:
            entry = lookup(db, target.id)
            if not entry or not entry.watching or entry.watch_paused or entry.last_attempt_at > iso_utc(started):
                return
            if automatic and entry.next_check_at != target.next_check_at:
                return
            entry.last_attempt_at = iso_utc(now)
            entry.last_refresh_error = detail
            if automatic:
                entry.next_check_at = next_check(entry, now)
            write(db, entry)

    def read_blob(self, digest: str) -> bytes | None:
        try:
            return self.snapshots.read_blob(digest)
        except ProvenanceError:
            return None

    def save_report(self, initial: Entry, observation: Observation, now: datetime) -> Entry:
        with self.db.transaction(write=True) as db:
            current = lookup(db, initial.id)
            if current and current.last_checked_at >= observation.observed_at:
                return current
            entry = current or initial
            previous_rows = db.execute(
                """SELECT observation_json FROM workspace_observations WHERE entry_id=?
                   ORDER BY observed_at DESC LIMIT 2000""", (entry.id,),
            ).fetchall()
            history = [Observation.model_validate_json(row[0]) for row in previous_rows]
            changes = compare(observation, history, read_blob=self.read_blob)
            entry.title = initial.title
            entry.query = initial.query
            entry.report = initial.report
            entry.last_checked_at = observation.observed_at
            entry.last_attempt_at = iso_utc(now)
            entry.last_refresh_error = ""
            entry.next_check_at = next_check(entry, now)
            entry.changes = [*changes, *entry.changes][:60]
            write(db, entry)
            db.execute(
                "INSERT INTO workspace_observations(entry_id, observed_at, observation_json) VALUES (?, ?, ?)",
                (entry.id, observation.observed_at, observation.model_dump_json(by_alias=True)),
            )
            return entry

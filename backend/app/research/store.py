from datetime import datetime

from app.analytics.software_track import classify_software
from app.db.database import Database
from app.provenance_gate import ProvenanceError, SnapshotStore
from app.research.models import Observation, ResearchItem, SourceState
from app.research.signals import calculate_signals


class ResearchStore:
    def __init__(self, db: Database):
        self.db = db

    def list_items(self) -> list[ResearchItem]:
        with self.db.transaction() as db:
            rows = db.execute("SELECT item_json FROM research_items ORDER BY captured_at DESC, id").fetchall()
        return [ResearchItem.model_validate_json(row[0]) for row in rows]

    def get(self, key: str) -> ResearchItem | None:
        with self.db.transaction() as db:
            row = db.execute("SELECT item_json FROM research_items WHERE id = ?", (key,)).fetchone()
        return ResearchItem.model_validate_json(row[0]) if row else None

    def projected_item(self, item: ResearchItem, snapshots: SnapshotStore, *, now: datetime) -> ResearchItem:
        def has_snapshot(digest: str) -> bool:
            try:
                return bool(digest and snapshots.read_blob(digest))
            except ProvenanceError:
                return False

        proof_urls = {(proof.kind, proof.url.rstrip("/")) for proof in item.evidence
                      if proof.kind in {"repository", "demo"} and has_snapshot(proof.sha256)}
        associations = [
            link if link.status == "candidate" or (link.kind, link.url.rstrip("/")) in proof_urls else
            link.model_copy(update={"status": "candidate", "reason": "本地关联原文快照待复核"})
            for link in item.associations
        ]
        repo = next((link.url for link in associations if link.kind == "repository" and link.status == "verified"), "")
        observations = [sample for sample in self.observations(item.id, repo) if has_snapshot(sample.evidence_sha256)] if repo else []
        observations = [
            sample if all(has_snapshot(digest) for digest in sample.recent_commit_evidence) else
            sample.model_copy(update={"recent_commit_evidence": [], "activity_limits": [*sample.activity_limits, "提交原文快照待复核"]})
            for sample in observations
        ]
        item = item.model_copy(update={
            "associations": associations,
            "software_track": classify_software(item.title, item.track, item.description if item.status == "lead" else ""),
        })
        item.signals = calculate_signals(item, observations, now=now)
        return item

    def put(self, item: ResearchItem) -> None:
        with self.db.transaction(write=True) as db:
            db.execute(
                """
                INSERT INTO research_items(id, captured_at, item_json) VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET item_json = excluded.item_json
                """, (item.id, item.captured_at, item.model_dump_json(by_alias=True)),
            )

    def rekey_legacy_provisional(self, legacy_key: str, provisional_key: str) -> None:
        """Keep an older provisional card and its observations when a final card arrives."""
        with self.db.transaction(write=True) as db:
            row = db.execute("SELECT item_json FROM research_items WHERE id = ?", (legacy_key,)).fetchone()
            if not row:
                return
            legacy = ResearchItem.model_validate_json(row[0])
            if legacy.status != "provisional":
                return
            moved = legacy.model_copy(update={"id": provisional_key})
            current_row = db.execute("SELECT item_json FROM research_items WHERE id = ?", (provisional_key,)).fetchone()
            if current_row:
                current = ResearchItem.model_validate_json(current_row[0])
                evidence = {(item.url, item.sha256, item.anchor): item for item in [*legacy.evidence, *current.evidence]}
                associations = {item.url: item for item in [*legacy.associations, *current.associations]}
                moved = current.model_copy(update={
                    "captured_at": min(current.captured_at, legacy.captured_at),
                    "evidence": list(evidence.values()),
                    "associations": list(associations.values()),
                })
            db.execute(
                """INSERT INTO research_items(id, captured_at, item_json) VALUES (?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET captured_at = excluded.captured_at, item_json = excluded.item_json""",
                (moved.id, moved.captured_at, moved.model_dump_json(by_alias=True)),
            )
            db.execute(
                """INSERT OR IGNORE INTO research_observations(item_id, repo_url, observed_at, observation_json)
                   SELECT ?, repo_url, observed_at, observation_json FROM research_observations WHERE item_id = ?""",
                (provisional_key, legacy_key),
            )
            db.execute("DELETE FROM research_items WHERE id = ?", (legacy_key,))

    def observe(self, project: str, repo_url: str, value: Observation) -> None:
        with self.db.transaction(write=True) as db:
            db.execute(
                """INSERT OR IGNORE INTO research_observations(item_id, repo_url, observed_at, observation_json)
                   VALUES (?, ?, ?, ?)""",
                (project, repo_url, value.observed_at, value.model_dump_json(by_alias=True)),
            )

    def observations(self, project: str, repo_url: str) -> list[Observation]:
        with self.db.transaction() as db:
            rows = db.execute(
                """SELECT observation_json FROM research_observations WHERE item_id = ? AND repo_url = ?
                   ORDER BY observed_at DESC LIMIT 1000""", (project, repo_url),
            ).fetchall()
        return [Observation.model_validate_json(row[0]) for row in rows]

    def sources(self) -> dict[str, SourceState]:
        with self.db.transaction() as db:
            rows = db.execute("SELECT source, status_json FROM research_sources").fetchall()
        return {row[0]: SourceState.model_validate_json(row[1]) for row in rows}

    def status(self, name: str, value: SourceState) -> None:
        with self.db.transaction(write=True) as db:
            db.execute(
                """INSERT INTO research_sources(source, status_json) VALUES (?, ?)
                   ON CONFLICT(source) DO UPDATE SET status_json = excluded.status_json""",
                (name, value.model_dump_json(by_alias=True)),
            )

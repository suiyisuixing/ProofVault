"""ProofVault's read-only MCP tools and explicit snapshot-baseline setup."""

import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

# The backend is run from its own source directory and is not installed as a package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.config import get_data_dir
from app.analytics.award_state import assess_vitality
from app.analytics.project_trust import repository_key
from app.db.database import Database
from app.db.repository import Repository
from app.editorial import classified_record
from app.filesystem import exclusive_file_lock, write_json_atomically
from app.metric_grounding import (
    HYPOTHETICAL, MEASUREMENT, NEGATED, OTHER, RETRACTION, SENTENCES,
    foreign_subject, measurements, named_in,
)
from app.provenance_gate import SnapshotStore, assertion_text, metric_can_infer_subject, normalize_text, parse_timestamp
from app.schemas import IntelligenceRecord

mcp = FastMCP("ProofVault Evidence")
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
MANIFEST = "mcp-snapshot-sha256.json"
SNAPSHOT_NAME = re.compile(r"[a-f0-9]{64}\.json")


class ReadOnlyDatabase(Database):
    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db


def freeze_snapshots() -> int:
    """Seal reviewed files once. A URL-derived filename is not a file checksum."""
    root = get_data_dir()
    directory = root / "snapshots"
    manifest = root / MANIFEST
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("A local snapshots directory is required")
    with exclusive_file_lock(directory / ".snapshots.lock"):
        if manifest.exists():
            raise FileExistsError("The snapshot baseline already exists")
        hashes = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.iterdir())
            if SNAPSHOT_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()
        }
        if not hashes:
            raise ValueError("No local snapshots are available to seal")
        write_json_atomically(manifest, hashes)
    return len(hashes)


def rows(where: str, args: tuple) -> list:
    path = get_data_dir() / "proofvault.db"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(f"SELECT record_json FROM projects {where}", args).fetchall()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def search_verified_items(keyword: str, source_filter: str = "all", limit: int = 5) -> list[dict[str, Any]]:
    """Search collected records. Filter by region, section or exact source domain."""
    keyword = normalize_text(keyword).casefold()
    source_filter = source_filter.strip().casefold()
    query = """
        WHERE instr(search_text, ?) > 0 AND (
            ? = 'all' OR region = ? OR json_extract(record_json, '$.section') = ?
            OR EXISTS (
                SELECT 1 FROM json_each(record_json, '$.sources')
                WHERE lower(json_extract(value, '$.domain')) = ?
            )
        )
        ORDER BY updated_at DESC, id LIMIT ?
    """
    snapshots = SnapshotStore(get_data_dir())
    results = []
    for record, in rows(query, (keyword, *[source_filter] * 4, min(50, max(0, limit)))):
        # Apply the project view's evidence checks to legacy rows in memory.
        item = classified_record(IntelligenceRecord.model_validate_json(record), snapshots)
        results.append({
            "id": item.id, "name": item.name,
            "metrics": [metric.model_dump(mode="json", by_alias=True) for metric in item.metrics],
            "snapshot_ids": [Path(source.snapshot_path).stem for source in item.sources],
        })
    return results


# Permit only complete, conventionally grouped integers. Keep signs, fractions,
# punctuation and units literal, and always cite the original snapshot spelling.
GROUPABLE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{4,})(?!\d|,\d)")


def claim_pattern(claim: str) -> re.Pattern[str]:
    parts = GROUPABLE.split(claim)
    for i, part in enumerate(parts):
        if i % 2 == 0:
            parts[i] = re.escape(part)
        else:
            digits = part.replace(",", "")
            first = len(digits) % 3 or 3
            grouped = digits[:first] + "".join("," + digits[j:j + 3] for j in range(first, len(digits), 3))
            parts[i] = f"(?:{digits}|{grouped})"
    prefix = r"(?<![\d.,+−-])" if re.match(r"[+−-]?(?:\d|\.\d)", claim) else ""
    suffix = r"(?!\d|[.,]\d|\s*[%％])" if claim[-1].isdigit() else ""
    return re.compile(prefix + "".join(parts) + suffix)


def claim_excerpt(item: IntelligenceRecord, index: int, capture: str, pattern: re.Pattern[str]) -> str:
    original = assertion_text(capture)
    text = normalize_text(original)
    quote = normalize_text(item.sources[index].quote)
    if not quote or quote not in text or not (hit := pattern.search(text)):
        return ""
    if not re.search(r"\d", hit[0]):
        return text[max(0, hit.start() - 40):hit.end() + 40]

    # Use the backend's per-occurrence results rather than looking up a value
    # alone. A denial and a positive result can share a number in one sentence.
    implicit = metric_can_infer_subject(item, index)
    by_sentence = defaultdict(list)
    for candidate in measurements(original, item.name, allow_implicit=implicit):
        if pattern.search(candidate.quote):
            by_sentence[candidate.line, candidate.quote].append(candidate)

    for line_number, line in enumerate(original.splitlines(), 1):
        for raw in SENTENCES.finditer(line):
            sentence = normalize_text(raw[0])
            if not pattern.search(sentence):
                continue
            spans = list(MEASUREMENT.finditer(sentence))
            proofs = by_sentence[line_number, sentence]
            if len(spans) != len(proofs):
                continue
            for match in pattern.finditer(sentence):
                metrics = [
                    (span.end("value" if span["value"] else "reverse_value"), proof)
                    for span, proof in zip(spans, proofs)
                    if span.start() < match.end() and span.end() > match.start()
                ]
                if metrics:
                    if all(proof.attribution == "project" and match.end() >= value_end
                           for value_end, proof in metrics):
                        return sentence
                    continue
                # Stars and other repository counts are telemetry, not measurements.
                before = sentence[:match.start()] + re.split(r"\d", match[0], maxsplit=1)[0]
                if ((implicit or named_in(item.name, sentence))
                        and not foreign_subject(before, item.name)
                        and not any(rule.search(sentence) for rule in (OTHER, NEGATED, HYPOTHETICAL, RETRACTION))):
                    return sentence[max(0, match.start() - 40):match.end() + 40]
    return ""


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def verify_snapshot_evidence(item_id: str, expected_claim: str) -> dict[str, Any]:
    """Check a claim against sealed, item-linked snapshots and the project measurement rules."""
    result = dict(snapshot_exists=False, sha256_valid=False, claim_grounded=False, matched_excerpt="")
    root = get_data_dir()
    claim = normalize_text(expected_claim)
    if not claim:
        return result
    try:
        baseline = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        baseline = {}
    if not isinstance(baseline, dict):
        baseline = {}
    evidence = None
    pattern = claim_pattern(claim)
    for record, in rows("WHERE id = ?", (item_id,)):
        item = IntelligenceRecord.model_validate_json(record)
        for index, source in enumerate(item.sources):
            relative = SnapshotStore.path_for(source.url)
            path = root / relative
            if source.snapshot_path != relative or path.resolve() != path or not path.is_file():
                continue
            result["snapshot_exists"] = True
            try:
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest != baseline.get(path.name):
                    return result
                captures = json.loads(data)
            except (OSError, ValueError):
                return result
            if not isinstance(captures, list):
                return result
            for capture in captures:
                if not isinstance(capture, str):
                    continue
                if excerpt := claim_excerpt(item, index, capture, pattern):
                    evidence = dict(result, sha256_valid=True, claim_grounded=True,
                                    matched_excerpt=excerpt, snapshot_id=path.stem, sha256=digest)
                    break
    return evidence or dict(result, sha256_valid=result["snapshot_exists"])


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def audit_post_award_activity(item_id: str) -> dict[str, Any]:
    """Report the same evidence-based vitality as the ProofVault project view."""
    root = get_data_dir()
    db = ReadOnlyDatabase(root)
    result = dict(status="INSUFFICIENT_DATES", days_after_award=None, vitality="insufficient_evidence")
    if not db.path.is_file():
        return result
    now = datetime.now(UTC)
    record = Repository(db, SnapshotStore(root), clock=lambda: now).get_project(item_id)
    if record is None:
        return result
    result.update(vitality=record.vitality, latest_activity_at=record.latest_activity_at)
    verified_repo = repository_key(record.verified_repository_url)
    if (record.award_date and record.github.last_commit_iso and verified_repo
            and verified_repo == repository_key(record.github.url)):
        # Keep the original MCP fields explicitly about commits. The shared
        # vitality can also confirm a dated release without a known commit.
        commit_status = assess_vitality(
            repository_found=True, repository_verified=True, award_date=record.award_date,
            last_activity_at=record.github.last_commit_iso, observed_at=now,
        )
        if commit_status in {"confirmed_post_award_active", "pre_award_only_stalled"}:
            awarded_at = record.award_date
            commit = record.github.last_commit_iso
            days = (parse_timestamp(commit).date() - date.fromisoformat(awarded_at[:10])).days
            result.update(status="POST_AWARD_COMMIT" if commit_status == "confirmed_post_award_active" else "NO_POST_AWARD_COMMIT",
                          days_after_award=days, awarded_at=awarded_at, last_commit_iso=commit)
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["--freeze-snapshots"]:
        print(f"Sealed {freeze_snapshots()} snapshot files")
    else:
        mcp.run(transport="stdio")

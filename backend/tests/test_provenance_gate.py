import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.db.repository import Repository
from app.provenance_gate import ProvenanceError, SnapshotStore, compute_post_award_vitality, save_snapshot
from app.schemas import IntelligenceRecord, MetricItem


def test_zero_link_rejects_empty_sources(repository, domestic_record):
    domestic_record.sources = []
    with pytest.raises(ProvenanceError, match="至少需要 1"):
        repository.upsert_project(domestic_record)
    assert repository.health_counts() == (0, 0)


@pytest.mark.parametrize(
    "url", ["", "#", "unknown", "/notice.pdf", "ftp://python.org/file",
            "https://example.com/notice", "https://www.example.com", "https://repo.invalid/project"],
)
def test_rejects_invalid_or_placeholder_sources(repository, domestic_record, url):
    domestic_record.sources[0].url = url
    with pytest.raises(ProvenanceError, match=r"sources\[0\].*URL"):
        repository.upsert_project(domestic_record)
    assert repository.get_project(domestic_record.id) is None


@pytest.mark.parametrize("quote", ["", "    \n  ", "字" * 9, "字" * 601])
def test_quote_length_is_enforced(repository, domestic_record, quote):
    domestic_record.sources[0].quote = quote
    with pytest.raises(ProvenanceError, match="10 至 600"):
        repository.upsert_project(domestic_record)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("status", "200", "HTTP 状态码"),
        ("status", "404 Not Found", "HTTP 状态码"),
        ("http_code", 404, "HTTP 状态码"),
        ("fetched_at", "no date", "fetchedAt"),
        ("snapshot_path", "snapshots/unrelated.json", "SHA-256"),
    ],
)
def test_source_metadata_is_checked(repository, domestic_record, field, value, error):
    setattr(domestic_record.sources[0], field, value)
    with pytest.raises(ProvenanceError, match=error):
        repository.upsert_project(domestic_record)


@pytest.mark.parametrize("index", [-1, 2, 50])
def test_rejects_invalid_metric_reference(repository, domestic_record, index):
    domestic_record.metrics[0].ref_idx = index
    with pytest.raises(ProvenanceError, match=r"metrics\[0\]\.refIdx 越界"):
        repository.upsert_project(domestic_record)


def test_rejects_fabricated_quote_or_missing_snapshot(repository, domestic_record):
    captures = {source.url: "本地快照有别的内容，无法支持提交的引用" for source in domestic_record.sources}
    for data in (None, captures):
        with pytest.raises(ProvenanceError, match=r"quote 在本地快照中未找到"):
            repository.upsert_project(domestic_record, captures=data)
    assert repository.get_project(domestic_record.id) is None


@pytest.mark.parametrize(("value", "ref_idx"), [("99.9%", 0), ("4.2%", 0), ("94.2%", 1)])
def test_metric_must_match_intact_value_in_its_own_source(repository, domestic_record, value, ref_idx):
    domestic_record.metrics = [MetricItem(label="F1", value=value, refIdx=ref_idx)]
    captures = {source.url: source.quote for source in domestic_record.sources}
    with pytest.raises(ProvenanceError, match=r"metrics\[0\]\.value"):
        repository.upsert_project(domestic_record, captures=captures)
    assert repository.health_counts() == (0, 0)
    assert not (repository.snapshots.data_dir / "snapshots").exists()


def test_placeholder_telemetry_and_unverified_repo(repository, domestic_record):
    captures = {source.url: source.quote for source in domestic_record.sources}
    domestic_record.github.url = "https://github.com/encode/unverified-project"
    with pytest.raises(ProvenanceError, match="对应仓库来源"):
        repository.upsert_project(domestic_record, captures=captures)
    domestic_record.github.url = ""
    record = repository.upsert_project(domestic_record, captures=captures)
    assert record.github.repo == "暂未关联开源仓库"
    assert not record.github.has_repo
    assert not record.github.post_award_active
    assert record.github.stars == 0


def test_snapshot_uses_url_hash_and_preserves_original_revisions(data_dir: Path, domestic_record):
    source = domestic_record.sources[0]
    relative_path = save_snapshot(source.url, source.quote)
    digest = hashlib.sha256(source.url.encode()).hexdigest()
    assert relative_path == f"snapshots/{digest}.json"
    save_snapshot(source.url, source.quote)
    save_snapshot(source.url, "第二次访问发现此正文后来被来源站点更新。")
    versions = json.loads((data_dir / relative_path).read_text())
    assert len(versions) == 2
    assert versions[0] == source.quote


def test_snapshot_proof_does_not_mix_different_captures(repository, domestic_record):
    source = domestic_record.sources[0]
    source.quote = "这是两个网页版本共同保留的项目原文。"
    repository.snapshots.save_snapshot(source.url, source.quote + " A 的得分为 94.2%。")
    repository.snapshots.save_snapshot(source.url, source.quote + " B 的得分为 96.1%。")
    repository.snapshots.save_snapshot(domestic_record.sources[1].url, domestic_record.sources[1].quote)
    domestic_record.metrics.append(MetricItem(label="B", value="96.1%", refIdx=0))
    with pytest.raises(ProvenanceError, match=r"metrics\[1\]\.value"):
        repository.upsert_project(domestic_record)


def test_snapshot_write_failure_rolls_back_project_and_index(
    monkeypatch, repository: Repository, domestic_record: IntelligenceRecord
):
    def unavailable(url, text):
        raise OSError("temporary storage error")

    monkeypatch.setattr(repository.snapshots, "save_snapshot", unavailable)
    captures = {source.url: source.quote for source in domestic_record.sources}
    with pytest.raises(OSError, match="temporary storage error"):
        repository.upsert_project(domestic_record, captures=captures)
    assert repository.get_project(domestic_record.id) is None
    assert repository.list_projects(q="挑战杯").total == 0


@pytest.mark.parametrize(
    ("award", "commit", "active"),
    [
        ("2025-01-01", "2025-01-31T00:00:00Z", True),
        ("2025-01-01", "2025-01-31T08:00:01+08:00", True),
        (2025, "2026-01-30T00:00:00Z", False),
        ("2025", "2026-02-01T00:00:00Z", False),
        (None, "2026-09-10T00:00:00Z", False),
        (None, "2026-09-09T23:59:59Z", False),
        ("2020", "2026-12-10T00:00:00Z", False),
        ("2020", "invalid", False),
    ],
)
def test_vitality_boundaries(award, commit, active):
    now = datetime(2026, 12, 9, tzinfo=UTC)
    assert compute_post_award_vitality(award, commit, now=now, repository_verified=True) is active
    assert not compute_post_award_vitality(award, commit, now=now)

import asyncio
import hashlib
import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mcp_agent.langgraph_workflow import build_graph
from mcp_agent.mcp_server import (
    audit_post_award_activity,
    freeze_snapshots,
    search_verified_items,
    verify_snapshot_evidence,
)

from app.db.database import Database
from app.db.repository import Repository
from app.provenance_gate import SnapshotStore
from app.schemas import AwardInfo, GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence

ITEM = "test-docshield"
CLAIM = "The repository has 1,260 stars."
SOURCE = "https://github.com/mcp-fixtures/docshield"
QUOTE = "DocShield records evidence from public sources."
MEASUREMENT = "DocShield measured throughput of 1,260 requests per second on the public test set."


@pytest.fixture
def record(tmp_path, monkeypatch, request):
    monkeypatch.setenv("PROOFVAULT_DATA_DIR", str(tmp_path))
    db = Database(tmp_path)
    db.initialize()
    snapshots = SnapshotStore(tmp_path)
    source = SourceEvidence(
        title="Project page",
        domain="github.com",
        url=SOURCE,
        http_code=200,
        status="200 OK",
        fetched_at="2025-04-10T18:00:00Z",
        quote=QUOTE,
        snapshot_path=snapshots.path_for(SOURCE),
    )
    repo = Repository(db, snapshots)
    repo.upsert_project(
        IntelligenceRecord(
            id=ITEM, name="DocShield", region="cn", topic="Evidence",
            github=GithubTelemetry(
                has_repo=True, repo="mcp-fixtures/docshield", url=SOURCE, stars=1260,
                last_commit_iso="2025-04-10T00:00:00Z",
            ),
            sources=[source],
            # Stars belong to GitHub telemetry. Reuse the number to test that
            # only the independently supported measurement reaches MCP search.
            metrics=[
                MetricItem(label="Stars", value="1,260", ref_idx=0),
                MetricItem(label="Throughput", value="1,260", ref_idx=0),
            ],
        ),
        captures={SOURCE: f"{QUOTE}\n{CLAIM}\n{getattr(request, 'param', MEASUREMENT)}\n"
                          "Unverified example: fake claim 4400 stars."},
        awarded_at="2025-04-01",
    )
    return tmp_path / source.snapshot_path


@pytest.fixture
def frozen(record):
    assert freeze_snapshots() == 1
    return record


def check_claim(text, item_id=ITEM):
    return build_graph().invoke({"keyword": "DocShield", "claims": [{"item_id": item_id, "text": text}]})


def test_mcp_stdio_registers_and_calls_read_only_tools(frozen):
    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_agent.mcp_server"],
            cwd=Path(__file__).resolve().parents[1],
            env={"PROOFVAULT_DATA_DIR": str(frozen.parents[1])},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools) == {
                    "search_verified_items", "verify_snapshot_evidence", "audit_post_award_activity",
                }
                assert all(tool.annotations.readOnlyHint for tool in tools.values())
                search = tools["search_verified_items"].inputSchema
                assert search["required"] == ["keyword"]
                assert search["properties"]["source_filter"]["default"] == "all"
                assert search["properties"]["limit"]["type"] == "integer"
                assert search["properties"]["limit"]["default"] == 5
                assert tools["verify_snapshot_evidence"].inputSchema["required"] == [
                    "item_id", "expected_claim",
                ]
                result = await session.call_tool("verify_snapshot_evidence", {
                    "item_id": ITEM, "expected_claim": CLAIM,
                })
                assert not result.isError
                assert result.structuredContent["claim_grounded"] is True
                assert result.structuredContent["snapshot_id"] == frozen.stem

    asyncio.run(asyncio.wait_for(exercise(), timeout=15))


def test_search_returns_metrics_and_snapshot_id(frozen):
    (item,) = search_verified_items(" DOCSHIELD ", source_filter="GITHUB.COM", limit=1)
    assert item["id"] == ITEM
    assert item["name"] == "DocShield"
    assert item["snapshot_ids"] == [frozen.stem]
    assert [metric["value"] for metric in item["metrics"]] == ["1,260"]
    metric, = item["metrics"]
    assert metric["label"] == "Throughput" and metric["refIdx"] == 0
    proof = metric["evidence"]
    assert proof["status"] == "matched" and proof["subject"] == "DocShield"
    assert proof["metric"] == "throughput" and proof["quote"] == MEASUREMENT
    assert proof["condition"] == "on the public test set"
    assert search_verified_items("DocShield", source_filter="global") == []
    assert search_verified_items("DocShield", limit=0) == []


@pytest.mark.parametrize("record", [
    "",  # The stars claim alone cannot establish the same number as throughput.
    MEASUREMENT.replace("DocShield", "OtherProject"),
    MEASUREMENT.replace("measured", "targets"),
], indirect=True)
def test_search_excludes_unsupported_metrics_despite_a_matching_number(frozen):
    item, = search_verified_items("DocShield")
    assert item["snapshot_ids"] == [frozen.stem] and item["metrics"] == []
    assert verify_snapshot_evidence(ITEM, CLAIM)["claim_grounded"]


def test_search_rechecks_legacy_metrics_without_rewriting_records_or_snapshots(frozen):
    db = Database(frozen.parents[1])
    snapshot = frozen.read_bytes()
    select = "SELECT record_json FROM projects WHERE id = ?"
    with db.transaction(write=True) as connection:
        row = json.loads(connection.execute(select, (ITEM,)).fetchone()[0])
        row.pop("unverifiedMetrics", None)
        row["metrics"] = [
            {"label": label, "value": "1,260", "refIdx": 0}
            for label in ("Accuracy", "Throughput")
        ]
        legacy = json.dumps(row)
        connection.execute("UPDATE projects SET record_json = ? WHERE id = ?", (legacy, ITEM))

    item, = search_verified_items("DocShield")
    metric, = item["metrics"]
    assert metric["label"] == "Throughput" and metric["value"] == "1,260"
    assert metric["evidence"]["status"] == "matched" and metric["evidence"]["quote"] == MEASUREMENT
    assert frozen.read_bytes() == snapshot
    frozen.unlink()
    assert search_verified_items("DocShield")[0]["metrics"] == []
    assert not frozen.exists()
    with db.transaction() as connection:
        assert connection.execute(select, (ITEM,)).fetchone()[0] == legacy


def test_activity_uses_the_same_proof_grade_vitality_as_project_view(record):
    assert audit_post_award_activity(ITEM)["status"] == "INSUFFICIENT_DATES"
    db = Database(record.parents[1])
    snapshots = SnapshotStore(record.parents[1])
    repository = Repository(db, snapshots)
    item = repository.get_project(ITEM)
    award_url = "https://www.tiaozhanbei.net/article/9101/#table=1&row=2"
    award_title = "挑战杯全国大赛正式获奖名单"
    award_quote = "DocShield\t一等奖\t中国证据大学\t2025-04-01"
    commit_url = "https://api.github.com/repos/mcp-fixtures/docshield/commits"
    commit_at = "2025-04-10T00:00:00Z"
    commit_quote = '{"sha":"f32da7238e43","commit":{"committer":{"date":"' + commit_at + '"}}}'

    def source(url, domain, title, quote):
        return item.sources[0].model_copy(update={
            "url": url, "domain": domain, "title": title, "quote": quote, "snapshot_path": snapshots.path_for(url),
        })

    item.award = AwardInfo(event="挑战杯", tier="一等奖", date="2025-04-01", org="中国证据大学")
    item.github.last_commit_iso = commit_at
    item.sources.extend([
        source(award_url, "www.tiaozhanbei.net", award_title, award_quote),
        source(commit_url, "api.github.com", "Commit evidence", commit_quote),
    ])
    repository.upsert_project(item, captures={
        SOURCE: f"{QUOTE}\n{CLAIM}\n{MEASUREMENT}\nDocShield is authored by 中国证据大学.",
        award_url: f"{award_title}\n-\n作品名称\t获奖等级\t学校\t获奖日期\n{award_quote}",
        commit_url: commit_quote,
    }, awarded_at="1999-01-01")
    with db.transaction() as connection:
        stored = connection.execute("SELECT record_json FROM projects WHERE id = ?", (ITEM,)).fetchone()[0]
    audit = audit_post_award_activity(ITEM)
    assert audit["status"] == "POST_AWARD_COMMIT"
    assert audit["days_after_award"] == 9
    assert audit["awarded_at"] == "2025-04-01"
    assert audit["vitality"] == repository.get_project(ITEM).vitality == "confirmed_post_award_active"
    assert audit["latest_activity_at"] == commit_at
    assert audit_post_award_activity("missing")["status"] == "INSUFFICIENT_DATES"
    with db.transaction() as connection:
        assert connection.execute("SELECT record_json FROM projects WHERE id = ?", (ITEM,)).fetchone()[0] == stored


def test_freeze_does_not_replace_existing_baseline(frozen):
    with pytest.raises(FileExistsError):
        freeze_snapshots()


def test_snapshot_digest_is_of_file_bytes(frozen):
    evidence = verify_snapshot_evidence(ITEM, CLAIM)
    assert evidence["snapshot_exists"]
    assert evidence["sha256_valid"]
    assert evidence["claim_grounded"]
    assert CLAIM in evidence["matched_excerpt"]
    assert evidence["sha256"] == hashlib.sha256(frozen.read_bytes()).hexdigest()


@pytest.mark.parametrize("claim", ["260 stars", "9,999 stars", "fake claim 4400 stars."])
def test_numeric_collisions_and_unverified_examples_never_ground(frozen, claim):
    evidence = verify_snapshot_evidence(ITEM, claim)
    assert evidence["snapshot_exists"]
    assert evidence["sha256_valid"]
    assert not evidence["claim_grounded"]
    assert evidence["matched_excerpt"] == ""


def test_graph_finalizes_with_a_snapshot_citation(frozen):
    seen = []

    def offline_model(keyword):
        seen.append(keyword)
        return "DocShield"

    result = build_graph(offline_model).invoke({
        "keyword": "where is the evidence?",
        "claims": [{"item_id": ITEM, "text": CLAIM}],
    })
    assert seen == ["where is the evidence?"]
    assert result["items"][0]["id"] == ITEM
    assert result["status"] == "VERIFIED"
    (citation,) = result["briefing"]
    assert citation["snapshot_id"] == frozen.stem
    assert citation["sha256"] == hashlib.sha256(frozen.read_bytes()).hexdigest()


def test_graph_suppresses_all_claims_if_any_number_is_fabricated(frozen):
    result = build_graph().invoke({
        "keyword": "DocShield",
        "claims": [
            {"item_id": ITEM, "text": CLAIM},
            {"item_id": ITEM, "text": "The repository has 9,999 stars."},
        ],
    })
    assert [check["claim_grounded"] for check in result["checks"]] == [True, False]
    assert result["status"] == "NEEDS_HUMAN_REVIEW"
    assert not result["briefing"]


def test_graph_blocks_tampered_bytes_even_if_claim_text_is_intact(frozen):
    frozen.write_bytes(frozen.read_bytes() + b"\n")
    result = check_claim(CLAIM)
    (check,) = result["checks"]
    assert check["snapshot_exists"]
    assert not check["sha256_valid"]
    assert not check["claim_grounded"]
    assert result["status"] == "NEEDS_HUMAN_REVIEW"
    assert not result["briefing"]


def test_graph_blocks_missing_snapshot(frozen):
    frozen.unlink()
    result = check_claim(CLAIM)
    assert not result["checks"][0]["snapshot_exists"]
    assert result["status"] == "NEEDS_HUMAN_REVIEW"
    assert not result["briefing"]


def test_graph_blocks_snapshot_without_an_explicit_baseline(record):
    result = check_claim(CLAIM)
    assert result["checks"][0]["snapshot_exists"]
    assert not result["checks"][0]["sha256_valid"]
    assert result["status"] == "NEEDS_HUMAN_REVIEW"


def test_graph_empty_claim_list_requires_review(frozen):
    result = build_graph().invoke({"keyword": "DocShield", "claims": []})
    assert result["status"] == "NEEDS_HUMAN_REVIEW"
    assert not result["briefing"]


@pytest.mark.parametrize(("record", "claim", "excerpt"), [
    ("The repository has 14,791 stars.", "14791 stars", "14,791 stars"),
    ("The repository has 14791 stars.", "14,791 stars", "14791 stars"),
    ("The repository has 14,791 stars.", "14791", "14,791"),
    ("DocShield 通过测试，准确率为 95%。", "准确率为 95%", "准确率为 95%"),
    ("DocShield measured throughput of 14,791 req/s.", "throughput of 14791 req/s", "14,791 req/s"),
    ("DocShield denied accuracy of 95%, but DocShield achieved 95% accuracy.", "95% accuracy", "95% accuracy"),
], indirect=["record"])
def test_graph_matches_formatted_numbers_and_cites_original_text(frozen, claim, excerpt):
    evidence = verify_snapshot_evidence(ITEM, claim)
    assert evidence["claim_grounded"] and excerpt in evidence["matched_excerpt"]
    assert evidence["sha256"] == hashlib.sha256(frozen.read_bytes()).hexdigest()
    assert check_claim(claim)["status"] == "VERIFIED"


@pytest.mark.parametrize(("record", "claim"), [
    ("团队否认准确率为 95%。", "准确率为 95%"),
    ("团队否认准确率为 95%。", "95%"),
    ("对照组的准确率为 95%。", "准确率为 95%"),
    ("DocShield 计划将准确率达到 95%。", "准确率达到 95%"),
    ("DocShield reported accuracy of 95%. The team retracted this result.", "accuracy of 95%"),
    ("OtherProject achieved 95% accuracy.", "95% accuracy"),
    ("DocShield 的准确率为 95%。\n该团队撤回上述指标。", "准确率为 95%"),
    ("团队否认准确率为 95%。召回率为 95%。", "准确率为 95%"),
    ("The repository has 14,791 stars.", "4791 stars"),
    ("The repository has 14,791 stars.", "14,79,1 stars"),
    ("The repository has 14,791.5 stars.", "14791"),
    ("DocShield denied accuracy of 95%, but DocShield achieved 95% accuracy.", "accuracy of 95%"),
    ("DocShield measured throughput of 14,791 req/s.", "throughput of 14791"),
    ("OtherProject has 14,791 stars.", "OtherProject has 14791 stars"),
    ("The dependency has 14,791 stars.", "14791 stars"),
    ("The repository does not have 14,791 stars.", "14791 stars"),
], indirect=["record"])
def test_graph_reviews_denied_external_or_partial_claims(frozen, claim):
    evidence = verify_snapshot_evidence(ITEM, claim)
    assert evidence["snapshot_exists"] and evidence["sha256_valid"]
    assert not evidence["claim_grounded"] and not evidence["matched_excerpt"]
    result = check_claim(claim)
    assert result["status"] == "NEEDS_HUMAN_REVIEW" and not result["briefing"]

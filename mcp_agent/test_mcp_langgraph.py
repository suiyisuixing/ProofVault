import asyncio
import hashlib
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
from app.schemas import GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence

ITEM = "test-docshield"
CLAIM = "The repository has 1,260 stars."
SOURCE = "https://github.com/mcp-fixtures/docshield"
QUOTE = "DocShield records evidence from public sources."


@pytest.fixture
def record(tmp_path, monkeypatch):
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
            metrics=[MetricItem(label="Stars", value="1,260", ref_idx=0)],
        ),
        captures={SOURCE: f"{QUOTE}\n{CLAIM}\nUnverified example: fake claim 4400 stars."},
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
    assert search_verified_items("DocShield", source_filter="global") == []
    assert search_verified_items("DocShield", limit=0) == []


def test_activity_compares_stored_award_and_commit_dates(record):
    audit = audit_post_award_activity(ITEM)
    assert audit["status"] == "POST_AWARD_COMMIT"
    assert audit["days_after_award"] == 9
    assert audit_post_award_activity("missing")["status"] == "INSUFFICIENT_DATES"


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

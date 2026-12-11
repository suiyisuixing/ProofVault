import csv
import json
from io import StringIO

import httpx
import pytest

from app.provenance_gate import SnapshotStore, parse_timestamp
from app.schemas import IntelligenceRecord

API = "/api/v1"
ONLINE = "https://www.python.org/evidence-online/"
OFFLINE = "https://docs.python.org/evidence-now-gone/#section"
QUOTE = "这条公开出处保存了项目第一版经核验的证据全文。"


def test_verify_links_uses_live_status_without_mutating_record_or_history(mock_client, data_dir):
    checking = False

    def handler(request):
        if checking and request.url.host == "docs.python.org":
            return httpx.Response(404)
        text = "复检在线，页面已经换成另一段有用的可读原文。" if checking else QUOTE
        return httpx.Response(200, html=f"<main><h1>链路核验</h1><p>{text}</p></main>")

    with mock_client(handler) as client:
        response = client.post(f"{API}/projects/manual", json={"url": ONLINE, "extraUrls": [OFFLINE]})
        assert response.status_code == 200
        original = response.json()
        paths = [data_dir / source["snapshotPath"] for source in original["sources"]]
        contents = [path.read_bytes() for path in paths]
        checking = True
        identifier = original["id"]
        result = client.post(f"{API}/projects/{identifier}/verify-links")
        assert result.status_code == 200
        report = result.json()
        assert set(report) == {"projectId", "checkedAt", "aliveCount", "deadCount", "results"}
        assert report["projectId"] == identifier
        assert parse_timestamp(report["checkedAt"])
        assert (report["aliveCount"], report["deadCount"]) == (1, 1)
        live, dead = report["results"]
        assert live == {"url": ONLINE, "alive": True, "httpCode": 200,
                        "detail": "200 OK · 原网页在线", "hasLocalSnapshot": True}
        assert dead == {"url": OFFLINE, "alive": False, "httpCode": 404,
                        "detail": "404 · 原链失效 · 本地快照可查", "hasLocalSnapshot": True}
        assert client.get(f"{API}/projects/{identifier}").json() == original
        assert [path.read_bytes() for path in paths] == contents
        assert all(source["httpCode"] == 200 for source in original["sources"])


def test_verify_links_unknown_project_returns_404_without_egress(mock_client):
    with mock_client(lambda _: pytest.fail("Unknown project should not dispatch")) as client:
        assert client.post(f"{API}/projects/missing/verify-links").status_code == 404


@pytest.mark.parametrize(("outcome", "alive", "http_code"), [
    ("timeout", False, 0), ("429", False, 429), ("410", False, 410),
    ("challenge", False, 200), ("invalid-json", False, 200),
    ("json", True, 200), ("atom", True, 200), ("redirect", True, 200), ("empty", False, 200),
])
def test_verify_links_distinguishes_status_body_and_local_missing_snapshot(
    mock_client, seeded, data_dir, outcome, alive, http_code,
):
    record, _ = seeded
    target = record.sources[0]
    (data_dir / target.snapshot_path).unlink()

    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(200, text=QUOTE)
        if outcome == "timeout":
            raise httpx.ReadTimeout("controlled test timeout", request=request)
        if outcome.isnumeric():
            return httpx.Response(int(outcome))
        if outcome == "challenge":
            return httpx.Response(200, html="<html><title>Client Challenge</title></html>",
                                  headers={"cf-mitigated": "challenge"})
        if outcome == "invalid-json":
            return httpx.Response(200, content="{", headers={"content-type": "application/json"})
        if outcome == "json":
            return httpx.Response(200, json={"title": "Verified public data returned by the current endpoint."})
        if outcome == "atom":
            return httpx.Response(200, headers={"content-type": "application/atom+xml"},
                                  content=b"<feed><entry><title>Verified paper entry</title></entry></feed>")
        if outcome == "redirect":
            if request.url.path == "/destination":
                return httpx.Response(200, text=QUOTE)
            return httpx.Response(302, headers={"location": "/destination"})
        return httpx.Response(200, text="")

    with mock_client(handler) as client:
        report = client.post(f"{API}/projects/{record.id}/verify-links").json()
    checked = report["results"][0]
    assert (checked["alive"], checked["httpCode"], checked["hasLocalSnapshot"]) == (alive, http_code, False)
    assert checked["url"] == target.url and report["results"][1]["hasLocalSnapshot"]
    assert report["aliveCount"] + report["deadCount"] == 2


def test_link_check_counts_readable_audit_snapshot_when_project_copy_is_missing(mock_client, seeded, data_dir):
    record, _ = seeded
    source = record.sources[0]
    (data_dir / source.snapshot_path).unlink()
    SnapshotStore(data_dir).save_snapshot(source.url, "Saved audit response", raw=True)
    with mock_client(lambda _: httpx.Response(410)) as client:
        report = client.post(f"{API}/projects/{record.id}/verify-links").json()
        displayed = client.get(f"{API}/snapshots/raw", params={"url": source.url}).json()
    assert report["results"][0]["hasLocalSnapshot"]
    assert displayed["latestText"] == "Saved audit response"


@pytest.mark.parametrize("file_format", ["markdown", "csv", "json"])
def test_export_multi_project_twelve_sources_preserves_anchors_unicode_and_order(
    client, repository, domestic_record, seeded, file_format,
):
    base = domestic_record.sources[0]
    refs = [base.model_copy(update={
        "url": f"https://www.python.org/pdf/document(1).pdf#page={idx}", "title": f"中文 | 来源 {idx}",
        "quote": f"第 {idx} 页记录了完整的独立评测条件与公开出处。",
        "snapshot_path": SnapshotStore.path_for(f"https://www.python.org/pdf/document(1).pdf#page={idx}"),
    }) for idx in range(1, 13)]
    third = IntelligenceRecord(
        id="multi-export", name="=公式风险测试", region="cn", topic="核验",
        award=domestic_record.award, sources=refs, summary="页面与报告均附原文锚点。",
    )
    repository.upsert_project(third, captures={source.url: source.quote for source in refs})
    note = "=笔记, 多行\n第二行"
    client.patch(f"{API}/projects/{third.id}/curation", json={"notes": note}).raise_for_status()
    response = client.post(f"{API}/export", json={"projectIds": [third.id, "docshield"], "format": file_format})
    assert response.status_code == 200
    content = response.json()["content"]
    if file_format == "markdown":
        assert response.json()["filename"].endswith(".md")
        assert "研读批注\n\n    =笔记, 多行\n    第二行" in content
        assert "| --- |" not in content and "<details>" in content
        assert "中文 · 来源 10" in content and "  > " + refs[9].quote in content
        assert "document%281%29.pdf#page=12)" in content
        assert refs[11].quote in content and domestic_record.sources[0].url in content
    elif file_format == "csv":
        assert content.encode().startswith(b"\xef\xbb\xbf")
        rows = list(csv.DictReader(StringIO(content[1:])))
        assert len(rows) == 14 and rows[0]["项目名称"] == "'=公式风险测试"
        assert [row["来源链接"] for row in rows[:12]] == [source.url for source in refs]
        assert rows[11]["原文引文"] == refs[11].quote
        assert all(row["研读批注"] == "'" + note for row in rows[:12])
    else:
        records = json.loads(content)
        assert [record["id"] for record in records] == [third.id, "docshield"]
        assert records[0]["curation"]["notes"] == note
        assert records[0]["sources"][11]["url"] == refs[11].url
        assert records[0]["sources"][11]["snapshotPath"] == refs[11].snapshot_path
        assert records[1]["metrics"][0]["refIdx"] == 0

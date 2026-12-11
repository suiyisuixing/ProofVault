import base64
import hashlib
from dataclasses import replace
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient

from app.connectors.cn_sources.official_awards import OfficialAwardEntry, OfficialDiscovery
from app.connectors.cn_sources.wewe_rss_connector import FeedEntry, FeedPoll
from app.fetching import FetchedDocument
from app.main import create_app
from app.provenance_gate import ProvenanceError
from app.research import service
from app.research.enrichment import decide_association
from app.research.models import Association, Observation, ResearchItem
from app.research.signals import calculate_signals


@pytest.fixture
def client():
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    with TestClient(create_app(outbound_transport=transport, enable_scheduler=False)) as active:
        yield active


def test_provisional_remains_independent_and_final_joins_awards_once(client, monkeypatch):
    title = "中国国际大学生创新大赛（2025）正式获奖名单"
    headers = "项目名称\t获奖等级\t学校"
    row = "独立证据核对项目\t金奖\t示范大学"
    url = "https://www.moe.gov.cn/srcsite/A08/awards.htm"
    doc = FetchedDocument(url, b"<html>completed official announcement</html>",
                          "text/html", "utf-8", 200, "OK", "2026-02-28T02:00:00Z")
    final = OfficialAwardEntry(
        "中国国际大学生创新大赛", "2025", "高教主赛道", "独立证据核对项目", "金奖", "示范大学",
        ("林小宁",), "final", doc, doc, "table=1&row=3", title, row,
        "\n".join((title, "-", headers, row)), "2026-02-28T00:00:00Z",
    )
    proposed_doc = replace(doc, url=url.replace("awards", "proposed"), body=b"<html>proposed awards</html>")
    proposed_title = "中国国际大学生创新大赛（2025）拟授奖公示"
    provisional = replace(final, status="provisional", title=proposed_title, notice=proposed_doc,
                          document=proposed_doc, evidence_text="\n".join((proposed_title, "-", headers, row)))
    entries = [provisional]
    monkeypatch.setattr(service, "discover_official_awards", lambda *a, **kw: OfficialDiscovery(entries.copy()))
    monkeypatch.setattr(service, "poll_wewe", lambda *a, **kw: FeedPoll("offline"))
    monkeypatch.setattr(service.ResearchService, "collect_early", lambda *a: None)
    monkeypatch.setattr(service.ResearchService, "refresh_associations", lambda *a: None)
    endpoint = "/api/v1/research"
    result = client.post(endpoint + "/refresh").json()
    proposed = result["items"][0]
    assert proposed["status"] == "provisional"
    assert client.get("/api/v1/projects?section=awards").json()["total"] == 0

    entries[:] = [final]
    result = client.post(endpoint + "/refresh").json()
    assert result["total"] == 2 and "crawl4ai" in result["sources"]
    item = next(item for item in result["items"] if item["status"] == "confirmed")
    assert next(item for item in result["items"] if item["status"] == "provisional") == proposed
    assert item["status"] == "confirmed" and item["signals"]["stars"] is None
    assert item["evidence"][0]["anchor"] == "table=1&row=3"
    assert "delta24h" in item["signals"]
    assert item["projectId"] == item["id"]
    digest = item["evidence"][0]["sha256"]
    downloaded = client.get(f"{endpoint}/snapshots/{digest}")
    assert downloaded.content == doc.body and hashlib.sha256(downloaded.content).hexdigest() == digest
    assert downloaded.headers["content-type"] == "application/octet-stream"

    entries[:] = [final, provisional]
    result = client.post(endpoint + "/refresh").json()
    assert result["total"] == 2
    assert {item["id"] for item in result["items"]} == {item["id"], proposed["id"]}
    awards = client.get("/api/v1/projects?section=awards").json()
    assert awards["total"] == 1 and awards["items"][0]["sources"][0]["rawSha256"] == digest
    result = client.get(endpoint + "/export?format=zip").json()
    with ZipFile(BytesIO(base64.b64decode(result["content"]))) as archive:
        manifest = archive.read("research-evidence.json").decode()
        assert digest in manifest
        assert hashlib.sha256(proposed_doc.body).hexdigest() in manifest


def test_feed_lines_cannot_promote_themselves_to_awards(client, monkeypatch):
    url = "https://mp.weixin.qq.com/s/real-title"
    doc = FetchedDocument("http://127.0.0.1:4000/feeds/all.atom", b"<feed>XML</feed>",
                          "application/atom+xml", "utf-8", 200, "OK", "2026-12-11T02:00:00Z")
    feed = FeedEntry(url, "项目路演：声称获得冠军", "只有线索摘要", "", doc)
    monkeypatch.setattr(service, "discover_official_awards", lambda *a, **kw: OfficialDiscovery())
    monkeypatch.setattr(service, "poll_wewe", lambda *a, **kw: FeedPoll("ready", (feed,)))
    monkeypatch.setattr(service.ResearchService, "collect_early", lambda *a: None)
    monkeypatch.setattr(service.ResearchService, "refresh_associations", lambda *a: None)
    item = client.post("/api/v1/research/refresh").json()["items"][0]
    assert (item["status"], item["tier"], item["evidence"][0]["kind"]) == ("lead", "", "feed")
    assert client.get("/api/v1/projects?section=awards").json()["total"] == 0


@pytest.fixture
def award():
    return ResearchItem(
        id="p", title="Python中文归档", region="cn", status="confirmed",
        institution="示范大学", people=["林小宁"], captured_at="2026-12-11T08:30:00Z",
        published_at="2026-10-01T00:00:00Z",
    )


def test_name_alone_is_insufficient_and_school_is_cross_check(award):
    url = "https://github.com/example/vault"
    assert not decide_association(award, url, "Python中文归档", set(), set(), set())[0]
    assert not decide_association(award, url, "示范大学的其他工具", set(), set(), set())[0]
    assert decide_association(award, url, "Python中文归档（示范大学）", set(), set(), set())[0]
    assert decide_association(award, url, "Python中文归档 林小宁", set(), set(), set())[0]
    assert decide_association(award, url, "Python中文归档", {"gov.cn/award"}, {"gov.cn/award"}, {"github.com/example/vault"})[0]


def test_first_snapshot_never_returns_zero_as_a_delta(award):
    award.associations.append(Association(url="https://github.com/example/vault", title="仓库",
                                          kind="repository", status="verified", reason="学校及项目名"))
    now = Observation(observed_at="2026-12-11T08:30:00Z", evidence_sha256="a",
                      stars=10, license="AGPL-3.0-only", latest_commit_at="2026-12-10T01:00:00Z", commit_count_30d=5)
    signals = calculate_signals(award, [now])
    assert signals.observation == "baseline"
    assert signals.delta_24h is None and signals.delta_7d is None
    assert signals.license_review == "copyleft" and signals.vitality == "recent_activity_award_date_unknown"
    prior = Observation(observed_at="2026-12-10T08:00:00Z", evidence_sha256="b", stars=10)
    week = Observation(observed_at="2026-12-04T06:00:00Z", evidence_sha256="c", stars=14)
    signals = calculate_signals(award, [now, prior, week])
    assert (signals.delta_24h, signals.delta_7d) == (0, -4)
    award.associations[0].status = "candidate"
    assert calculate_signals(award, [now, prior]).stars is None


def test_snapshot_reads_fail_when_blob_is_modified(repository):
    store = repository.snapshots
    body = b"public source bytes"
    digest = store.save_blob(body)
    assert store.save_blob(body) == digest and store.read_blob(digest) == body
    store._blob_path(digest).write_bytes(b"locally modified source")
    with pytest.raises(ProvenanceError, match="SHA-256"):
        store.read_blob(digest)

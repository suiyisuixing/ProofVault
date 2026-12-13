import json
from datetime import datetime
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.connectors.common import Candidate
from app.main import create_app
from app.orchestrator import collection

API = "/api/v1"
DAY = "2026-12-10"
PAPER_ID = "2612.04182"
FEATURED_ID = "2612.07181"
FACTS = "The open evaluation produced an accuracy of 94.2% on the documented research corpus."


def today():
    return datetime.fromisoformat(f"{DAY}T09:10:11").replace(tzinfo=ZoneInfo("Asia/Shanghai"))


def collect(client, **options):
    response = client.post(f"{API}/collect/jobs", json={"mode": "radar", **options})
    assert response.status_code == 202, response.text
    stream = client.get(f"{API}/collect/jobs/{response.json()['jobId']}/stream")
    return [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")][-1]


def atom(identifier, version, *, github=""):
    title = "Evidence corpus evaluation"
    day = 8 + min(version, 3)
    return httpx.Response(200, headers={"Content-Type": "application/atom+xml"}, text=f"""\
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
 <entry>
   <id>http://arxiv.org/abs/{identifier}v{version}</id><title>{title}</title>
   <published>2026-12-01T08:00:00Z</published><updated>2026-12-{day:02d}T09:00:00Z</updated>
   <summary>{FACTS}</summary><author><name>Alice Chen</name></author>
   <arxiv:comment>{escape("Updated benchmarks. " + github)}</arxiv:comment>
   <arxiv:primary_category term="cs.AI"/>
 </entry>
</feed>""")


def test_arxiv_revisions_and_huggingface_versions_use_stable_distinct_records(tmp_path):
    version = [1]
    calls = []
    vault = tmp_path / "论文 Vault"
    vault.mkdir()

    def network(request):
        calls.append(request.url.host)
        assert "authorization" not in request.headers
        if request.url.host == "export.arxiv.org":
            if identifier := request.url.params.get("id_list"):
                assert identifier == FEATURED_ID
                return atom(identifier, 2)
            assert request.url.params["sortBy"] == "lastUpdatedDate"
            assert request.url.params["sortOrder"] == "descending"
            assert "cat:cs.AI" in request.url.params["search_query"]
            return atom(PAPER_ID, version[0], github="https://github.com/encode/source-check")
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": []})
        assert request.url.host == "huggingface.co" and request.url.path == "/api/daily_papers"
        return httpx.Response(200, json=[{"paper": {
            "id": FEATURED_ID, "title": "Curated evaluation", "summary": FACTS,
            "publishedAt": "2026-12-06T01:02:03Z",
            "authors": [{"name": "Wei Zhang"}], "githubRepo": "https://github.com/encode/featured-source",
        }}])

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network), schedule_clock=today)
    with TestClient(app) as client:
        preferences = client.put(f"{API}/settings", json={
            "obsidianEnabled": True, "obsidianVaultPath": str(vault), "enabledSections": ["papers"],
        })
        assert preferences.status_code == 200
        for observed in (1, 2, 3, 1):
            version[0] = observed
            result = collect(client, section="papers", region="global", language="original", maxItems=2)
            assert result["status"] == "done"
        listing = client.get(f"{API}/projects", params={"section": "papers"}).json()
        assert listing["total"] == 2
        records = {item["paper"]["arxivId"]: item for item in listing["items"]}
        history = records[PAPER_ID]["paper"]
        assert history["version"] == "v3" and history["previousVersion"] == "v2" and history["isUpdated"]
        assert history["revisionNote"].startswith("v2 → v3") and "Updated benchmarks" in history["revisionNote"]
        assert history["publishedAt"] == "2026-12-01" and history["updatedAt"] == "2026-12-11"
        assert history["authors"] == ["Alice Chen"] and history["venue"] == "arXiv cs.AI"
        assert history["absUrl"] == f"https://arxiv.org/abs/{PAPER_ID}v3"
        assert history["pdfUrl"] == f"https://arxiv.org/pdf/{PAPER_ID}v3"
        assert history["codeUrl"] == "https://github.com/encode/source-check"
        assert records[FEATURED_ID]["paper"]["version"] == "v2"
        assert records[FEATURED_ID]["paper"]["codeUrl"] == "https://github.com/encode/featured-source"
        assert {row["domain"] for row in records[FEATURED_ID]["sources"]} == {"huggingface.co", "export.arxiv.org"}
        assert "94.2%" in [item["value"] for item in records[PAPER_ID]["metrics"]]
        detail = client.get(f"{API}/archives/daily/{DAY}", params={"section": "papers"}).json()
        assert detail["runCount"] == 4 and detail["projectCount"] == 2
        assert detail["mdPath"] == f"daily_archives/sections/papers/{DAY}.md"
        assert len(detail["runs"]) == 4 and detail["markdown"].count("<details>") == 1
        assert f"](https://arxiv.org/abs/{PAPER_ID}v3)" in detail["markdown"]
        assert not client.get(f"{API}/projects", params={"section": "github"}).json()["items"]
        assert client.get(f"{API}/archives/daily/{DAY}", params={"section": "awards"}).status_code == 404
        assert (vault / "ProofVault" / "论文迭代" / f"{DAY}_论文更新.md").is_file()
    assert set(calls) == {"export.arxiv.org", "huggingface.co", "api.openalex.org"}


@pytest.mark.parametrize(("section", "region", "expected"), [
    ("awards", "global", ["devpost"]),
    ("awards", "cn", ["domestic"]),
    ("github", "global", ["github"]),
    ("github", "cn", ["gitee"]),
])
def test_section_routes_only_to_requested_sources_and_region(monkeypatch, data_dir, section, region, expected):
    calls = []
    url = "https://www.pku.edu.cn/projects/phase08" if region == "cn" else "https://www.python.org/projects/phase08"

    def track(name):
        def discover(*args, **kwargs):
            calls.append(name)
            return [Candidate(url, "Proof workflow", winner=name in {"domestic", "devpost"})]
        return discover

    for attr, name in (("discover_domestic", "domestic"), ("discover_devpost", "devpost"),
                       ("discover_github", "github"), ("discover_gitee", "gitee")):
        monkeypatch.setattr(collection, attr, track(name))
    monkeypatch.setattr(collection, "discover_papers", lambda *_: pytest.fail("Unexpected paper fetch"))

    def network(request):
        if str(request.url) != url:
            return httpx.Response(503)
        return httpx.Response(200, html="<title>Proof workflow</title><main>Proof workflow 在官方赛事公示中获一等奖，"
                                         "原文记录了项目公开成果。</main>")

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network), schedule_clock=today)
    with TestClient(app) as client:
        if section == "github" and region == "cn":
            response = client.put(f"{API}/settings", json={"enabledSections": [section], "defaultRegionScope": region})
            assert response.status_code == 200
            result = collect(client, section="all")
        else:
            result = collect(client, section=section, region=region, sections=[section])
        assert result["status"] == "done", result
        detail = client.get(f"{API}/archives/daily/{DAY}", params={"section": section}).json()
        article, = detail["articles"]
        assert (article["section"], article["region"], article["primaryUrl"]) == (section, region, url)
        assert (data_dir / detail["mdPath"]).is_file()
    assert calls == expected


def test_domestic_paper_collection_uses_openalex_cn_affiliations():
    calls = []

    def network(request):
        calls.append(request.url.host)
        assert request.url.host == "api.openalex.org"
        assert request.url.params["filter"] == "institutions.country_code:CN"
        return httpx.Response(200, json={"results": [{
            "id": "https://openalex.org/W1234", "title": "以可信引文验证模型输出", "publication_date": DAY,
            "cited_by_count": 8, "abstract_inverted_index": {"原文核实论断": [0], "提高查询可靠性": [1]},
            "authorships": [{"author": {"display_name": "Wei Zhang"}, "institutions": [
                {"display_name": "Tsinghua University", "country_code": "CN"},
            ]}],
            "primary_location": {"landing_page_url": "https://doi.org/10.1234/fixture",
                                 "source": {"display_name": "Test journal"}},
        }]})

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network), schedule_clock=today)
    with TestClient(app) as client:
        result = collect(client, section="papers", region="cn")
        assert result["status"] == "done" and result["addedCount"] == 1
        detail = client.get(f"{API}/archives/daily/{DAY}", params={"section": "papers"}).json()
        [item] = detail["articles"]
        assert item["region"] == "cn" and item["primaryUrl"] == "https://doi.org/10.1234/fixture"
    assert calls == ["api.openalex.org"]


def test_default_radar_includes_new_papers_and_existing_boards(monkeypatch):
    calls = set()

    def track(board):
        def discover(*args, **kwargs):
            calls.add(board)
            return []
        return discover

    monkeypatch.setattr(collection, "discover_devpost", track("awards"))
    monkeypatch.setattr(collection, "discover_github", track("github"))

    def network(request):
        calls.add(request.url.host)
        if request.url.host == "export.arxiv.org":
            return atom(PAPER_ID, 1)
        if request.url.host == "huggingface.co":
            return httpx.Response(200, json=[])
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(503)

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network), schedule_clock=today)
    with TestClient(app) as client:
        assert collect(client, region="global")["status"] == "done"
        assert client.get(f"{API}/projects", params={"section": "papers"}).json()["total"] == 1
    assert {"awards", "github", "export.arxiv.org", "huggingface.co", "api.openalex.org",
            "hn.algolia.com"} <= calls


@pytest.mark.parametrize(("language", "summary", "phrase", "heading"), [
    ("zh", FACTS, "准确率 94.2%", "## 1. ["),
    ("en", "原始赛事公示记录了项目名称和已验证的技术结论。", "The original source states", "## 1. ["),
    ("original", FACTS, "open evaluation", "## 1. ["),
    ("original", "原始赛事公示记录了项目名称和已验证的技术结论。", "原始赛事公示", "## 1. ["),
])
def test_editorial_language_keeps_evidence_and_single_fold(language, summary, phrase, heading, data_dir):
    def fetch(request):
        return httpx.Response(200, html=f"<title>Research proof</title><main><p>{summary}</p></main>")

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(fetch), schedule_clock=today)
    with TestClient(app) as client:
        assert client.put(f"{API}/settings", json={"outputLanguage": language}).status_code == 200
        url = "https://www.python.org/phase08/proof"
        record = client.post(f"{API}/projects/manual", json={"url": url}).json()
        assert record["outputLanguage"] == language and phrase in record["editorialBody"]
        detail = client.get(f"{API}/archives/daily/{DAY}").json()
        md = detail["markdown"]
        assert heading in md and f"]({url})" in md
        assert "<details>" in md and md.count("<details") == 1 and md.rstrip().endswith("</details>")
        assert "| --- |" not in md and summary in md.split("<details>", 1)[1]
        assert "\n\n".join(detail["articles"][0]["paragraphs"]) == record["editorialBody"]
        assert client.put(f"{API}/settings", json={"auditDefaultExpanded": True}).status_code == 200
        changed = (data_dir / detail["mdPath"]).read_text()
        assert changed.count("<details open>") == 1
        export = client.post(f"{API}/export", json={"format": "markdown", "dates": [DAY], "includeAuditTrail": True}).json()
        assert "<details open>" in export["content"] and "09:10:11" in export["content"]

import base64
from dataclasses import replace
from io import BytesIO

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.config import Settings
from app.connectors.cn_sources.content_extractor import extract_notice
from app.connectors.cn_sources.free_search import discover_domestic, search_public_web
from app.connectors.cn_sources.gitee_bilibili_connector import bilibili_article, discover_gitee
from app.connectors.global_sources.devpost_community_connector import (
    devpost_article, discover_arxiv, discover_devpost, discover_hn,
)
from app.connectors.global_sources.github_connector import dependency_tags, discover_github, enrich_repo
from app.fetching import FetchError, FetchedDocument, open_fetcher
from app.provenance_gate import metric_occurs, normalize_text

REPO = "https://github.com/encode/fixture"
GITEE = "https://gitee.com/openeuler/fixture"
COMMIT = "2026-12-01T10:11:12Z"
BASE = "https://api.github.com/repos/encode/fixture"


def github_metadata(url=REPO):
    return {
        "full_name": "encode/fixture", "html_url": url, "stargazers_count": 202,
        "forks_count": 31, "open_issues_count": 2, "license": {"spdx_id": "MIT"},
        "language": "Python", "description": "A project with reproducible evidence.",
        "private": False, "temp_clone_token": "do-not-store-this",
    }


def api_file(text):
    return httpx.Response(200, json={"encoding": "base64", "content": base64.b64encode(text.encode()).decode()})


def mock_github(request):
    route = str(request.url)
    if route == BASE:
        return httpx.Response(200, json=github_metadata())
    if route == BASE + "/commits?per_page=1":
        return httpx.Response(200, json=[{"sha": "f001", "commit": {"committer": {"date": COMMIT}}}])
    if route == BASE + "/readme":
        return api_file("# Fixture project\n\nOur benchmark reports F1: 94.2%. Measured latency: 18 ms.")
    if route == BASE + "/languages":
        return httpx.Response(200, json={"Python": 800, "JavaScript": 200})
    if route == BASE + "/contents":
        return httpx.Response(200, json=[{"name": "pyproject.toml"}, {"name": "package.json"}])
    if route == BASE + "/contents/pyproject.toml":
        return api_file('[project]\nname="fixture"\ndependencies=["fastapi>=0.115", "pydantic"]')
    if route == BASE + "/contents/package.json":
        return api_file('{"dependencies":{"react":"^19.0.0","axios":"^1.0.0"}}')
    return httpx.Response(404)


def test_github_search_api_uses_query_and_optional_token():
    def handler(request):
        assert request.url.path == "/search/repositories"
        assert request.url.params["q"] == "document index stars:>20"
        assert request.headers["authorization"] == "Bearer ghp_test-only-not-a-real-secret"
        return httpx.Response(200, json={"items": [github_metadata()]})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        hits = discover_github(fetcher, "document index", 4, "ghp_test-only-not-a-real-secret", radar=False)
    assert [hit.url for hit in hits] == [REPO]


@pytest.mark.parametrize("status", [403, 429])
def test_github_search_falls_back_to_html_and_trending(status):
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(status)
        assert "authorization" not in request.headers
        if request.url.path == "/search":
            return httpx.Response(200, html="<html>Results temporarily empty</html>")
        assert request.url.path == "/trending"
        return httpx.Response(200, html='<article><h2><a href="/encode/fixture">encode / fixture</a></h2></article>')

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        hits = discover_github(fetcher, "fixture", 5, "", radar=False)
        radar = discover_github(fetcher, "", 5, "", radar=True)
    assert [hit.url for hit in hits] == [REPO]
    assert [hit.url for hit in radar] == [REPO]


def test_github_readme_and_repository_telemetry_from_public_metadata():
    with open_fetcher(Settings(), httpx.MockTransport(mock_github)) as fetcher:
        details = enrich_repo(fetcher, Settings(), REPO)
    repo = details.telemetry
    assert (repo.stars, repo.forks, repo.issues, repo.license) == (202, 31, 2, "MIT")
    assert repo.last_commit_iso == COMMIT
    assert {"Python 80.0%", "JavaScript 20.0%", "FastAPI", "Pydantic", "React", "Axios",
            "pyproject.toml", "package.json"} <= set(repo.stack)
    assert "待累计" in repo.stars_delta
    readme = next(item for item in details.evidence if item.source.url.endswith("/readme"))
    assert ("F1", "94.2%") in readme.metrics
    assert ("latency", "18 ms") in readme.metrics
    assert all(metric_occurs(value, normalize_text(readme.text)) for _, value in readme.metrics)
    assert all("do-not-store-this" not in item.text for item in details.evidence)


@pytest.mark.parametrize(("name", "contents", "expected"), [
    ("Cargo.toml", '[dependencies]\nserde = "1"\ntokio = "1"', ["Serde", "Tokio"]),
    ("go.mod", "module project\nrequire github.com/gin-gonic/gin v1.9.1\n", ["Gin"]),
])
def test_manifest_sniffers(name, contents, expected):
    assert dependency_tags(name, contents) == expected


def test_repo_html_fallback_on_rate_limit_extracts_visible_values():
    markup = '''
      <meta name="octolytics-dimension-repository_nwo" content="encode/fixture">
      <article class="markdown-body"><h1>Fixture</h1><p>README: accuracy 92%.</p></article>
      <a href="/encode/fixture/stargazers" title="1,245">1.2k stars</a>
      <a href="/encode/fixture/forks">42 forks</a>
    '''

    def handler(req):
        return httpx.Response(429) if req.url.host == "api.github.com" else httpx.Response(200, html=markup)

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        details = enrich_repo(fetcher, Settings(), REPO)
    assert details.telemetry.has_repo and details.telemetry.stars == 1245 and details.telemetry.forks == 42
    assert details.evidence[0].source.url == REPO


def test_devpost_winners_and_explicit_github_association():
    results = '''
      <article><a href="/software/fixture"><h3>Fixture</h3></a><span class="winner-badge">Winner</span></article>
      <article><a href="/software/runner-up"><h3>Other</h3></a></article>
    '''
    detail = f'''
      <html><head><title>Fixture | Devpost</title></head><main><h1 id="app-title">Fixture</h1>
      <div id="app-details-left"><p>Evidence-first results are published on GitHub.</p><a href="{REPO}">Source</a></div>
      <div id="app-prizes">Grand Prize Winner</div>
      <div id="app-hackathon"><a href="https://event.devpost.com">Engineering Hackathon</a></div></main></html>
    '''

    def handler(req):
        assert req.url.params.get("query") == "fixture" or req.url.path.endswith("/fixture")
        return httpx.Response(200, html=results if req.url.path.endswith("/search") else detail)

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        hits = discover_devpost(fetcher, "fixture", 5, winners_only=True)
        article = devpost_article(fetcher.get(hits[0].url))
    assert len(hits) == 1 and article.name == "Fixture"
    assert "Other" not in hits[0].support.text
    assert article.award.event == "Engineering Hackathon"
    assert "Grand Prize" in article.evidence[0].source.quote and REPO in article.links


def test_hn_and_arxiv_are_backed_by_actual_api_snapshots():
    atom = '''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <id>https://arxiv.org/abs/2401.10000</id><title>Fixture evidence system</title>
      <summary>Documented paper metadata contains the reproducible technical method.</summary>
      </entry><entry><id>https://arxiv.org/abs/2401.10001</id><title>Other paper</title>
      <summary>Results attributed exclusively to a different paper.</summary></entry></feed>'''

    def handler(request):
        if request.url.host == "hn.algolia.com":
            return httpx.Response(200, json={"hits": [
                {"title": "Fixture project", "objectID": "17", "points": 81, "num_comments": 9, "url": REPO},
                {"title": "Other project", "objectID": "18", "points": 57},
            ]})
        assert request.url.params["search_query"] == 'all:"fixture"'
        return httpx.Response(200, content=atom, headers={"content-type": "application/atom+xml"})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        hn, other_hn = discover_hn(fetcher, "fixture", 3)
        paper, other_paper = discover_arxiv(fetcher, "fixture", 3)
    assert hn.url == REPO and hn.support.source.domain == "hn.algolia.com"
    assert hn.support.metrics == (("Hacker News 点数", "81"), ("Hacker News 评论数", "9"))
    assert '81' in hn.support.text and hn.support.source.quote in hn.support.text
    assert paper.url == "https://arxiv.org/abs/2401.10000"
    assert paper.support.source.quote in paper.support.text
    assert "Other project" not in hn.support.text and "Fixture project" not in other_hn.support.text
    assert "Other paper" not in paper.support.text and "Fixture evidence" not in other_paper.support.text


def test_free_search_fallback_and_domestic_query_groups():
    requested = []
    pdf_url = "https://www.tiaozhanbei.net/notice.pdf"

    def handler(request):
        requested.append(request)
        if request.url.host.endswith("bing.com"):
            return httpx.Response(503)
        return httpx.Response(200, html=f'<a class="result__a" href="{pdf_url}">挑战杯 项目公示</a>')

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        hits = search_public_web(fetcher, "挑战杯 获奖", 2)
        domestic = discover_domestic(fetcher, "证据抽取", 4, radar=False)
    assert [hit.url for hit in hits] == [pdf_url]
    assert [hit.url for hit in domestic] == [pdf_url]
    assert any("挑战杯" in req.url.params.get("q", "") for req in requested)
    assert any(req.url.host.endswith("duckduckgo.com") for req in requested)


def test_bing_rss_and_bilibili_gitee_proof():
    video_url = "https://www.bilibili.com/video/BV1PVFixture"
    rss = f'<rss><channel><item><title>证据 工具</title><link>{video_url}</link></item></channel></rss>'

    def handler(req):
        if req.url.host == "cn.bing.com":
            return httpx.Response(200, content=rss, headers={"content-type": "application/rss+xml"})
        if req.url.path == "/explore":
            return httpx.Response(200, html=f'<article class="project-item"><a href="{GITEE}">Fixture</a></article>')
        if req.url.host == "www.bilibili.com":
            return httpx.Response(200, html=f'''
              <meta property="og:title" content="Fixture">
              <meta name="description" content="公开的技术演示中包含项目代码链接 {GITEE}">
              <div class="video-desc"><a href="{GITEE}">代码</a></div>
            ''')
        if req.url.path.endswith("/readme"):
            return api_file("工程演示项目源码正文，准确率 93.7%。")
        if req.url.path.endswith("/commits"):
            return httpx.Response(200, json=[{"commit": {"committer": {"date": COMMIT}}}])
        return httpx.Response(200, json=github_metadata(url=GITEE))

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        [hit] = search_public_web(fetcher, "技术演示", 2)
        [repo] = discover_gitee(fetcher, 2)
        article = bilibili_article(fetcher.get(hit.url))
        details = enrich_repo(fetcher, Settings(), repo.url)
    assert article.video_url == video_url and GITEE in article.links
    assert details.telemetry.last_commit_iso == COMMIT
    assert any(("准确率", "93.7%") in item.metrics for item in details.evidence)


def notice_bytes():
    texts = (
        "2026年挑战杯 获奖记录\n作品名称：另一课题  获奖等级：二等奖",
        "2026年挑战杯 获奖公示\n作品名称：证据引擎  获奖等级：全国一等奖",
    )
    chars = dict.fromkeys("".join(texts).replace("\n", ""))
    codes = {char: i for i, char in enumerate(chars, 1)}
    cmap = "\n".join(f"<{i:02X}> <{char.encode('utf-16be').hex()}>" for char, i in codes.items())
    to_unicode = DecodedStreamObject()
    to_unicode.set_data(f'''
    /CIDInit /ProcSet findresource begin 12 dict begin begincmap
    1 begincodespacerange <00> <FF> endcodespacerange
    {len(codes)} beginbfchar
    {cmap}
    endbfchar endcmap CMapName currentdict /CMap defineresource pop end end
    '''.encode())
    output = BytesIO()
    with PdfWriter() as writer:
        writer.add_metadata({"/Title": "2026 挑战杯 获奖公示"})
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/ToUnicode"): to_unicode,
        })
        for text in texts:
            page = writer.add_blank_page(500, 220)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            stream = DecodedStreamObject()
            lines = ["".join(f"{codes[char]:02X}" for char in line) for line in text.splitlines()]
            stream.set_data(f"BT /F1 12 Tf 20 180 Td <{lines[0]}> Tj 0 -20 Td <{lines[1]}> Tj ET".encode())
            page.replace_contents(stream)
        writer.write(output)
    return output.getvalue()


def test_pdf_page_anchor_preserves_award_row_and_unicode():
    document = FetchedDocument(
        url="https://www.tiaozhanbei.net/notice.pdf",
        body=notice_bytes(), content_type="application/pdf", encoding=None,
        http_code=200, reason="OK", fetched_at="2026-12-09T08:30:00Z",
    )
    [article] = extract_notice(document, "证据引擎")
    assert article.name == "证据引擎" and article.award.tier == "全国一等奖" and article.award.year == "2026"
    [proof] = article.evidence
    assert proof.source.url.endswith(".pdf#page=2")
    assert "作品名称：证据引擎" in proof.source.quote and proof.source.quote in normalize_text(proof.text)
    assert "另一课题" not in proof.text
    with pytest.raises(FetchError, match="页码"):
        extract_notice(replace(document, url=document.url + "#page=3"), "")


def test_devpost_public_json_software_payload_preserves_verified_winner_flag():
    def handler(request):
        assert request.url.path == "/software/search"
        return httpx.Response(200, json={"total_count": 2, "software": [
            {"name": "Fixture", "url": "https://devpost.com/software/fixture", "winner": True,
             "tagline": "Technical evidence archives", "members": ["unneeded metadata"]},
            {"name": "Other", "url": "https://devpost.com/software/other", "winner": False},
        ]})
    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        [hit] = discover_devpost(fetcher, "fixture", 3, winners_only=True)
        selected, other = discover_devpost(fetcher, "fixture", 3, winners_only=False)
    assert "Other" not in selected.support.text and "Fixture" not in other.support.text
    assert hit.winner and hit.title == "Fixture"
    assert '"winner": true' in hit.support.source.quote
    assert "unneeded metadata" not in hit.support.text


def test_github_radar_with_topic_uses_its_search_results():
    def search(req):
        assert req.url.path == "/search/repositories"
        assert req.url.params["q"] == "fixture stars:>20"
        return httpx.Response(200, json={"items": [github_metadata()]})

    with open_fetcher(Settings(), httpx.MockTransport(search)) as fetcher:
        assert [item.url for item in discover_github(fetcher, "fixture", 1, "", radar=True)] == [REPO]


@pytest.mark.parametrize("query", ["", "OpenHarmony"])
def test_gitee_uses_public_search_for_topics_and_unavailable_gallery(query):
    paths = []

    def respond(req):
        paths.append(req.url.host)
        if req.url.host == "gitee.com":
            return httpx.Response(405)
        assert req.url.params["q"] == (query or "开源")
        return httpx.Response(200, json={"hits": {"hits": [
            {"fields": {"url": [REPO]}}, {"fields": {"url": [GITEE]}},
        ]}})

    with open_fetcher(Settings(), httpx.MockTransport(respond)) as fetcher:
        assert [item.url for item in discover_gitee(fetcher, 2, query=query)] == [GITEE]
    assert paths == (["so.gitee.com"] if query else ["gitee.com", "so.gitee.com"])

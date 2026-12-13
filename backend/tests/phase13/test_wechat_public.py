from hashlib import sha256

import httpx
import pytest

from app.analytics.due_diligence import run_due_diligence
from app.config import Settings
from app.connectors.cn_sources import wechat_public as source
from app.connectors.cn_sources.crawl4ai_fetcher import RenderedDocument
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.workspace.brief import single_brief

ARTICLE = """
<html><title>微信公开赛事报道</title><body>
<h1 id="activity-name">公开赛事团队作品展示</h1>
<a id="js_name">赛事组委会</a>
<div id="js_content"><p>这是赛事公开作品的正文。</p><p>本段记录作品如何验证技术假设。</p></div>
</body></html>
""".encode("utf-8")
SHORT_URL = "https://mp.weixin.qq.com/s/Test_A"
SOGOU_PAGE = "https://weixin.sogou.com/weixin"
HTML_HEADERS = {"content-type": "text/html; charset=utf-8"}


def test_article_urls_retain_identity_without_tracking():
    assert source.canonical_wechat_url(SHORT_URL + "?scene=3#old") == SHORT_URL
    first = "https://mp.weixin.qq.com/s?mid=111&__biz=MzTest%3D&idx=2"
    second = first.replace("mid=111", "mid=112")
    assert source.canonical_wechat_url(first + "&sn=abc") == (
        "https://mp.weixin.qq.com/s?__biz=MzTest%3D&mid=111&idx=2"
    )
    assert source.canonical_wechat_url(second) != source.canonical_wechat_url(first)
    assert source.article_url(first + "&sn=abc&key=private") == (
        "https://mp.weixin.qq.com/s?__biz=MzTest%3D&mid=111&idx=2&sn=abc"
    )
    for invalid in (
        "https://mp.weixin.qq.com/s",
        "https://mp.weixin.qq.com/mp/verify",
        "https://mp.weixin.qq.com:81/s/Test",
        "https://mp.weixin.qq.com.us/s/Test",
        "https://mp.weixin.qq.com/s?__biz=A&mid=2&idx=1&mid=3",
    ):
        assert not source.article_url(invalid)


def test_diligence_records_article_metadata_and_exact_bytes(repository):
    requests = []

    def fetch(request):
        requests.append(str(request.url))
        assert "authorization" not in request.headers and not request.headers.get("cookie")
        return httpx.Response(200, headers=HTML_HEADERS, content=ARTICLE)

    report = run_due_diligence(
        SHORT_URL + "?scene=3",
        repository=repository, settings=Settings(),
        transport=httpx.MockTransport(fetch),
    )
    assert requests == [SHORT_URL]
    assert report.kind == "article" and not report.award_status
    assert report.title == "公开赛事团队作品展示" and report.publisher == "赛事组委会"
    assert "正文" in report.description
    proof, = report.evidence
    assert proof.anchor == "js_content" and proof.sha256 == sha256(ARTICLE).hexdigest()
    assert repository.snapshots.read_blob(proof.sha256) == ARTICLE
    exported = single_brief(report)
    assert "赛事组委会" in exported and SHORT_URL + "#js_content" in exported
    assert "赛后活动状态" not in exported


def test_fetch_rejects_private_or_cross_origin_redirect_before_request():
    requests = []

    def fetch(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://api.github.com/s/Test_A"})

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        with pytest.raises(FetchError, match="公开采集范围"):
            source.fetch_wechat_article(PublicFetcher(client, 2), SHORT_URL)
    assert requests == [SHORT_URL]


def test_challenge_is_not_rendered(monkeypatch):
    monkeypatch.setattr(source, "renderer_available", lambda: pytest.fail("checkpoint reached renderer"))
    checkpoint = (
        "<html><script src='/verify.js'></script><title>微信</title>"
        "<body><p>当前访问环境异常，请输入验证码</p></body></html>"
    )
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, headers=HTML_HEADERS, text=checkpoint,
    ))) as client:
        with pytest.raises(FetchError, match="需要验证"):
            source.fetch_wechat_article(PublicFetcher(client, 2), SHORT_URL)


def test_eligible_shell_uses_renderer_and_returns_exact_rendered_body(monkeypatch):
    monkeypatch.setattr(source, "renderer_available", lambda: True)
    shell = b"<html><body><script src='/article.js'></script><article id='js_content'></article></body></html>"

    def render(url, *, initial, timeout, fetcher):
        assert fetcher is network
        assert url == SHORT_URL and initial.body == shell
        assert 1 <= timeout <= 12
        return source_document

    document = FetchedDocument(SHORT_URL, ARTICLE, "text/html", "utf-8", 200, "OK", "2026-12-11T12:00:00Z")
    source_document = RenderedDocument(document, "", 100)
    monkeypatch.setattr(source, "render_public_page", render)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, headers=HTML_HEADERS, content=shell,
    ))) as client:
        network = PublicFetcher(client, 2)
        article = source.fetch_wechat_article(network, SHORT_URL)
    assert article.rendered and article.document.body == ARTICLE


def test_sogou_discovers_direct_link_http_and_literal_js_redirect(monkeypatch):
    monkeypatch.setattr(source, "NEXT_SEARCH", 0.0)
    requests = []

    def fetch(request):
        requests.append(str(request.url))
        if request.url.path == "/weixin":
            assert request.url.params.get("type") == "2"
            return httpx.Response(200, headers=HTML_HEADERS, text=(
                '<ul class="news-list"><li><h3><a href="/link?url=first">甲</a></h3>'
                '<li><h3><a href="/link?url=second">乙</a></h3>'
                f'<li><h3><a href="{SHORT_URL}?scene=3">丙</a></h3></ul>'
            ))
        if request.url.params.get("url") == "first":
            return httpx.Response(302, headers={"location": SHORT_URL})
        if request.url.params.get("url") == "second":
            return httpx.Response(200, headers=HTML_HEADERS, text=(
                "<script>var url = '';\nurl += 'https://mp.weixin.qq.com';\n"
                "url += '/s/Test_B';\nwindow.location.href = url;</script>"
            ))
        return httpx.Response(200, headers=HTML_HEADERS, content=ARTICLE)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        network = PublicFetcher(client, 2)
        assert source.discover_wechat_articles(network, "高校竞赛") == [SHORT_URL, SHORT_URL.replace("_A", "_B")]
        assert not source.discover_wechat_articles(network, "项目发布")
    assert len(requests) == 4


def test_sogou_checkpoint_redirect_triggers_backoff_without_request(monkeypatch):
    monkeypatch.setattr(source, "NEXT_SEARCH", 0.0)
    requests = []

    def fetch(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "/antispider/"})

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        network = PublicFetcher(client, 2)
        assert not source.discover_wechat_articles(network, "赛事")
        assert source.NEXT_SEARCH >= source.monotonic() + source.SOGOU_COOLDOWN
        assert not source.discover_wechat_articles(network, "竞赛")
    assert len(requests) == 1 and requests[0].startswith(SOGOU_PAGE)

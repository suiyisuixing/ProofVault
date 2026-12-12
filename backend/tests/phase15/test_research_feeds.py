from threading import Event

import httpx

from app.config import Settings
from app.connectors.cn_sources import cn_feeds_and_wechat as feeds
from app.fetching import FetchedDocument, open_fetcher
from app.research_feed_config import DEFAULT_RESEARCH_FEED_URLS


def test_open_source_presets_keep_technical_sources_and_exclude_consumer_news():
    actual = DEFAULT_RESEARCH_FEED_URLS
    assert len(actual) == 11
    assert all(url not in actual for url in ("https://www.ithome.com/rss/", "https://www.jiqizhixin.com/rss"))
    assert all(url in actual for url in (
        "https://www.oschina.net/news/rss", "https://blog.gitee.com/feed",
        "https://www.infoq.cn/feed", "https://www.solidot.org/index.rss",
    ))


def test_feed_document_preserves_repository_links_before_flattening():
    xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Projects</title>
        <entry><title>Open-source research</title><link href="https://www.qbitai.com/2026/12/1"/>
        <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">
          <a href="https://github.com/ResearchLab/UsefulModel/tree/main">implementation</a>
          <p>Mirror at https://gitee.com/research-lab/useful-model</p>
        </div></content></entry></feed>"""
    article = feeds.parse_feed(FetchedDocument("https://www.qbitai.com/feed", xml, "application/atom+xml", "utf-8",
                                                200, "", ""))[0]
    assert article.repository_urls == ("https://github.com/ResearchLab/UsefulModel",
                                       "https://gitee.com/research-lab/useful-model")
    assert "implementation" in article.summary
    assert article.document.body == xml


def test_native_daily_papers_scope_and_structured_repository_url():
    payload = b"""[{
        "paper":{"id":"2605.01234","title":"Robot control","summary":"Control policy.",
                 "githubRepo":"https://github.com/robot-lab/controller","publishedAt":"2026-05-08T10:30:00Z"}
    }]"""
    daily = FetchedDocument("https://huggingface.co/api/daily_papers", payload, "application/json", "utf-8", 200, "", "")
    (paper,) = feeds.parse_feed(daily)
    assert paper.url == "https://huggingface.co/papers/2605.01234"
    assert paper.repository_urls == ("https://github.com/robot-lab/controller",)
    external = FetchedDocument("https://example.com/api/daily_papers", payload, "application/json", "utf-8", 200, "", "")
    assert feeds.parse_feed(external) is None


def test_successful_source_delivers_before_blocked_source_hits_deadline(monkeypatch):
    fast = "https://www.infoq.cn/feed"
    slow = "https://www.datafountain.cn/feed.xml"
    body = b"""<rss version="2.0"><channel><title>Research</title><item>
        <title>Open project</title><link>https://www.infoq.cn/article/research</link>
        </item></channel></rss>"""
    release = Event()
    calls = []
    monkeypatch.setattr(feeds, "FEED_WALL_TIMEOUT", 0.5)

    def network(request):
        if str(request.url) == slow:
            release.wait(timeout=3)
        return httpx.Response(200, content=body)

    def ready(report, fresh):
        assert not release.is_set()
        calls.append((report.url, [item.title for item in fresh]))

    try:
        with open_fetcher(Settings(), httpx.MockTransport(network)) as fetcher:
            result = feeds.poll_public_feeds(fetcher, [slow, fast], limit=2, on_ready=ready)
            assert calls == [(fast, ["Open project"])]
            assert result.status == "degraded"
            assert [(item.url, item.status, item.http_status) for item in result.sources] == [
                (slow, "timeout", None), (fast, "ready", 200),
            ]
            assert [item.title for item in result.items] == ["Open project"]
    finally:
        release.set()

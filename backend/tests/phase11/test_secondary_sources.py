import json

import httpx
import pytest

from app.connectors.cn_sources.crawl4ai_fetcher import render_public_page, should_render
from app.connectors.cn_sources.wewe_rss_connector import parse_feed, poll_wewe
from app.config import Settings
from app.fetching import FetchError, FetchedDocument, open_fetcher


def captured(body, *, content_type="text/html", url="https://www.datafountain.cn/competitions", status=200):
    return FetchedDocument(url, body.encode(), content_type, "utf-8", status, "OK", "2026-12-11T08:00:00Z")


@pytest.mark.parametrize("document,expected", [
    (captured('<html><head><title>赛果</title></head><div id="app"></div><script src="app.js"></script></html>'), True),
    (captured('<html><div id="app">' + "获奖正文" * 200 + '</div><script src="app.js"></script></html>'), False),
    (captured('<html><head><title>安全验证</title></head><script src="app.js"></script></html>'), False),
    (captured('<html><body>static</body></html>'), False),
    (captured('{"status":"ok"}', content_type="application/json"), False),
    (captured('<script src="app.js"></script>', url="https://localhost/"), False),
    (captured('<script src="app.js"></script>', status=403), False),
])
def test_dynamic_fallback_requires_public_application_shell(document, expected):
    assert should_render(document) is expected


def test_renderer_rejects_local_target_before_launch():
    with pytest.raises(FetchError, match="动态渲染范围"):
        render_public_page("http://127.0.0.1:4000/")


@pytest.mark.parametrize("payload, expected_summary", [
    ('''<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>正式赛果</title><link rel="self" href="https://feeds.proofvault.ai/feed"/>
          <link rel="alternate" href="https://mp.weixin.qq.com/s/primary"/>
          <summary type="html">&lt;p&gt;正文摘要&lt;/p&gt;</summary>
          <published>2026-12-10T20:31:00+08:00</published></entry>
          <entry><title>恶意内网地址</title><link href="http://127.0.0.1:4000/"/></entry>
          <entry><title>其他站点</title><link href="https://www.github.com/users/"/></entry>
        </feed>''', "正文摘要"),
    ('''<rss><channel><item><title>正式赛果</title><link>https://mp.weixin.qq.com/s/primary</link>
          <description><![CDATA[<p>正文摘要</p>]]></description>
          <pubDate>Thu, 10 Dec 2026 20:31:00 +0800</pubDate></item></channel></rss>''', "正文摘要"),
    (json.dumps({"version": "https://jsonfeed.org/version/1", "items": [{
        "url": "https://mp.weixin.qq.com/s/primary", "title": "正式赛果",
        "content_text": "正文摘要", "date_published": "2026-12-10T12:31:00Z",
    }]}), "正文摘要"),
])
def test_subscription_formats_preserve_raw_evidence(payload, expected_summary):
    doc = captured(payload, content_type="application/xml", url="http://127.0.0.1:4000/feeds/all.atom")
    items = parse_feed(doc, official_account=True)
    assert items is not None and len(items) == 1
    assert items[0].url == "https://mp.weixin.qq.com/s/primary"
    assert items[0].summary == expected_summary
    assert items[0].published_at == "2026-12-10T12:31:00.000000Z"
    assert items[0].document is doc


def test_feed_rejects_external_xml_entities():
    doc = captured('<!DOCTYPE rss [<!ENTITY bad SYSTEM "file:///etc/hosts">]><rss><channel>&bad;</channel></rss>')
    assert parse_feed(doc) is None


def test_relay_offline_invalid_configuration_and_empty_login():
    empty = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>WeWe-RSS All</title></feed>'

    def check_request(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.path == "/feeds/all.atom"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(200, stream=httpx.ByteStream(empty), headers={"Content-Type": "application/atom+xml"})

    relay = httpx.MockTransport(check_request)
    assert poll_wewe(base_url="http://localhost:4000", local_transport=relay).status == "needs_auth"
    assert poll_wewe(base_url="http://127.0.0.1:4000/login", local_transport=relay).status == "not_configured"
    assert poll_wewe(base_url="https://www.wewe-rss.dev", local_transport=relay).status == "not_configured"
    unavailable = httpx.MockTransport(lambda _: httpx.Response(503))
    assert poll_wewe(base_url="http://127.0.0.1:4000", local_transport=unavailable).status == "offline"


def test_ready_feed_sorts_and_deduplicates_articles():
    payload = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Earlier</title><link href="https://mp.weixin.qq.com/s/x"/>
        <updated>2026-12-10T10:00:00Z</updated></entry>
      <entry><title>Later</title><link href="https://mp.weixin.qq.com/s/x#fragment"/>
        <updated>2026-12-10T13:00:00Z</updated></entry>
      <entry><title>New</title><link href="https://mp.weixin.qq.com/s/y"/>
        <published>2026-12-10T14:00:00Z</published></entry>
      </feed>'''
    relay = httpx.MockTransport(lambda _: httpx.Response(200, stream=httpx.ByteStream(payload)))
    result = poll_wewe(base_url="http://127.0.0.1:4000", local_transport=relay)
    assert result.status == "ready"
    assert [entry.title for entry in result.items] == ["New", "Later"]


def test_direct_public_feeds_continue_when_companion_is_offline():
    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Public update</title><link href="https://www.datafountain.cn/competitions"/>
      <published>2026-12-10T14:00:00Z</published></entry></feed>'''
    unavailable = httpx.MockTransport(lambda _: httpx.Response(503))
    external = httpx.MockTransport(lambda _: httpx.Response(200, content=atom))
    with open_fetcher(Settings(), external) as fetcher:
        result = poll_wewe(fetcher, base_url="http://127.0.0.1:4000", local_transport=unavailable,
                           external_urls=("https://www.datafountain.cn/feed.xml",))
    assert result.status == "offline"
    assert [entry.url for entry in result.items] == ["https://www.datafountain.cn/competitions"]
    assert result.items[0].document.body == atom


def test_browser_response_metadata_preserves_policy_without_cookies():
    policy = "default-src 'self'; object-src 'none'"
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=b"<html></html>", headers={
        "Content-Type": "text/html", "Content-Security-Policy": policy, "Set-Cookie": "example=irrelevant",
        "Access-Control-Allow-Origin": "https://tianchi.aliyun.com",
    }))
    with open_fetcher(Settings(), transport) as fetcher:
        document = fetcher.get("https://tianchi.aliyun.com/")
    assert dict(document.response_headers) == {
        "content-security-policy": policy, "access-control-allow-origin": "https://tianchi.aliyun.com",
    }

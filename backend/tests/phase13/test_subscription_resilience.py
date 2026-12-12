import httpx
import pytest

from app import fetching
from app.config import Settings
from app.connectors.cn_sources.cn_feeds_and_wechat import poll_public_feeds
from app.fetching import open_fetcher


def test_invalid_utc_offset_keeps_other_subscription_entries():
    body = b"""<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Out of range</title><link href="https://mp.weixin.qq.com/s/legacy"/>
      <published>0001-01-01T00:00:00+00:01</published></entry>
      <entry><title>Current</title><link href="https://mp.weixin.qq.com/s/current"/>
      <published>2026-12-11T10:00:00+08:00</published></entry>
      </feed>"""
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=httpx.ByteStream(body)))

    with open_fetcher(Settings(), transport) as fetcher:
        result = poll_public_feeds(fetcher, ["https://www.datafountain.cn/feed.xml"])

    assert result.status == "ready"
    assert [(item.title, item.published_at) for item in result.items] == [
        ("Current", "2026-12-11T02:00:00.000000Z"),
        ("Out of range", ""),
    ]


def test_public_feed_budget_checks_partial_chunks_without_buffering(monkeypatch):
    now = 0.0

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal now
            now = 6.0
            yield b"<"
            pytest.fail("The deadline must be checked after reading the partial chunk")

    monkeypatch.setattr(fetching, "monotonic", lambda: now)
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, stream=Trickle(), headers={"Content-Encoding": "Identity"},
    ))
    with open_fetcher(Settings(), transport) as fetcher:
        result = poll_public_feeds(fetcher, ["https://www.datafountain.cn/feed.xml"])
    assert result.status == "offline" and result.items == ()

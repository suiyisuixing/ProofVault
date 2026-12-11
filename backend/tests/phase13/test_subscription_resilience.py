import httpx
import pytest

from app.connectors.cn_sources import wewe_rss_connector as relay
from app.fetching import FetchError


def test_invalid_utc_offset_keeps_other_subscription_entries():
    body = b"""<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Out of range</title><link href="https://mp.weixin.qq.com/s/legacy"/>
      <published>0001-01-01T00:00:00+00:01</published></entry>
      <entry><title>Current</title><link href="https://mp.weixin.qq.com/s/current"/>
      <published>2026-12-11T10:00:00+08:00</published></entry>
      </feed>"""
    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=httpx.ByteStream(body)))

    result = relay.poll_wewe(base_url=relay.DEFAULT_BASE_URL, local_transport=transport)

    assert result.status == "ready"
    assert [(item.title, item.published_at) for item in result.items] == [
        ("Current", "2026-12-11T02:00:00.000000Z"),
        ("Out of range", ""),
    ]


def test_loopback_budget_checks_partial_chunks_without_buffering(monkeypatch):
    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            yield b"<"
            pytest.fail("The deadline must be checked after reading the partial chunk")

    clock = iter((0, 1.3))
    monkeypatch.setattr(relay, "monotonic", lambda: next(clock))
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, stream=Trickle(), headers={"Content-Encoding": "Identity"},
    ))

    with pytest.raises(FetchError, match="exceeded its budget"):
        relay.read_loopback_feed(relay.DEFAULT_BASE_URL, limit=1, transport=transport)

from urllib.parse import urlsplit

import httpx
import pytest

from app.connectors.cn_sources import wechat_article_exporter as exporter


article_url = "https://mp.weixin.qq.com/s?__biz=Y3JlZA%3D&mid=123&idx=2&sn=signature&pass_ticket=omit-this"
article_html = """<!doctype html><html><body><div id="js_article">
<h1 id="activity-name">高校科创路演</h1><span id="js_name">挑战杯</span>
<div id="js_content">这里是公众号文章的实际正文以及公开活动信息。</div>
</div></body></html>""".encode()


def exporter_api(request, *, html=article_html):
    assert request.url.host == "127.0.0.1"
    assert request.url.port == 3001
    assert request.headers.get("cookie") is None
    if request.url.path == "/api/public/v1/account":
        assert request.headers["X-Auth-Key"] == "fixture-auth"
        assert request.url.params["keyword"] == "挑战杯"
        return httpx.Response(200, json={"base_resp": {"ret": 0}, "list": [
            {"fakeid": "wrong", "nickname": "挑战杯资讯"},
            {"fakeid": "right", "nickname": "挑战杯"},
        ]})
    if request.url.path == "/api/public/v1/article":
        assert request.headers["X-Auth-Key"] == "fixture-auth"
        assert request.url.params["fakeid"] == "right"
        return httpx.Response(200, json={"base_resp": {"ret": 0}, "articles": [
            {"link": article_url, "title": "列表里的标题", "create_time": 1784534400},
            {"link": article_url, "title": "重复条目", "create_time": 1784534400},
            {"link": "https://outside.net/s/sample", "title": "非微信链接"},
            {"link": "https://mp.weixin.qq.com/s/paywalled", "is_pay_subscribe": True},
        ]})
    assert request.url.path == "/api/public/v1/download"
    assert request.headers.get("X-Auth-Key") is None
    assert request.url.params["format"] == "html"
    requested = urlsplit(request.url.params["url"])
    assert requested.hostname == "mp.weixin.qq.com"
    assert requested.query == "__biz=Y3JlZA%3D&mid=123&idx=2&sn=signature"
    return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"}, content=html)


def test_private_exporter_uses_local_authenticated_lists_and_anonymous_html_download(monkeypatch):
    monkeypatch.setenv(exporter.URL_ENV, "http://localhost:3001/")
    monkeypatch.setenv(exporter.ACCOUNTS_ENV, "挑战杯,挑战杯")
    monkeypatch.setenv(exporter.AUTH_ENV, "fixture-auth")
    transport = httpx.MockTransport(exporter_api)
    assert exporter.exporter_status(transport=transport) == "ready"
    poll = exporter.poll_exporter(transport=transport)
    assert poll.status == "ready"
    assert len(poll.items) == 1
    item = poll.items[0]
    assert item.url == "https://mp.weixin.qq.com/s?__biz=Y3JlZA%3D&mid=123&idx=2"
    assert item.title == "高校科创路演"
    assert item.publisher == "挑战杯"
    assert item.published_at.startswith("2026-07-20T")
    assert item.document.body == article_html
    assert item.document.url == article_url.split("&pass_ticket=", 1)[0]


@pytest.mark.parametrize("origin", [
    "", "http://127.0.0.1.example.net:3001", "http://127.0.0.1@outside.net:3001", "http://0.0.0.0:3001",
    "http://169.254.169.254", "https://private.example.net", "http://localhost:3001/private",
    "http://localhost:3001?target=outside.net", "http://127.0.0.1:0", "http://localhost:65536",
])
def test_unconfigured_or_unsafe_origins_never_open_a_connection(origin):
    def unexpected(request):
        pytest.fail(f"unexpected request to {request.url.host}")

    transport = httpx.MockTransport(unexpected)
    assert exporter.exporter_status(base_url=origin, auth_key="fixture-auth", transport=transport) == "not_configured"
    assert exporter.poll_exporter(base_url=origin, auth_key="fixture-auth", transport=transport).items == ()


def test_configured_private_exporter_does_not_follow_redirects():
    requests = []

    def redirect(request):
        requests.append(request)
        return httpx.Response(307, headers={"location": "https://public.example.net/capture"})

    poll = exporter.poll_exporter(base_url="http://localhost:3001", keywords=("挑战杯",),
                                  auth_key="fixture-auth", transport=httpx.MockTransport(redirect))
    assert poll.status == "offline"
    assert [request.url.host for request in requests] == ["127.0.0.1"]


def test_exporter_separates_service_down_and_auth_invalid():
    def offline(request):
        raise httpx.ConnectError("connection refused", request=request)

    def invalid_auth(_request):
        return httpx.Response(200, json={"base_resp": {"ret": -1, "err_msg": "认证信息无效"}})

    for handler, expected in ((offline, "offline"), (invalid_auth, "needs_auth")):
        options = dict(base_url="http://127.0.0.1:3001", keywords=("挑战杯",),
                       transport=httpx.MockTransport(handler))
        assert exporter.exporter_status(**options) == expected
        assert exporter.poll_exporter(**options).status == expected


@pytest.mark.parametrize("body", [b'<html><body>login is required</body></html>', b'{"base_resp":{"ret":-1}}'])
def test_local_exporter_error_page_does_not_become_article_evidence(body):
    poll = exporter.poll_exporter(base_url="http://127.0.0.1:3001", keywords=("挑战杯",), auth_key="fixture-auth",
                                  transport=httpx.MockTransport(lambda request: exporter_api(request, html=body)))
    assert poll.status == "degraded"
    assert poll.items == ()

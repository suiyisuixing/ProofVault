"""Check network policy and renderer IPC using only in-process transports."""

import json
import socket
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from unittest.mock import Mock

import httpx
import pytest

from app.config import Settings
from app.connectors.cn_sources import crawl4ai_fetcher as renderer
from app.fetching import FetchError, check_proxy_dns, open_fetcher, validate_fetch_target


@pytest.mark.parametrize("host", ["intranet-git", "erp.", "docs.home.arpa", "news.123", "info。lan", "127.0.0.1"])
def test_invalid_target_rejected_before_proxy_resolution(monkeypatch, host):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("Unexpected DNS lookup"))
    with pytest.raises(FetchError):
        validate_fetch_target(f"http://{host}:8080/")
    with pytest.raises(FetchError):
        check_proxy_dns(host, 8080)


def test_public_proxy_dns_failure_still_allows_public_host_but_not_short_redirect(monkeypatch):
    looked_up, requested = [], []

    def unresolved(host, port, **_):
        looked_up.append(host)
        raise socket.gaierror

    def handle(request):
        requested.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://office/"})

    monkeypatch.setattr(socket, "getaddrinfo", unresolved)
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle)))
    with open_fetcher(Settings(outbound_proxy="http://127.0.0.1:7890")) as fetcher:
        with pytest.raises(FetchError):
            fetcher.get("https://www.python.org/")
    assert looked_up == requested == ["www.python.org"]


def test_renderer_forwards_only_network_settings_and_uses_them_in_worker(monkeypatch):
    proxy = "http://127.0.0.1:7890"
    marker = "not-for-rendering"
    settings = Settings(outbound_proxy=proxy, request_timeout_sec=3, github_token=marker,
                        deepseek_api_key=marker, google_api_key=marker, local_llm_api_key=marker)
    url = "https://www.datafountain.cn/competitions"
    calls = []
    client = httpx.Client

    def respond(request):
        calls.append(request.url.path)
        assert not request.headers.get("authorization")
        text = "User-agent: *\nAllow: /" if request.url.path == "/robots.txt" else '<script src="app.js"></script>'
        return httpx.Response(200, headers={"content-type": "text/html"}, text=text)

    def mock_client(**kwargs):
        assert kwargs["proxy"] == proxy and kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(respond))

    async def render(target, initial, network, timeout):
        assert target == url and timeout == 3
        assert network.outbound_proxy == proxy and network.check_proxy_targets
        assert network.timeout == 3
        network.get("https://www.datafountain.cn/app.js")
        return renderer.RenderedDocument(initial, "rendered", 1)

    def communicate(payload, timeout):
        assert timeout == 3
        assert marker.encode() not in payload
        assert json.loads(payload) == {"timeout": 3, "url": url, "outbound_proxy": proxy, "initial": None}
        monkeypatch.setattr(renderer.sys, "stdin", StringIO(payload.decode()))
        with redirect_stdout(StringIO()) as stdout:
            renderer.run_worker()
        return stdout.getvalue().encode(), None

    popen = Mock(return_value=nullcontext(Mock(communicate=communicate)))
    monkeypatch.setenv("GITHUB_TOKEN", marker)
    monkeypatch.setattr(httpx, "Client", mock_client)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("198.18.0.7", 443))])
    monkeypatch.setattr(renderer.subprocess, "Popen", popen)
    monkeypatch.setattr(renderer, "crawl_with_intercept", render)
    with open_fetcher(settings) as network:
        result = renderer.render_public_page(url, fetcher=network.limited(10).fast_requests(connect=2, read=4))
    assert result.markdown == "rendered"
    assert calls == ["/competitions", "/robots.txt", "/app.js"]
    assert marker not in str(popen.call_args) and proxy not in str(popen.call_args)


def test_invalid_worker_proxy_does_not_fall_back_to_direct(monkeypatch, capsys):
    payload = {"url": "https://www.datafountain.cn/", "timeout": 8, "initial": None,
               "outbound_proxy": "http://user:private-value@localhost:7890"}
    monkeypatch.setattr(renderer.sys, "stdin", StringIO(json.dumps(payload)))
    monkeypatch.setattr(renderer, "open_fetcher", lambda *a: pytest.fail("Invalid proxy reached a network client"))
    renderer.run_worker()
    output = capsys.readouterr()
    assert "error" in json.loads(output.out)
    assert "private-value" not in output.out + output.err


def test_injected_transport_keeps_proxy_for_independent_renderer(monkeypatch):
    settings = Settings(outbound_proxy="http://127.0.0.1:7890")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("Mock used external DNS"))
    with open_fetcher(settings, httpx.MockTransport(lambda req: httpx.Response(200))) as network:
        assert network.get("https://www.datafountain.cn/").http_code == 200
        assert network.outbound_proxy == settings.outbound_proxy

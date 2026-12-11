import json
import socket
import os
import stat

import httpx
import pytest

from app.config import Settings
from app.fetching import FetchError, open_fetcher, validate_fetch_target

PATH = "/api/v1/settings"
HEALTH = "/api/v1/health"


def test_dual_ai_slots_mask_and_mirror_legacy(client):
    secrets = {
        "githubToken": "github_pat_offline-fixture_abcd",
        "deepseekApiKey": "sk-offline-test-value-81c0",
        "googleApiKey": "AIzaoffline-test-value-7x9Q",
    }
    initial = client.get(PATH).json()
    assert initial["aiProviderMode"] == "deepseek_primary"
    assert initial["googleModel"] == "gemini-2.5-flash"
    assert initial["googleBaseUrl"] == "https://generativelanguage.googleapis.com"
    assert initial["outboundProxy"] == ""
    assert client.get(HEALTH).json()["llmConfigured"] is False
    response = client.put(PATH, json={
        **secrets, "aiProviderMode": "google_primary", "outboundProxy": "http://127.0.0.1:7890",
        "llmModel": "legacy", "deepseekModel": "updated",
    })
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["deepseekModel"] == view["llmModel"] == "updated"
    assert view["hasGoogleApiKey"] and view["hasDeepseekApiKey"] and view["hasLlmApiKey"]
    assert view["googleApiKeyMasked"] == "AIza****7x9Q"
    assert view["deepseekApiKeyMasked"] == view["llmApiKeyMasked"] == "sk-****81c0"
    assert view["githubTokenMasked"] == "github_pat_****abcd"
    for name, value in secrets.items():
        assert name not in view and value not in response.text
    assert client.get(HEALTH).json()["llmConfigured"] is True
    assert client.put(PATH, json={"deepseekApiKey": "", "googleApiKey": "  "}).json() == view
    client.put(PATH, json={"aiProviderMode": "rules_only"})
    assert client.get(HEALTH).json()["llmConfigured"] is False


def test_google_only_configured_and_invalid_mode_validation(client):
    response = client.put(PATH, json={"aiProviderMode": "google_only", "googleApiKey": "AIzaoffline-fixture-1234"})
    assert response.status_code == 200 and not response.json()["hasLlmApiKey"]
    assert client.get(HEALTH).json()["llmConfigured"] is True
    assert client.put(PATH, json={"aiProviderMode": "other"}).status_code == 422


def test_phase_one_settings_file_upgrades_on_read_and_write(client, data_dir):
    path = data_dir / "settings.json"
    old_secret = "sk-offline-old-fixture-1234"
    path.write_text(json.dumps({
        "llmBaseUrl": "https://llm.python.org/v1", "llmModel": "old-model", "llmApiKey": old_secret,
    }))
    view = client.get(PATH).json()
    assert view["deepseekBaseUrl"] == view["llmBaseUrl"] == "https://llm.python.org/v1"
    assert view["deepseekModel"] == "old-model" and view["deepseekApiKeyMasked"] == "sk-****1234"
    assert client.put(PATH, json={"googleModel": "other-model"}).status_code == 200
    saved = json.loads(path.read_text())
    assert saved["deepseekApiKey"] == saved["llmApiKey"] == old_secret
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("proxy", [
    "socks5://127.0.0.1:7890", "http://user:password@localhost:7890",
    "http://127.0.0.1:7890/path", "http://127.0.0.1:99999",
    " http://127.0.0.1:7890", "https://host.invalid:7890?token=value",
])
def test_invalid_proxy_configuration_returns_422_without_creds(client, proxy):
    response = client.put(PATH, json={"outboundProxy": proxy})
    assert response.status_code == 422
    assert proxy not in response.text
    assert client.get(PATH).json()["outboundProxy"] == ""


@pytest.mark.parametrize("url", [
    "http://localhost:18765/health", "http://127.0.0.1/", "http://[::1]/",
    "http://10.1.0.8/", "http://host.internal/", "http://www.example.org/",
    "http://198.18.0.10/", "http://169.254.169.254/",
])
def test_nonpublic_targets_rejected_also_when_proxy_is_configured(url):
    with pytest.raises(ValueError):
        validate_fetch_target(url)


def test_proxy_route_respects_fake_ip_gzip_headers_and_redirect_validation(monkeypatch):
    recorded = []
    client = httpx.Client

    def handler(request):
        recorded.append(request)
        assert request.headers["accept-encoding"] == "gzip, identity"
        assert request.headers["user-agent"].startswith("ProofVault/")
        if request.url.path == "/redirect-test":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/internal"})
        return httpx.Response(200, text="Verified public content.")

    def mocked_client(**kwargs):
        assert kwargs["proxy"] == "http://127.0.0.1:7890"
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(handler))

    def fake_dns(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("198.18.0.42", port))]

    monkeypatch.setattr("app.fetching.httpx.Client", mocked_client)
    monkeypatch.setattr("app.fetching.socket.getaddrinfo", fake_dns)
    with open_fetcher(Settings(outboundProxy="http://127.0.0.1:7890")) as fetcher:
        assert fetcher.get("https://www.python.org/about/").http_code == 200
        with pytest.raises(FetchError, match="公网"):
            fetcher.get("https://www.python.org/redirect-test")
    assert len(recorded) == 2


def test_proxy_rejects_dns_answer_for_private_target(monkeypatch):
    def private_dns(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.3.0.2", port))]

    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected dispatch"))) as client:
        from app.fetching import PublicFetcher
        monkeypatch.setattr("app.fetching.socket.getaddrinfo", private_dns)
        with pytest.raises(FetchError, match="解析到内网"):
            PublicFetcher(client, 2, check_proxy_targets=True).get("https://www.python.org/")


def test_real_loopback_http_forward_proxy_receives_public_absolute_uri(monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.path)
            content = b"A simulated public page returned by the explicit test proxy."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        original_getaddrinfo = socket.getaddrinfo

        def test_dns(host, port, *args, **kwargs):
            if host == "www.python.org":
                return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("198.18.0.9", port))]
            return original_getaddrinfo(host, port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", test_dns)
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        try:
            proxy = f"http://127.0.0.1:{server.server_port}"
            with open_fetcher(Settings(outboundProxy=proxy, requestTimeoutSec=3)) as fetcher:
                document = fetcher.get("http://www.python.org/verified-proxy-test")
            assert document.http_code == 200 and b"explicit test proxy" in document.body
        finally:
            worker.join(timeout=3)
    assert received == ["http://www.python.org/verified-proxy-test"]

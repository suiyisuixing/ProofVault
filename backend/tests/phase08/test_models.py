import json
import os
import stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.config import Settings
from app.extractor.providers import LocalOpenAiProvider, request_refinement
from app.main import create_app

API = "/api/v1"
SOURCE = "This verified report documents an accuracy of 94.2% on the published evaluation corpus."


def model_json(value):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(value)}]}}]})


def source(_):
    return httpx.Response(200, html=f"<html><head><title>Evidence study</title></head><main>{SOURCE}</main></html>")


@pytest.mark.parametrize("failure", [401, 403, 404, 429, 503, "timeout"])
def test_gemini_rotates_versions_and_keeps_continuous_evidence(failure):
    models = []

    def google(request):
        name = request.url.path.rsplit("/", 1)[-1].split(":")[0]
        models.append(name)
        if name == "gemini-4-carbon":
            if failure == "timeout":
                raise httpx.ReadTimeout("fixture", request=request)
            return httpx.Response(failure)
        assert name == "gemini-3.5-flash-lite"
        assert request.headers["x-goog-api-key"] == "nonbillable-fixture-key"
        assert "authorization" not in request.headers
        value = json.loads(request.content)
        assert value["generationConfig"]["responseJsonSchema"]["properties"]["editorialEvidence"]
        return model_json({
            "editorialTitle": "公开的评测结果",
            "editorialBody": "这份报告披露了公开语料库上的评测结果，核验准确率为 94.2%。",
            "editorialEvidence": [{"refIdx": 0, "quote": SOURCE}],
            "metrics": [{"label": "准确率", "value": "94.2%", "refIdx": 0, "quote": SOURCE},
                        {"label": "不实数值", "value": "99.9%", "refIdx": 0, "quote": SOURCE}],
        })

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(source),
                     model_transport=httpx.MockTransport(google))
    with TestClient(app) as client:
        settings = client.put(f"{API}/settings", json={
            "aiProviderMode": "google_only", "googleApiKey": "nonbillable-fixture-key", "googleModel": "gemini-4-carbon",
            "googleCandidateModels": ["gemini-4-carbon", "gemini-3.5-flash-lite", "gemini-4-neon"],
        })
        assert settings.status_code == 200 and settings.json()["autoTryModelVersions"]
        result = client.post(f"{API}/projects/manual", json={"url": "https://www.python.org/phase08/evidence"})
        assert result.status_code == 200, result.text
        record = result.json()
        assert record["editorialTitle"] == "公开的评测结果"
        assert "94.2%" in record["editorialBody"] and "99.9%" not in json.dumps(record)
        audit, = client.get(f"{API}/projects/{record['id']}/audit").json()["aiAudits"]
        assert audit["attemptedProviders"] == ["google:gemini-4-carbon", "google:gemini-3.5-flash-lite"]
        assert audit["status"] == "refined" and audit["activeProvider"] == "google"
    assert models == ["gemini-4-carbon", "gemini-3.5-flash-lite"]


def test_deepseek_candidates_exhaust_before_google_or_local():
    seen = []

    def request_handler(request):
        body = json.loads(request.content)
        model = body.get("model") or request.url.path.rsplit("/", 1)[-1].split(":")[0]
        seen.append(model)
        if request.url.host != "127.0.0.1":
            return httpx.Response(503)
        assert not request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"quotes":[]}'}}]})

    settings = Settings(
        deepseekApiKey="cloud-fixture", googleApiKey="other-fixture", deepseekModel="deepseek-v4-pro",
        deepseekCandidateModels=["deepseek-flash"], googleModel="gemini-4-neon", googleCandidateModels=[],
        localLlmBaseUrl="http://127.0.0.1:12600/v1", localLlmModel="fixture-local",
    )
    attempts = []
    transport = httpx.MockTransport(request_handler)
    assert request_refinement(settings, "{}", transport, on_attempt=attempts.append) == {"quotes": []}
    assert attempts == ["deepseek:deepseek-v4-pro", "deepseek:deepseek-flash", "google:gemini-4-neon", "local:fixture-local"]
    assert seen == ["deepseek-v4-pro", "deepseek-flash", "gemini-4-neon", "fixture-local"]
    seen.clear()
    assert request_refinement(settings.model_copy(update={"auto_try_model_versions": False}), "{}", transport) is not None
    assert seen == ["deepseek-v4-pro", "gemini-4-neon", "fixture-local"]


def test_local_settings_are_masked_and_preserved(data_dir):
    secret = "local-model-test-value"
    with TestClient(create_app(enable_scheduler=False)) as client:
        settings = client.put(f"{API}/settings", json={
            "localLlmBaseUrl": "http://192.168.0.31:1234/v1/", "localLlmModel": "qwen-test",
            "localLlmApiKey": secret, "aiProviderMode": "local_only",
        })
        assert settings.status_code == 200
        view = settings.json()
        assert view["hasLocalLlmApiKey"] and view["localLlmBaseUrl"] == "http://192.168.0.31:1234/v1"
        assert secret not in settings.text and "localLlmApiKey" not in view
        if os.name != "nt":
            assert stat.S_IMODE((data_dir / "settings.json").stat().st_mode) == 0o600
        assert client.put(f"{API}/settings", json={"localLlmApiKey": ""}).json()["hasLocalLlmApiKey"]
        assert client.get(f"{API}/health").json()["llmConfigured"]
        assert client.put(f"{API}/settings", json={"enabledSections": []}).status_code == 422
        assert client.put(f"{API}/settings", json={"localLlmBaseUrl": "https://www.python.org/v1"}).status_code == 422


def test_real_local_completions_and_tags_ignore_configured_and_environment_proxies(monkeypatch):
    seen = []

    class ModelServer(BaseHTTPRequestHandler):
        def reply(self, status, content):
            body = json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            if self.path == "/v1/models":
                self.reply(404, {})
            else:
                self.reply(200, {"models": [{"name": "qwen3:8b"}, {"name": "qwen3:8b"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization")))
            assert body["model"] == "qwen3:8b" and body["response_format"] == {"type": "json_object"}
            self.reply(200, {"choices": [{"message": {"content": '{"metrics":[]}'}}]})

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    with ThreadingHTTPServer(("127.0.0.1", 0), ModelServer) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://localhost:{server.server_port}/v1"
            config = Settings(aiProviderMode="local_only", localLlmBaseUrl=base, outboundProxy="http://127.0.0.1:1")
            assert LocalOpenAiProvider(config).complete("{}", "JSON please") == '{"metrics":[]}'
            with TestClient(create_app(enable_scheduler=False)) as client:
                result = client.get(f"{API}/llm/local-models", params={"baseUrl": base})
                assert result.json() == {"online": True, "baseUrl": base, "models": ["qwen3:8b"], "detail": ""}
        finally:
            server.shutdown()
            thread.join()
    assert seen == [("/v1/chat/completions", None), ("/v1/models", None), ("/api/tags", None)]


@pytest.mark.parametrize("url", [
    "https://www.python.org", "http://192.168.0.1/v1", "http://169.254.169.254/v1", "http://127.0.0.2",
    "http://2130706433:11534", "http://localhost.example.org", "http://name@localhost", "http://localhost/%2e%2e",
])
def test_local_probe_rejects_non_loopback_url_without_requests(url):
    def forbidden(_):
        pytest.fail("A rejected URL must not produce a network request")

    with TestClient(create_app(enable_scheduler=False, model_transport=httpx.MockTransport(forbidden))) as client:
        assert client.get(f"{API}/llm/local-models", params={"baseUrl": url}).status_code == 422


def test_probe_does_not_follow_redirect_and_catalog_uses_official_tiers():
    calls = []

    def redirect(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://www.python.org"})

    with TestClient(create_app(enable_scheduler=False, model_transport=httpx.MockTransport(redirect))) as client:
        response = client.get(f"{API}/llm/local-models", params={"baseUrl": "http://[::1]:1234"})
        assert not response.json()["online"] and calls == ["::1"]
        assert client.get(f"{API}/llm/local-models", headers={"Origin": "https://www.python.org"}).status_code == 403
        catalog = client.get(f"{API}/llm/catalog").json()
        assert {item["id"] for item in catalog["local"]} == {"ollama", "lmstudio", "vllm"}
        assert all(item["priceSummary"].startswith("¥0") for item in catalog["local"])
        assert all(item["sourceUrl"].startswith("https://") for item in catalog["deepseek"] + catalog["google"])
        flash, _, former = catalog["deepseek"]
        assert [tier["inputUsdPerMillion"] for tier in flash["prices"]] == [.15, .30]
        assert former["prices"] == [] and former["note"]
        carbon = next(item for item in catalog["google"] if item["id"] == "gemini-4-carbon")
        assert carbon["prices"][0]["outputUsdPerMillion"] == 20.0

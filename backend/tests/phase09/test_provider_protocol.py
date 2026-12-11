import gzip
import json

import httpx
import pytest

from app.config import Settings
from app.extractor import providers


def completion(text='{"metrics": []}', **fields):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], **fields}


def cloud(**overrides):
    return Settings(**({"deepseekApiKey": "nonbillable-deepseek-fixture", "aiProviderMode": "deepseek_only",
                        "autoTryModelVersions": False} | overrides))


@pytest.mark.parametrize("framing", ["gzip", "gzip-concatenated", "gzip-predecoded", "identity"])
def test_streamed_gzip_and_identity_responses_are_read(framing):
    raw = json.dumps(completion()).encode()
    encoding = "identity" if framing == "identity" else "gzip"
    if framing == "gzip-concatenated":
        raw = gzip.compress(raw[:10]) + gzip.compress(raw[10:])
    elif encoding == "gzip":
        raw = gzip.compress(raw)

    def receive(_request):
        headers = {"Content-Encoding": encoding}
        if framing == "gzip-predecoded":
            return httpx.Response(200, headers=headers, content=raw)
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(raw))

    seen = []
    result = providers.request_refinement(cloud(), "{}", httpx.MockTransport(receive), on_response=seen.append)
    assert result == {"metrics": []}
    assert seen[0].status_code == 200 and seen[0].json_valid


@pytest.mark.parametrize(("data", "encoding", "message"), [
    (gzip.compress(b"x" * 4096), "gzip", "模型响应超过字节上限"),
    (b"x" * 4096, "identity", "模型响应超过字节上限"),
    (gzip.compress(b"{}")[:-4], "gzip", "gzip 模型响应不完整"),
    (b"{}", "unsupported", "模型响应使用了不支持的压缩格式"),
])
def test_invalid_or_oversized_bodies_are_rejected(monkeypatch, data, encoding, message):
    monkeypatch.setattr(providers, "MAX_RESPONSE_BYTES", 256)
    seen = []
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"Content-Encoding": encoding}, stream=httpx.ByteStream(data),
    ))
    assert providers.request_refinement(cloud(), "{}", transport, on_response=seen.append) is None
    assert seen[0].status_code == 200 and seen[0].error == message


@pytest.mark.parametrize(("provider", "model"), [("deepseek", "deepseek-reasoner"), ("local", "qwen3:8b")])
def test_reasoner_retries_once_without_response_format_and_strips_wrappers(provider, model):
    key = "nonbillable-fixture-private-key"
    if provider == "local":
        config = Settings(aiProviderMode="local_only", localLlmModel=model, localLlmApiKey=key)
    else:
        config = cloud(deepseekModel=model, deepseekApiKey=key)
    bodies = []

    def handle(request):
        payload = json.loads(request.content)
        bodies.append(payload)
        assert payload["model"] == ("deepseek-flash" if provider == "deepseek" else model)
        assert payload.get("thinking") == ({"type": "enabled"} if provider == "deepseek" else None)
        assert payload["max_tokens"] == 8192
        assert request.extensions["timeout"]["read"] == 90
        assert request.headers["authorization"] == f"Bearer {key}"
        if "response_format" in payload:
            return httpx.Response(400, json={"error": {
                "message": f"JSON mode unsupported for API key {key}", "code": "unsupported_response_format",
            }})
        return httpx.Response(200, json=completion(
            '<think>{made-up exploratory text}</think>\n```json\n{"quotes":[]}\n```',
            model="reported-reasoner", usage={
                "prompt_tokens": 400, "completion_tokens": 110, "prompt_cache_hit_tokens": 50,
                "completion_tokens_details": {"reasoning_tokens": 100},
            },
        ))

    seen = []
    output = providers.request_refinement(config, "{}", httpx.MockTransport(handle), on_response=seen.append)
    assert output == {"quotes": []}
    assert len(bodies) == 2 and bodies[0].pop("response_format") == {"type": "json_object"}
    assert bodies[0] == bodies[1]
    assert [item.status_code for item in seen] == [400, 200]
    assert [item.compatibility_retry for item in seen] == [False, True]
    assert seen[0].provider == provider and key not in seen[0].error
    assert "unsupported_response_format" in seen[0].error
    assert seen[1].usage == providers.ModelUsage(400, 110, 100, 50)
    assert seen[1].reported_model == "reported-reasoner" and seen[1].json_valid


@pytest.mark.parametrize(("base", "expected", "mode"), [
    ("https://api.deepseek.com/v1", "deepseek-flash", "disabled"),
    ("https://api.deepseek.com:443", "deepseek-flash", "disabled"),
    ("https://compatible.test/v1", "deepseek-chat", None),
    ("https://api.deepseek.com/custom", "deepseek-chat", None),
    ("http://api.deepseek.com/v1", "deepseek-chat", None),
])
def test_deepseek_legacy_ids_keep_the_saved_choice_and_log_the_actual_request(base, expected, mode):
    config = cloud(deepseekBaseUrl=base, deepseekModel="deepseek-chat")
    attempts, responses = [], []

    def receive(request):
        body = json.loads(request.content)
        assert body["model"] == expected
        assert body.get("thinking") == ({"type": mode} if mode else None)
        return httpx.Response(200, json=completion(model=expected))

    assert providers.request_refinement(config, "{}", httpx.MockTransport(receive),
                                        on_attempt=attempts.append, on_response=responses.append) == {"metrics": []}
    assert config.deepseek_model == "deepseek-chat" and not config.auto_try_model_versions
    assert attempts == ["deepseek:deepseek-flash（非思考）" if mode else "deepseek:deepseek-chat"]
    assert responses[0].model == responses[0].reported_model == expected


@pytest.mark.parametrize("retry_versions", [False, True])
def test_gemini_new_project_404_respects_candidate_preference(retry_versions):
    config = Settings(aiProviderMode="google_only", googleApiKey="fixture", googleModel="gemini-2.5-flash",
                      googleCandidateModels=["gemini-3.5-flash-lite"], autoTryModelVersions=retry_versions)
    requests, attempts, responses = [], [], []

    def receive(request):
        model = request.url.path.split("/models/")[1].removesuffix(":generateContent")
        requests.append(model)
        if model == "gemini-2.5-flash":
            return httpx.Response(404, json={"error": {"status": "NOT_FOUND", "code": 404,
                "message": "This model models/gemini-2.5-flash is no longer available to new users."}})
        return httpx.Response(200, json={
            "modelVersion": model, "candidates": [{"content": {"parts": [{"text": '{"summary":"Paris"}'}]}}]
        })

    answer = providers.request_refinement(config, "{}", httpx.MockTransport(receive),
                                          on_response=responses.append, on_attempt=attempts.append)
    expected = ["gemini-2.5-flash"] + (["gemini-3.5-flash-lite"] if retry_versions else [])
    assert requests == expected and attempts == ["google:" + model for model in expected]
    assert responses[0].status_code == 404 and not responses[0].json_valid
    assert "no longer available to new users" in responses[0].error
    assert answer == ({"summary": "Paris"} if retry_versions else None)
    assert config.google_model == "gemini-2.5-flash"


def test_gemini_schema_retry_keeps_json_mode_and_accounts_for_thought_tokens():
    config = Settings(aiProviderMode="google_only", googleModel="gemini-3.1-pro",
                      googleApiKey="nonbillable-google-fixture", autoTryModelVersions=False)
    configurations = []

    def handle(request):
        assert request.url.path.endswith("/gemini-3.1-pro-preview:generateContent")
        assert request.extensions["timeout"]["read"] == 90
        payload = json.loads(request.content)
        current = payload["generationConfig"]
        configurations.append(current)
        if "responseJsonSchema" in current:
            return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT", "message": "schema not supported"}})
        return httpx.Response(200, json={
            "modelVersion": "gemini-3.1-pro-preview",
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"thought": True, "text": "do not include in response"},
                {"text": '{"metrics":[]}'},
            ]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 30, "thoughtsTokenCount": 50,
                              "cachedContentTokenCount": 20},
        })

    attempts, seen = [], []
    actual = providers.request_refinement(config, "{}", httpx.MockTransport(handle),
                                          on_attempt=attempts.append, on_response=seen.append)
    assert actual == {"metrics": []}
    assert attempts == ["google:gemini-3.1-pro"]
    assert len(configurations) == 2 and configurations[0].pop("responseJsonSchema")
    assert configurations[0] == configurations[1] == {
        "responseMimeType": "application/json", "temperature": 0.1, "maxOutputTokens": 8192,
    }
    assert [item.status_code for item in seen] == [400, 200]
    assert seen[0].model == "gemini-3.1-pro-preview" and "INVALID_ARGUMENT" in seen[0].error
    assert seen[1].usage == providers.ModelUsage(100, 80, 50, 20)
    assert seen[1].finish_reason == "STOP" and seen[1].json_valid


@pytest.mark.parametrize(("name", "configured_timeout", "expected"), [
    ("deepseek-flash", 20, 60), ("deepseek-v4-pro", 20, 150), ("deepseek-reasoner", 110, 110),
])
def test_model_deadlines_respect_provider_floor_and_higher_saved_timeout(name, configured_timeout, expected):
    def handle(request):
        assert request.extensions["timeout"]["read"] == expected
        payload = json.loads(request.content)
        if name == "deepseek-v4-pro":
            assert payload["max_tokens"] == 12288 and payload["reasoning_effort"] == "low"
        else:
            assert "reasoning_effort" not in payload
        return httpx.Response(200, json=completion())

    assert providers.request_refinement(
        cloud(deepseekModel=name, requestTimeoutSec=configured_timeout), "{}", httpx.MockTransport(handle),
    ) == {"metrics": []}


@pytest.mark.parametrize(("language", "instruction"), [("zh", "中文"), ("en", "English"), ("original", "原始快照的实际语种")])
def test_all_narrative_fields_use_the_same_language(language, instruction):
    prompt = providers.instructions(language)
    assert f"用 {instruction} 写 summary、subtitle、editorialTitle 与 editorialBody" in prompt
    assert "引文始终保留原始语种" in prompt
    assert "用简洁中文撰写" not in prompt

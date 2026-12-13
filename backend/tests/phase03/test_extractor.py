import json
from pathlib import Path

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.config import Settings
from app.extractor.providers import request_refinement
from app.extractor.refinement import refine_record
from app.main import create_app
from app.provenance_gate import SnapshotStore, validate_record
from app.schemas import AwardInfo, CurationInfo, GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence

DEEP = "sk-fixture-nonbillable-deep"
GOOGLE = "AIza-fixture-nonbillable-google"
DS_HOST = "api.deepseek.com"
GO_HOST = "generativelanguage.googleapis.com"
PROJECT = "https://www.python.org/phase03-evidence"
REPO = "https://github.com/encode/fixture-evidence"
FACTS = "2025年挑战杯授予证据引擎全国一等奖，独立评测准确率为 94.2%，同时测得 F1 为 89.1%。"
ORIGINAL_QUOTE = "公开项目将原文与指标的来源索引关联，支持保存完整评测说明。"
SECONDARY = "参考仓库 README 记录了独立基线的吞吐量为 120，不是本项目的速度。"
ALIAS_KEY = "model is not told about locally saved curation"


def responses(request: httpx.Request, data: dict) -> httpx.Response:
    content = json.dumps(data, ensure_ascii=False)
    if request.url.host == GO_HOST:
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": content}]}}]})
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def credentials(mode="deepseek_primary", **kwargs):
    # These tests isolate cross-provider selection from the Phase 08 per-model retry chain.
    return Settings(deepseekApiKey=DEEP, googleApiKey=GOOGLE, aiProviderMode=mode,
                    **({"autoTryModelVersions": False} | kwargs))


def assert_protocol(request):
    payload = json.loads(request.content)
    assert request.method == "POST" and "key=" not in str(request.url)
    assert request.headers["accept-encoding"] == "identity"
    if request.url.host == DS_HOST:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {DEEP}"
        assert "x-goog-api-key" not in request.headers
        assert payload["model"] == "deepseek-flash" and payload["thinking"] == {"type": "disabled"}
        assert payload["response_format"] == {"type": "json_object"} and payload["temperature"] == 0.1
        return json.loads(payload["messages"][-1]["content"])
    assert request.url.path == "/v1beta/models/gemini-2.5-flash:generateContent"
    assert request.headers["x-goog-api-key"] == GOOGLE
    assert "authorization" not in request.headers
    config = payload["generationConfig"]
    assert config["responseMimeType"] == "application/json" and config["temperature"] == 0.1
    assert config["responseJsonSchema"]["properties"]["metrics"]["type"] == "array"
    return json.loads(payload["contents"][0]["parts"][0]["text"])


@pytest.mark.parametrize("first", [429, 503, "timeout", "connect", "invalid-json", "invalid-object", "illegal-constant", "empty", "redirect"])
def test_deepseek_failure_tries_gemini_with_native_protocol(first):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        assert assert_protocol(request) == {"sources": []}
        if request.url.host == GO_HOST:
            return responses(request, {"summary": "返回备用协议数据"})
        if first == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if first == "connect":
            raise httpx.ConnectError("synthetic connect failure", request=request)
        if first == "invalid-object":
            return httpx.Response(200, json={"choices": [{"message": {"content": "[]"}}]})
        if first == "illegal-constant":
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"metrics": NaN}'}}]})
        if first == "empty":
            return httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})
        if first == "invalid-json":
            return httpx.Response(200, json={"choices": [{"message": {"content": "{"}}]})
        if first == "redirect":
            return httpx.Response(307, headers={"Location": "https://www.python.org/redirect-target"})
        return httpx.Response(first, text="synthetic provider failure")

    assert request_refinement(credentials(), '{"sources":[]}', httpx.MockTransport(handler)) == {
        "summary": "返回备用协议数据",
    }
    assert seen == [DS_HOST, GO_HOST]


@pytest.mark.parametrize("failure", [429, "wrong-envelope", "invalid-json"])
def test_google_primary_falls_back_to_deepseek(failure):
    seen = []

    def handler(request):
        seen.append(request.url.host)
        assert_protocol(request)
        if request.url.host == DS_HOST:
            return responses(request, {"subtitle": "主备切换成功"})
        if failure == "wrong-envelope":
            return httpx.Response(200, json={"candidates": [False]})
        if failure == "invalid-json":
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{{"}]}}]})
        return httpx.Response(failure)

    assert request_refinement(credentials("google_primary"), '{"sources":[]}', httpx.MockTransport(handler)) == {
        "subtitle": "主备切换成功",
    }
    assert seen == [GO_HOST, DS_HOST]


@pytest.mark.parametrize(("mode", "expected"), [
    ("deepseek_only", [DS_HOST]), ("google_only", [GO_HOST]), ("rules_only", []),
    ("deepseek_primary", [DS_HOST, GO_HOST]), ("google_primary", [GO_HOST, DS_HOST]),
])
def test_provider_plan_does_not_call_unselected_models(mode, expected):
    seen = []

    def fail(request):
        seen.append(request.url.host)
        return httpx.Response(503)

    assert request_refinement(credentials(mode), '{"sources":[]}', httpx.MockTransport(fail)) is None
    assert seen == expected


def test_missing_primary_key_uses_the_configured_backup():
    def handler(request):
        assert request.url.host == GO_HOST
        return responses(request, {"quotes": []})

    assert request_refinement(
        Settings(googleApiKey=GOOGLE), '{"sources":[]}', httpx.MockTransport(handler),
    ) == {"quotes": []}


@pytest.mark.parametrize(("url", "expects_proxy"), [
    ("http://localhost:11434/v1", False),
    ("http://127.0.0.1:11434/v1", False),
    ("http://[::1]:11434/v1", False),
    ("https://api.deepseek.com/v1", True),
])
def test_dedicated_model_client_proxy_routing_and_no_environment(monkeypatch, url, expects_proxy):
    original = httpx.Client
    calls = []

    def handler(request):
        calls.append(request.url)
        assert request.headers["authorization"] == f"Bearer {DEEP}"
        return httpx.Response(302, headers={"location": "https://www.python.org/redirect-target"})

    def spy(**params):
        assert params["proxy"] == ("http://127.0.0.1:7890" if expects_proxy else None)
        assert params["follow_redirects"] is False and params["trust_env"] is False
        assert params["timeout"] == 60
        return original(transport=httpx.MockTransport(handler), follow_redirects=False)

    monkeypatch.setattr("app.extractor.providers.httpx.Client", spy)
    settings = Settings(deepseekApiKey=DEEP, deepseekBaseUrl=url, outboundProxy="http://127.0.0.1:7890",
                        aiProviderMode="deepseek_only", autoTryModelVersions=False)
    assert request_refinement(settings, '{"sources":[]}') is None
    assert len(calls) == 1 and calls[0].path.endswith("/chat/completions")


@pytest.fixture
def evidence_package(data_dir: Path):
    first = SourceEvidence(
        title="项目证据", domain="www.python.org", url=PROJECT, http_code=200,
        fetched_at="2026-12-09T08:00:00Z", status="200 OK · 本地快照已存", quote=ORIGINAL_QUOTE,
        snapshot_path=SnapshotStore.path_for(PROJECT),
    )
    second = first.model_copy(update={
        "title": "仓库", "domain": "github.com", "url": REPO, "quote": SECONDARY,
        "snapshot_path": SnapshotStore.path_for(REPO),
    })
    record = IntelligenceRecord(
        id="grounded-fixture", region="global", topic="原文核验", name="证据引擎", summary=ORIGINAL_QUOTE,
        github=GithubTelemetry(url=REPO, repo="encode/fixture-evidence", last_commit_iso="2026-03-01T12:00:00Z"),
        curation=CurationInfo(notes=ALIAS_KEY), sources=[first, second],
        metrics=[MetricItem(label="F1", value="89.1%", refIdx=0)],
    )
    return record, {PROJECT: ORIGINAL_QUOTE + "\n" + FACTS, REPO: SECONDARY}, SnapshotStore(data_dir)


def test_grounding_removes_invented_metrics_bad_refs_and_misquoted_values(evidence_package):
    record, captures, snapshots = evidence_package

    def handler(request):
        body = assert_protocol(request)
        assert set(body) == {"sources"} and [row["refIdx"] for row in body["sources"]] == [0, 1]
        assert ALIAS_KEY not in request.content.decode() and PROJECT not in request.content.decode()
        return responses(request, {
            "metrics": [
                {"label": "准确率", "value": "94.2%", "refIdx": 0, "quote": FACTS},
                {"label": "夸大", "value": "99.9%", "refIdx": 0},
                {"label": "跨引用", "value": "120", "refIdx": 0},
                {"label": "虚构原句", "value": "94.2%", "refIdx": 0, "quote": "本项目经过伪造的评测获得了 94.2%。"},
                {"label": "越界", "value": "94.2%", "refIdx": 9},
                {"label": "负索引", "value": "120", "refIdx": -1},
                {"label": "布尔下标", "value": "120", "refIdx": True},
                {"label": "同源假单位", "value": "94.2 ms", "refIdx": 0},
            ],
            "quotes": [{"refIdx": 1, "quote": "不存在于真实源码的完全虚构引文。"}],
            "award": {"tier": "全国一等奖", "event": "挑战杯", "year": "2025", "track": "假赛道",
                      "refIdx": 0, "quote": FACTS},
            "summary": "证据引擎在独立评测中的准确率为 94.2%。",
            "summaryEvidence": {"refIdx": 0, "quote": FACTS},
            "subtitle": "未经验证的准确率 99.9%",
            "subtitleEvidence": {"refIdx": 0, "quote": FACTS},
            "github": {"url": "https://www.python.org/fabrication"},
        })

    refined = refine_record(record, captures, credentials(), snapshots, httpx.MockTransport(handler))
    assert [(item.label, item.value) for item in refined.metrics] == [("F1", "89.1%"), ("准确率", "94.2%")]
    assert refined.sources[0].quote == FACTS and refined.sources[1].quote == SECONDARY
    assert refined.award == AwardInfo(event="挑战杯", tier="全国一等奖", year="2025")
    assert refined.github.url == REPO and refined.github.post_award_active is False
    assert refined.summary == "证据引擎在独立评测中的准确率为 94.2%。" and refined.subtitle == ""
    validate_record(refined, snapshots, captures)
    assert record.sources[0].quote == ORIGINAL_QUOTE and len(record.metrics) == 1


def test_quote_must_still_cover_existing_metrics_and_awards_require_evidence(evidence_package):
    record, captures, snapshots = evidence_package
    isolated = "另一次公开评估显示准确率为 94.2%，其结果已在工程附录中公开。"
    captures[PROJECT] += " " + isolated
    result = {
        "metrics": [{"label": "准确率", "value": "94.2%", "refIdx": 0, "quote": isolated}],
        "quotes": [{"refIdx": 0, "quote": "这段虚构的数据未由项目公示说明。"}],
        "award": {"tier": "全国特等奖", "event": "不存在的竞赛", "year": "2099"},
    }
    transport = httpx.MockTransport(lambda req: responses(req, result))
    refined = refine_record(record, captures, credentials(), snapshots, transport)
    assert refined.award == AwardInfo(tier="全国一等奖")
    assert len(refined.metrics) == 2 and refined.sources[0].quote == ORIGINAL_QUOTE
    validate_record(refined, snapshots, captures)


@pytest.mark.parametrize(("mode", "provider_calls"), [
    ("deepseek_primary", [DS_HOST, GO_HOST]), ("rules_only", []),
])
def test_automatic_job_still_saves_rule_results_when_models_fail_or_are_disabled(mode, provider_calls):
    seen = []

    def public_handler(request):
        if request.url.host == "www.python.org":
            return httpx.Response(200, html=f"<main><h1>证据引擎</h1><p>{FACTS}</p></main>")
        return httpx.Response(503)

    def model_handler(request):
        seen.append(request.url.host)
        return httpx.Response(503)

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(public_handler),
                     model_transport=httpx.MockTransport(model_handler))
    with TestClient(app) as client:
        assert client.put("/api/v1/settings", json={
            "deepseekApiKey": DEEP, "googleApiKey": GOOGLE, "aiProviderMode": mode, "autoTryModelVersions": False,
        }).status_code == 200
        result = client.post("/api/v1/collect/jobs", json={
            "mode": "target", "region": "global", "query": PROJECT, "maxItems": 1,
        })
        assert result.status_code == 202
        stream = client.get(f"/api/v1/collect/jobs/{result.json()['jobId']}/stream")
        frames = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
        assert (frames[-2]["step"], frames[-2]["status"], frames[-2]["progress"]) == (4, "running", 80)
        assert frames[-1]["status"] == "done" and frames[-1]["addedCount"] == 1
        project = client.get("/api/v1/projects/" + frames[-1]["addedIds"][0]).json()
        assert any(item["value"] == "94.2%" for item in project["metrics"])
    assert seen == provider_calls


@pytest.mark.parametrize("route", ["manual", "collect"])
def test_both_real_entry_points_persist_verified_model_award_and_drop_fiction(route):
    def public_handler(request):
        if request.url.host == "www.python.org":
            return httpx.Response(200, html=f"<main><h1>证据引擎</h1><p>{FACTS}</p></main>")
        return httpx.Response(503)

    def model_handler(request):
        body = assert_protocol(request)
        assert FACTS in body["sources"][0]["snapshot"]
        assert app.state.repository.health_counts()[0] == 0
        return responses(request, {
            "metrics": [{"label": "验证数值", "value": "94.2%", "refIdx": 0, "quote": FACTS},
                        {"label": "虚假数值", "value": "99.9%", "refIdx": 0}],
            "award": {"event": "挑战杯", "tier": "全国一等奖", "year": "2025", "refIdx": 0, "quote": FACTS},
        })

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(public_handler),
                     model_transport=httpx.MockTransport(model_handler))
    with TestClient(app) as client:
        assert client.put("/api/v1/settings", json={"llmApiKey": DEEP}).status_code == 200
        if route == "manual":
            result = client.post("/api/v1/projects/manual", json={"url": PROJECT})
            assert result.status_code == 200
        else:
            assert client.post("/api/v1/collect/jobs", json={
                "mode": "target", "region": "global", "query": PROJECT, "maxItems": 1,
            }).status_code == 202
        [project] = client.get("/api/v1/projects").json()["items"]
        assert project["award"]["tier"] == "全国一等奖" and project["award"]["year"] == "2025"
        assert any(item["label"] == "准确率" and item["value"] == "94.2%" for item in project["metrics"])
        # A value-only label does not identify the reported accuracy measurement.
        assert not any(item["label"] == "验证数值" for item in project["metrics"])
        assert not any(item["value"] == "99.9%" for item in project["metrics"])



def test_numeric_proof_rejects_the_unsigned_or_truncated_form_of_a_source_value(evidence_package):
    record, captures, snapshots = evidence_package
    captures[PROJECT] += " 第二组实际收益为 -14.3%，第三组的结果为 .7%。"
    result = {"metrics": [
        {"label": "正收益", "value": "14.3%", "refIdx": 0},
        {"label": "负收益", "value": "-14.3%", "refIdx": 0},
        {"label": "实际结果", "value": "7%", "refIdx": 0},
    ]}
    refined = refine_record(
        record, captures, credentials(), snapshots, httpx.MockTransport(lambda req: responses(req, result)),
    )
    assert [metric.value for metric in refined.metrics] == ["89.1%", "-14.3%"]
    validate_record(refined, snapshots, captures)


def test_refresh_recalculates_vitality_when_a_verified_award_year_is_added(repository, evidence_package):
    record, captures, snapshots = evidence_package
    record.award = AwardInfo(event="挑战杯", tier="全国一等奖")
    old, inserted = repository.merge_project(record, captures=captures)
    assert inserted and old.award.year == "" and not old.github.post_award_active
    result = {"award": {"year": "2025", "refIdx": 0, "quote": FACTS}}
    refined = refine_record(
        record, captures, credentials(), snapshots, httpx.MockTransport(lambda req: responses(req, result)),
    )
    saved, inserted = repository.merge_project(refined, captures=captures)
    assert not inserted and saved.curation == old.curation
    assert saved.award.year == "2025" and saved.github.post_award_active is False
    assert saved.vitality == "insufficient_evidence"
    assert repository.list_projects(only_active=True).items == []


def test_unrecognized_model_rejection_uses_the_configured_failover():
    seen = []

    def handler(request):
        payload = json.loads(request.content)
        if request.url.host == DS_HOST:
            model = payload["model"]
            seen.append(model)
            if model == "fixture-retired":
                return httpx.Response(400, json={"error": {"message": "synthetic retired model"}})
        else:
            seen.append(request.url.path.rsplit("/", 1)[-1].removesuffix(":generateContent"))
        return responses(request, {"metrics": []})

    backup = credentials(deepseekModel="fixture-retired", googleModel="gemini-3.5-flash-lite")
    transport = httpx.MockTransport(handler)
    assert request_refinement(backup, '{"sources":[]}', transport) == {"metrics": []}
    assert request_refinement(
        credentials("deepseek_only", deepseekModel="deepseek-flash"), '{"sources":[]}', transport,
    ) == {"metrics": []}
    assert seen == ["fixture-retired", "fixture-retired", "gemini-3.5-flash-lite", "deepseek-flash"]

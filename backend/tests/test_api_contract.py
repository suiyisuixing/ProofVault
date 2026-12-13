import csv
import io
import json
import re
import sqlite3
import os
import stat

from authorized_client import AuthorizedClient as TestClient
import pytest

from app.main import create_app
from app.schemas import CollectJobCreate
from conftest import CN_QUOTE, CN_URL, GLOBAL_QUOTE, GLOBAL_URL, REPO_QUOTE, REPO_URL

API = "/api/v1"
PROJECT_KEYS = {
    "id", "region", "regionLabel", "topic", "name", "subtitle", "summary", "demoUrl", "videoUrl",
    "award", "github", "metrics", "sources", "curation", "createdAt", "updatedAt",
    "section", "outputLanguage", "editorialTitle", "editorialBody", "paper",
    "awardDate", "eventDate", "firstCapturedAt", "latestActivityAt", "vitality", "softwareTrack",
    "verifiedRepositoryUrl",
    "latestCommitAt", "latestReleaseAt", "commits30d", "activeWeeks90d", "activityObservedAt", "activityLimits",
}
SOURCE_KEYS = {"title", "domain", "url", "httpCode", "status", "fetchedAt", "quote", "snapshotPath"}
GITHUB_KEYS = {
    "hasRepo", "repo", "url", "stars", "starsDelta", "forks", "issues", "license", "stack",
    "lastCommit", "lastCommitIso", "postAwardActive", "vitalityNote",
}


def test_health_cors_database_pragmas(client, repository, data_dir):
    health = client.get(f"{API}/health").json()
    assert re.fullmatch(r"source-[0-9a-f]{64}|bundle-[0-9a-f]{64}", health.pop("buildId"))
    assert health == {
        "status": "ok", "version": "1.2.3", "dbProjectsCount": 0,
        "activeSchedulesCount": 0, "llmConfigured": False, "githubTokenConfigured": False,
    }
    headers = {
        "Origin": "http://127.0.0.1:5173",
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "content-type, x-test",
    }
    preflight = client.options(f"{API}/projects/a/curation", headers=headers)
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == headers["Origin"]
    assert "PATCH" in preflight.headers["access-control-allow-methods"]
    assert "x-test" in preflight.headers["access-control-allow-headers"]
    with repository.db.transaction(write=True) as db:
        assert (data_dir / "proofvault.db").is_file()
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("INSERT INTO collect_events(job_id, event_json) VALUES ('missing', '{}')")
        fts = db.execute("SELECT sql FROM sqlite_master WHERE name = 'projects_fts'").fetchone()[0]
        assert "fts5" in fts.lower() and "trigram" in fts.lower()


def test_api_restricts_browser_origins_and_hosts(client):
    outside = {"Origin": "https://external.invalid"}
    preflight = client.options(f"{API}/projects", headers={**outside, "Access-Control-Request-Method": "GET"})
    assert preflight.status_code == 400 and "access-control-allow-origin" not in preflight.headers
    for headers in (outside, {"Origin": "null"}, {"Origin": "http://localhost:8088"}, {"Sec-Fetch-Site": "cross-site"}):
        assert client.get(f"{API}/projects", headers=headers).status_code == 403
        assert client.post(f"{API}/schedules/missing/run-now", headers=headers).status_code == 403
    assert client.get(f"{API}/projects", headers={"Host": "external.invalid"}).status_code == 400
    native = {"Host": "127.0.0.1:32001", "Origin": "http://127.0.0.1:32001"}
    assert client.get(f"{API}/projects", headers=native).status_code == 200
    for origin in ("http://localhost:5178", "http://[::1]:5173", "http://127.0.0.1:8788"):
        local = client.get(f"{API}/projects", headers={"Host": "[::1]:18765", "Origin": origin})
        assert local.status_code == 200 and local.headers["access-control-allow-origin"] == origin


def test_contract_camelcase_and_lists(client, seeded):
    data = client.get(f"{API}/projects").json()
    assert set(data) == {"items", "total", "counts", "topics"}
    assert data["total"] == 2
    assert data["counts"] == {"all": 2, "cn": 1, "global": 1}
    assert data["topics"][0] == "全部课题"
    assert set(data["topics"][1:]) == {record.topic for record in seeded}
    for record in data["items"]:
        assert set(record) == PROJECT_KEYS
        assert set(record["award"]) == {"shortEvent", "event", "track", "tier", "year", "org", "date", "publishedAt"}
        assert set(record["github"]) == GITHUB_KEYS
        assert set(record["curation"]) == {"bookmarked", "rating", "notes", "tags"}
        assert set(record["sources"][0]) == SOURCE_KEYS
    domestic = client.get(f"{API}/projects/docshield").json()
    [metric] = domestic["metrics"]
    assert {key: metric[key] for key in ("label", "value", "refIdx")} == {
        "label": "复杂专利表格抽取 F1", "value": "94.2%", "refIdx": 0,
    }
    assert metric["evidence"]["status"] == "matched"
    assert metric["evidence"]["quote"] in CN_QUOTE
    assert domestic["github"]["postAwardActive"] is False
    assert domestic["awardDate"] == "" and domestic["vitality"] == "insufficient_evidence"
    assert domestic["sources"][0]["url"] == CN_URL


@pytest.mark.parametrize(("params", "ids"), [
    ({"region": "all"}, ["crawl-global", "docshield"]),
    ({"region": "cn"}, ["docshield"]),
    ({"region": "global"}, ["crawl-global"]),
    ({"onlyActive": "true"}, []),
    ({"q": "挑战杯"}, ["docshield"]),
    ({"q": "专利"}, ["docshield"]),
    ({"q": "化验单"}, ["crawl-global"]),
    ({"q": "FaStAPI"}, ["docshield"]),
    ({"q": "CRA WL"}, []),
    ({"q": "crawl"}, ["crawl-global"]),
    ({"q": "encode/http"}, ["docshield"]),
    ({"q": "全国特等奖"}, ["docshield"]),
    ({"q": "94.2%"}, ["docshield"]),
    ({"q": 'crawl" OR "DocShield'}, []),
    ({"q": "%_"}, []),
    ({"topic": "全部课题", "sort": "stars"}, ["docshield", "crawl-global"]),
    ({"topic": "RAG / 证据核验", "region": "cn", "q": "专利",
      "onlyActive": "true", "sort": "year"}, []),
    ({"region": "global", "q": "挑战杯"}, []),
    ({"region": "global", "onlyActive": "true"}, []),
    ({"sort": "year"}, ["crawl-global", "docshield"]),
])
def test_sql_search_filter_sort_and_global_counts(client, seeded, params, ids):
    response = client.get(f"{API}/projects", params=params)
    assert response.status_code == 200
    payload = response.json()
    assert [record["id"] for record in payload["items"]] == ids
    assert payload["total"] == len(ids)
    assert payload["counts"] == {"all": 2, "cn": 1, "global": 1}
    assert "RAG / 证据核验" in payload["topics"]


@pytest.mark.parametrize("params", [{"region": "eu"}, {"sort": "name"}, {"onlyActive": "yes"}])
def test_unknown_query_enums_rejected(client, params):
    assert client.get(f"{API}/projects", params=params).status_code == 422


def test_curation_refresh_delete_and_fts_consistency(client, seeded, repository):
    path = f"{API}/projects/docshield"
    initial = client.get(path).json()
    response = client.patch(f"{path}/curation", json={"bookmarked": True, "rating": 5, "notes": "重点", "tags": ["试验"]})
    assert response.status_code == 200
    assert response.json()["curation"] == {"bookmarked": True, "rating": 5, "notes": "重点", "tags": ["试验"]}
    assert response.json()["createdAt"] == initial["createdAt"]
    assert response.json()["updatedAt"] > initial["updatedAt"]
    response = client.patch(f"{path}/curation", json={"notes": ""})
    assert response.json()["curation"]["bookmarked"] is True
    assert response.json()["curation"]["notes"] == ""
    domestic = seeded[0]
    domestic.name = "Proof index"
    domestic.sources[0].quote = CN_QUOTE.replace("DocShield", domestic.name)
    record = repository.upsert_project(domestic, captures={CN_URL: domestic.sources[0].quote})
    assert record.curation.rating == 5
    assert client.get(f"{API}/projects", params={"q": "DocShield"}).json()["total"] == 0
    assert client.get(f"{API}/projects", params={"q": "Proof index"}).json()["total"] == 1
    assert client.delete(path).json() == {"deleted": True, "id": "docshield"}
    assert client.get(f"{API}/projects", params={"q": "Proof index"}).json()["total"] == 0
    remaining = client.get(f"{API}/projects").json()
    assert remaining["counts"] == {"all": 1, "cn": 0, "global": 1}
    assert remaining["topics"] == ["全部课题", "AI Agent / 爬虫"]
    assert client.get(path).status_code == 404
    assert client.delete(path).status_code == 404
    assert client.patch(f"{path}/curation", json={}).status_code == 404


def test_settings_masked_partial_updates_mode_and_persistence(client, data_dir):
    path = f"{API}/settings"
    tokens = {"githubToken": "ghp_fixture-secret_9a2F", "llmApiKey": "sk-fixture-secret-81c0"}
    response = client.put(path, json=tokens | {"requestTimeoutSec": 12, "enableCnSources": False})
    assert response.status_code == 200
    view = response.json()
    old_view = {
        "githubTokenMasked": "ghp_****9a2F", "hasGithubToken": True,
        "llmBaseUrl": "https://api.deepseek.com/v1", "llmModel": "deepseek-chat",
        "hasLlmApiKey": True, "llmApiKeyMasked": "sk-****81c0",
        "enableCnSources": False, "enableGlobalSources": True, "requestTimeoutSec": 12,
    }
    assert {key: view[key] for key in old_view} == old_view
    assert view["hasDeepseekApiKey"] is True
    assert view["deepseekApiKeyMasked"] == old_view["llmApiKeyMasked"]
    response = client.put(path, json={"githubToken": "", "llmApiKey": "  ", "llmModel": "test-model"})
    assert response.json()["githubTokenMasked"] == view["githubTokenMasked"]
    assert response.json()["llmApiKeyMasked"] == view["llmApiKeyMasked"]
    settings_file = data_dir / "settings.json"
    if os.name != "nt":
        assert stat.S_IMODE(settings_file.stat().st_mode) == 0o600
    assert all(json.loads(settings_file.read_text())[key] == value for key, value in tokens.items())

    with TestClient(create_app()) as restarted:
        response = restarted.get(path)
        assert response.json()["llmModel"] == "test-model"
        assert all(secret not in response.text for secret in tokens.values())
        assert all(key not in response.json() for key in tokens)
        status = restarted.get(f"{API}/health").json()
        assert status["llmConfigured"] is True and status["githubTokenConfigured"] is True

    response = client.put(path, json=tokens | {"requestTimeoutSec": -1})
    assert response.status_code == 422
    assert all(secret not in response.text for secret in tokens.values())


@pytest.mark.parametrize(("format", "suffix", "mime"), [
    ("markdown", "md", "text/markdown"), ("csv", "csv", "text/csv"), ("json", "json", "application/json"),
])
def test_export_all_formats_keep_each_source_and_quote(client, seeded, format, suffix, mime):
    response = client.post(f"{API}/export", json={"projectIds": [], "format": format})
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"filename", "mimeType", "content"}
    assert payload["filename"].endswith(f".{suffix}") and payload["mimeType"] == mime
    content = payload["content"]
    for url, quote in [(CN_URL, CN_QUOTE), (REPO_URL, REPO_QUOTE), (GLOBAL_URL, GLOBAL_QUOTE)]:
        assert url in content
        assert quote in content
    if format == "markdown":
        assert "| --- |" not in content and "  > " + CN_QUOTE in content
        assert f"]({CN_URL})" in content and "全国特等奖" in content and "Stars 3000" in content
    elif format == "csv":
        assert content.startswith("\ufeff")
        rows = list(csv.DictReader(io.StringIO(content.lstrip("\ufeff"))))
        assert {row["来源链接"]: row["原文引文"] for row in rows} == {
            CN_URL: CN_QUOTE, REPO_URL: REPO_QUOTE, GLOBAL_URL: GLOBAL_QUOTE,
        }
    else:
        assert len(json.loads(content)) == 2
        assert all(set(record) == PROJECT_KEYS for record in json.loads(content))


def test_export_selection_keeps_order_and_deduplicates(client, seeded):
    response = client.post(f"{API}/export", json={
        "projectIds": ["docshield", "unknown", "docshield", "crawl-global"], "format": "json",
    })
    assert [row["id"] for row in json.loads(response.json()["content"])] == ["docshield", "crawl-global"]


def assert_stream(response, job_id, *, interrupted=False):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = response.text.strip().split("\n\n")
    assert all(frame.startswith("data: ") for frame in frames)
    events = [json.loads(frame.removeprefix("data: ")) for frame in frames]
    expected = [(1, "discover", "running")]
    if not interrupted:
        expected.extend([
            (2, "extract", "running"), (3, "github_telemetry", "running"), (4, "verify_persist", "running"),
        ])
    expected.append((4, "verify_persist", "failed"))
    assert [(event["step"], event["stage"], event["status"]) for event in events] == expected
    for event in events:
        assert set(event) == {
            "jobId", "step", "totalSteps", "stage", "status", "progress", "message", "addedCount", "addedIds",
        }
        assert event["jobId"] == job_id and event["totalSteps"] == 4
        assert event["addedCount"] == 0 and event["addedIds"] == []
    return events[-1]


def test_schedules_run_now_job_sse_and_persistence(client):
    path = f"{API}/schedules"
    payload = {"name": "每日追踪", "region": "global", "topics": ["专利"], "cronExpr": "30 8 * * *"}
    assert client.post(path, json=payload | {"cronExpr": "90 8 * * *"}).status_code == 422
    response = client.post(path, json=payload)
    assert response.status_code == 201
    rule = response.json()
    assert set(rule) == {"id", "name", "region", "topics", "cronExpr", "enabled", "lastRunAt", "lastSuccessAt", "nextRunAt"}
    assert rule["enabled"] is True and rule["nextRunAt"].endswith(" 08:30")
    schedule_id = rule["id"]
    assert client.get(f"{API}/health").json()["activeSchedulesCount"] == 1
    response = client.patch(f"{path}/{schedule_id}", json={"enabled": False, "cronExpr": "0 20 * * *"})
    assert response.json()["enabled"] is False
    assert response.json()["cronExpr"] == "0 20 * * *"
    assert client.get(f"{API}/health").json()["activeSchedulesCount"] == 0
    response = client.post(f"{path}/{schedule_id}/run-now")
    assert response.status_code == 202 and set(response.json()) == {"jobId"}
    job_id = response.json()["jobId"]
    assert_stream(client.get(f"{API}/collect/jobs/{job_id}/stream"), job_id)

    with TestClient(create_app()) as restarted:
        [rule] = restarted.get(path).json()["items"]
        [job] = restarted.get(f"{API}/collect/jobs").json()["items"]
        assert rule["id"] == schedule_id and rule["lastRunAt"]
        assert not rule["lastSuccessAt"]
        assert job["jobId"] == job_id and job["status"] == "failed"
        assert job["region"] == "global" and job["query"] == "专利" and job["mode"] == "radar"
    assert client.delete(f"{path}/{schedule_id}").json() == {"deleted": True, "id": schedule_id}
    assert client.get(path).json() == {"items": []}
    assert client.post(f"{path}/{schedule_id}/run-now").status_code == 404


@pytest.mark.parametrize("mode", ["radar", "topic", "target"])
def test_collect_accepts_request_and_replays_honest_terminal_frame(client, mode):
    path = f"{API}/collect/jobs"
    response = client.post(path, json={"mode": mode, "region": "all", "query": "检索", "maxItems": 8})
    assert response.status_code == 202
    job = response.json()
    assert set(job) == {"jobId", "status", "mode", "region", "query", "createdAt"}
    assert job["status"] == "running" and job["mode"] == mode
    frame = assert_stream(client.get(f"{path}/{job['jobId']}/stream"), job["jobId"])
    assert "未获得可核验" in frame["message"]
    assert client.get(f"{path}/missing/stream").status_code == 404


def test_collection_stream_resumes_after_last_received_id_and_replays_terminal(client):
    endpoint = f"{API}/collect/jobs"
    started = client.post(endpoint, json={"mode": "target", "region": "all", "query": "fixture"}).json()
    url = f"{endpoint}/{started['jobId']}/stream"

    def frames(after):
        response = client.get(url, params={"after": after})
        assert response.status_code == 200
        return [
            (int(frame.splitlines()[0].removeprefix("id: ")), json.loads(frame.splitlines()[1].removeprefix("data: ")))
            for frame in response.text.strip().split("\n\n")
        ]

    history = frames(0)
    assert len(history) > 2
    assert frames(history[1][0]) == history[2:]
    assert frames(history[-1][0]) == [history[-1]]
    assert history[-1][1]["status"] == "failed"
    assert [job["jobId"] for job in client.get(endpoint).json()["items"]] == [started["jobId"]]


def test_recent_jobs_and_recovery_after_interruption(client, repository):
    path = f"{API}/collect/jobs"
    payload = CollectJobCreate(mode="target", region="cn")
    for _ in range(20):
        repository.start_job(payload)
    tail = repository.start_job(payload)
    active_jobs = client.get(path).json()["items"]
    assert len(active_jobs) == 20 and active_jobs[0]["jobId"] == tail.job_id
    with TestClient(create_app()) as restarted:
        frame = assert_stream(restarted.get(f"{path}/{tail.job_id}/stream"), tail.job_id, interrupted=True)
        assert "重启" in frame["message"]

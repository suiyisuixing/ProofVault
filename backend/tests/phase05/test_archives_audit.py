import base64
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO, StringIO
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import httpx
from authorized_client import AuthorizedClient as TestClient

from app.connectors.cn_sources.free_search import SEARCH_PACER
from app.main import create_app

API = "/api/v1"
MAIN = "https://www.python.org/about/"
SECOND = "https://www.pku.edu.cn/projects/proof-tool"
PORTAL = "https://contest.pku.edu.cn/"
NOT_FOUND = "https://contest.pku.edu.cn/missing"
CHALLENGE = "https://contest.pku.edu.cn/challenge"
ZONE = ZoneInfo("Asia/Shanghai")


def local(value):
    return datetime.fromisoformat(value).replace(tzinfo=ZONE)


def html(title, text):
    return httpx.Response(
        200, text=f"<html><head><title>{title}</title></head><body><main>{text}</main></body></html>",
        headers={"content-type": "text/html; charset=utf-8"},
    )


def test_daily_md_snapshots_filters_and_all_date_formats(data_dir):
    now = [local("2026-12-08T23:51:07")]
    original = ["真实版本甲，程序在公开文档展示证据记录与真实性校对。"]

    def network(request):
        if str(request.url) == MAIN:
            return html("验证记录器", original[0])
        if str(request.url) == SECOND:
            return html("证据分析台", "公开技术文档展示逐句校对与来源验证，正文内容可在线查询。")
        return httpx.Response(404)

    app = create_app(outbound_transport=httpx.MockTransport(network), enable_scheduler=False, schedule_clock=lambda: now[0])
    with TestClient(app) as client:
        first = client.post(f"{API}/projects/manual", json={"url": MAIN}).json()
        now[0] = local("2026-12-08T23:59:48")
        original[0] = "真实版本乙，已补充事件索引与原始文本保护机制。"
        repeat = client.post(f"{API}/projects/manual", json={"url": MAIN}).json()
        assert repeat["id"] == first["id"]
        now[0] = local("2026-12-09T00:03:11")
        newer = client.post(f"{API}/projects/manual", json={"url": SECOND}).json()

        listing = client.get(f"{API}/archives/daily").json()
        assert listing["archiveDir"] == str(data_dir / "daily_archives")
        dec9, dec8 = listing["items"]
        assert (dec9["date"], dec9["cnCount"], dec9["projectIds"]) == ("2026-12-09", 1, [newer["id"]])
        assert dec8 == {
            "date": "2026-12-08", "runCount": 2, "projectCount": 1, "cnCount": 0, "globalCount": 1,
            "lastRunAt": "2026-12-08 23:59:48", "projectIds": [first["id"]],
            "mdPath": "daily_archives/2026-12/2026-12-08.md",
            "sizeBytes": (data_dir / "daily_archives/2026-12/2026-12-08.md").stat().st_size,
        }
        detail = client.get(f"{API}/archives/daily/2026-12-08").json()
        md = detail["markdown"]
        assert md == (data_dir / dec8["mdPath"]).read_text()
        assert md.index("23:51:07") < md.index("23:59:48")
        assert all(s in md for s in ("真实版本甲", "真实版本乙", "发现 URL 1", "抓取成功 1", "更新 1", MAIN))
        assert "Stars 0" not in md and md.count("<details>") == 1 and md.rstrip().endswith("</details>")
        assert [p["id"] for p in client.get(f"{API}/projects", params={"date": "2026-12-08"}).json()["items"]] == [first["id"]]
        both = client.get(f"{API}/projects", params={"dates": "2026-12-09,2026-12-08"}).json()
        assert both["counts"] == {"all": 2, "cn": 1, "global": 1}
        assert client.get(f"{API}/projects", params={"date": "2026-12-08", "region": "cn"}).json()["total"] == 0

        raw = client.get(f"{API}/snapshots/raw", params={"url": MAIN}).json()
        assert raw["revisionCount"] == 2 and original[0] in raw["latestText"]
        assert (data_dir / raw["snapshotPath"]).is_file()
        runs = client.get(f"{API}/audit/runs", params={"date": "2026-12-08"}).json()["items"]
        assert len(runs) == 2 and runs[0]["updatedCount"] == 1 and runs[1]["addedCount"] == 1
        assert all(run["mode"] == "manual" and run["status"] == "done" for run in runs)
        project = client.get(f"{API}/projects/{first['id']}/audit").json()
        assert project["projectId"] == first["id"] and len(project["aiAudits"]) == 2
        assert len(project["urlLogs"]) == 2 and project["sources"] == repeat["sources"]

        export = {"dates": ["2026-12-08", "2026-12-09", "2026-12-08"], "includeAuditTrail": True}
        summary = client.post(f"{API}/export", json=export | {"format": "markdown"}).json()
        assert summary["encoding"] == "utf-8"
        assert summary["content"].index("## 2026-12-09") < summary["content"].index("## 2026-12-08")
        assert summary["content"].count("<summary>运行与爬取记录</summary>") == 2
        data = client.post(f"{API}/export", json=export | {"format": "json"}).json()
        chapters = json.loads(data["content"])
        assert [c["date"] for c in chapters] == ["2026-12-09", "2026-12-08"]
        assert [c["projects"][0]["id"] for c in chapters] == [newer["id"], first["id"]]
        assert len(chapters[1]["audit"]) == 2
        response = client.post(f"{API}/export", json=export | {"format": "zip"}).json()
        assert response["filename"].endswith(".zip") and response["mimeType"] == "application/zip"
        assert response["encoding"] == "base64"
        with ZipFile(BytesIO(base64.b64decode(response["content"], validate=True))) as package:
            assert package.testzip() is None
            assert package.namelist() == [
                "2026-12-09_ProofVault_情报归档.md", "2026-12-09_爬取与AI审计证据.json",
                "2026-12-08_ProofVault_情报归档.md", "2026-12-08_爬取与AI审计证据.json", "summary.csv",
            ]
            raw_csv = package.read("summary.csv")
            assert raw_csv.startswith(b"\xef\xbb\xbf")
            rows = list(csv.DictReader(StringIO(raw_csv.decode("utf-8-sig"))))
            assert [row["日期"] for row in rows] == ["2026-12-09", "2026-12-08"]
            assert [row["来源链接"] for row in rows] == [SECOND, MAIN]
            assert len(json.loads(package.read("2026-12-08_爬取与AI审计证据.json"))["items"]) == 2
        csv_response = client.post(f"{API}/export", json=export | {"format": "csv"}).json()
        assert csv_response["content"].encode() == raw_csv
        selected = client.post(f"{API}/export", json={"format": "markdown", "groupByDate": True,
                                                     "projectIds": [first["id"]]}).json()["content"]
        assert "验证记录器" in selected and "证据分析台" not in selected

        path = data_dir / dec8["mdPath"]
        path.unlink()
        assert client.get(f"{API}/archives/daily/2026-12-08").json()["markdown"] == md
        assert path.is_file()


def test_audit_model_fallback_and_gate_rejections_are_persisted_and_redacted(data_dir):
    github = "ghp_fixture-observation-secret"
    deepseek = "sk-fixture-deepsecret-sentinel"
    google = "not-a-prefix-fixture-Gemini"
    source = "Evaluation report. Accuracy is 94.2% on the reference corpus."

    def outbound(request):
        return html("Verified corpus tool", f"{source} Authorization: Bearer {github}")

    def model(request):
        assert request.url.host in {"api.deepseek.com", "generativelanguage.googleapis.com"}
        if request.url.host == "api.deepseek.com":
            assert request.headers["authorization"] == f"Bearer {deepseek}"
            return httpx.Response(429)
        assert request.headers["x-goog-api-key"] == google
        suggestions = {
            "metrics": [
                {"refIdx": 0, "label": "准确率", "value": "94.2%", "quote": source},
                {"refIdx": 0, "label": f"造假 {deepseek}", "value": "99.9%", "quote": source},
            ],
            "quotes": [{"refIdx": 0, "quote": f"Hallucinated quotation {google}"}],
            "summary": f"准确率 88.8% {github}",
            "summaryEvidence": {"refIdx": 0, "quote": source},
        }
        candidate = {"content": {"parts": [{"text": json.dumps(suggestions)}]}}
        return httpx.Response(200, json={"candidates": [candidate]})

    app = create_app(outbound_transport=httpx.MockTransport(outbound), model_transport=httpx.MockTransport(model),
                     enable_scheduler=False, schedule_clock=lambda: local("2026-12-09T20:20:07"))
    with TestClient(app) as client:
        assert client.put(f"{API}/settings", json={
            "githubToken": github, "deepseekApiKey": deepseek, "googleApiKey": google,
        }).status_code == 200
        result = client.post(f"{API}/projects/manual", json={"url": MAIN})
        assert result.status_code == 200
        runs = client.get(f"{API}/audit/runs").json()["items"]
        detail = client.get(f"{API}/audit/runs/{runs[0]['jobId']}").json()
        entry = detail["aiAudits"][0]
        assert entry["attemptedProviders"] == [
            "deepseek:deepseek-flash（非思考）", "deepseek:deepseek-flash", "deepseek:deepseek-v4-pro",
            "google:gemini-2.5-flash",
        ] and entry["status"] == "refined"
        assert entry["activeProvider"] == detail["summary"]["aiProviderUsed"] == "google"
        assert any("94.2%" in x for x in entry["acceptedFields"])
        assert any("99.9%" in x for x in entry["rejectedHallucinations"])
        assert any("88.8%" in x for x in entry["rejectedHallucinations"])
        assert any("Hallucinated quotation" in x for x in entry["rejectedHallucinations"])
        assert "模型输入" in entry["note"] and "模型输出" in entry["note"]
        assert all(metric["value"] != "99.9%" for metric in result.json()["metrics"])
        raw = client.get(f"{API}/snapshots/raw", params={"url": MAIN}).json()
        assert source in raw["latestText"]
        md = client.get(f"{API}/archives/daily/2026-12-09").json()["markdown"]
        assert "99.9%" not in md and "94.2%" in md
        pdf = client.post(f"{API}/export", json={"format": "zip", "dates": ["2026-12-09"]}).json()
        with ZipFile(BytesIO(base64.b64decode(pdf["content"]))) as bundle:
            report = bundle.read("2026-12-09_爬取与AI审计证据.json").decode()
        assert "99.9%" in report
        for artifact in (raw["latestText"], json.dumps(detail), md, report):
            assert not any(secret in artifact for secret in (github, deepseek, google))
        with app.state.repository.db.transaction() as db:
            persisted = db.execute("SELECT log_json FROM audit_ai_logs").fetchone()[0]
            assert not any(secret in persisted for secret in (github, deepseek, google))


def test_collection_records_search_and_explicit_portal_rejection(monkeypatch, data_dir):
    monkeypatch.setattr(SEARCH_PACER, "wait", lambda *_args, **_kwargs: None)

    def network(request):
        url = str(request.url)
        if request.url.host == "cn.bing.com":
            rss = "<rss><channel>" + "".join(
                f"<item><title>{title}</title><link>{link}</link></item>" for title, link in (
                    ("每日大赛", PORTAL), ("真实核验项目", SECOND), ("无效项目", NOT_FOUND), ("验证页", CHALLENGE),
                )
            ) + "</channel></rss>"
            return httpx.Response(200, text=rss, headers={"content-type": "application/rss+xml"})
        if url == PORTAL:
            return html("每日大赛_每日大赛官网_在线创意挑战与技能",
                        "本站提供赛事日历、赛事分类和报名入口，便于浏览各类赛事导航。")
        if url == SECOND:
            return html("真实核验项目", "项目公开技术说明介绍可读的原文索引，并提供原文核验流程。")
        if url == CHALLENGE:
            return httpx.Response(200, headers={"cf-mitigated": "challenge"})
        return httpx.Response(404)

    app = create_app(outbound_transport=httpx.MockTransport(network), enable_scheduler=False)
    with TestClient(app) as client:
        started = client.post(f"{API}/collect/jobs", json={"mode": "topic", "query": "核验工具", "region": "cn"})
        assert started.status_code == 202
        detail = client.get(f"{API}/audit/runs/{started.json()['jobId']}").json()
        assert detail["summary"]["status"] == "done"
        assert detail["summary"]["discoveredUrlsCount"] == 4
        assert detail["summary"]["rejectedCount"] >= 3
        assert any("核验工具 获奖 开源 项目" in query for query in detail["queriesExecuted"])
        rows = {row["url"]: row for row in detail["urlLogs"]}
        assert any(row["phase"] == "discover" and "duckduckgo.com" in row["url"] for row in rows.values())
        assert rows[PORTAL]["httpCode"] == 200 and rows[PORTAL]["outcome"] == "rejected"
        assert "泛赛事门户导航首页" in rows[PORTAL]["reason"]
        assert rows[NOT_FOUND]["httpCode"] == 404 and rows[NOT_FOUND]["outcome"] == "rejected"
        assert rows[CHALLENGE]["httpCode"] == 200 and "验证" in rows[CHALLENGE]["reason"]
        assert rows[SECOND]["outcome"] == "accepted" and rows[SECOND]["bytes"] > 0
        assert rows[SECOND]["durationMs"] >= 0
        items = client.get(f"{API}/projects").json()["items"]
        assert [item["name"] for item in items] == ["真实核验项目"]
        listing = client.get(f"{API}/archives/daily").json()["items"]
        assert listing[0]["projectIds"] == [items[0]["id"]]
        assert not any("每日大赛" in path.read_text() for path in (data_dir / "daily_archives").rglob("*.md"))


def test_failed_manual_and_missing_resources_have_audit_without_records():
    def outbound(request):
        raise httpx.ReadTimeout("private diagnostic should not enter the ledger")

    app = create_app(outbound_transport=httpx.MockTransport(outbound), enable_scheduler=False)
    with TestClient(app) as client:
        assert client.post(f"{API}/projects/manual", json={"url": MAIN}).status_code == 422
        summary = client.get(f"{API}/audit/runs").json()["items"][0]
        detail = client.get(f"{API}/audit/runs/{summary['jobId']}").json()
        assert summary["status"] == "failed" and summary["rejectedCount"] == 1
        assert detail["urlLogs"][0]["httpCode"] == 0 and "超时" in detail["urlLogs"][0]["reason"]
        assert detail["aiAudits"] == []
        assert client.get(f"{API}/archives/daily").json()["items"] == []
        assert client.get(f"{API}/archives/daily/2026-12-08").status_code == 404
        assert client.get(f"{API}/audit/runs/missing").status_code == 404
        assert client.get(f"{API}/projects/missing/audit").status_code == 404
        assert client.get(f"{API}/snapshots/raw", params={"url": MAIN}).status_code == 404
        assert client.get(f"{API}/archives/daily/2026-02-30").status_code == 422
        assert client.get(f"{API}/projects", params={"dates": "2026-12-09,../invalid"}).status_code == 422
        assert client.post(f"{API}/export", json={"dates": ["../bad"], "format": "zip"}).status_code == 422


def test_concurrent_additions_to_one_archive_never_drop_batches(data_dir):
    def network(request):
        return html("核验记录 " + request.url.path,
                    "每份项目说明有源站可追溯的原文引文，从而验证并发归档写入。")

    app = create_app(outbound_transport=httpx.MockTransport(network), enable_scheduler=False,
                     schedule_clock=lambda: local("2026-12-10T08:20:05"))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=6) as parallel:
        jobs = list(parallel.map(
            lambda idx: client.post(f"{API}/projects/manual", json={"url": f"https://www.pku.edu.cn/tool/{idx}"}),
            range(8),
        ))
        assert all(result.status_code == 200 for result in jobs)
        day = client.get(f"{API}/archives/daily/2026-12-10").json()
        assert day["runCount"] == day["projectCount"] == 8
        assert day["markdown"].count("- 2026-12-10 08:20:05 · manual") == 8
        assert set(day["projectIds"]) == {result.json()["id"] for result in jobs}
        assert not list((data_dir / "daily_archives" / "2026-12").glob(".*.md.*"))


def test_archive_rebuilds_pending_day_after_a_write_error(monkeypatch, data_dir):
    from app.archives import service

    day = "2026-12-09"
    app = create_app(
        outbound_transport=httpx.MockTransport(lambda req: html("待恢复测试项目", "公开正文获准后保存到可恢复的归档索引。")),
        enable_scheduler=False, schedule_clock=lambda: local(f"{day}T23:09:12"),
    )

    def unavailable(*args):
        raise OSError("project fixture filesystem error")

    with monkeypatch.context() as overrides:
        overrides.setattr(service, "write_text_atomically", unavailable)
        with TestClient(app) as client:
            response = client.post(f"{API}/projects/manual", json={"url": MAIN})
            assert response.status_code == 200
            assert client.get(f"{API}/audit/runs").json()["items"][0]["addedCount"] == 1
            with app.state.repository.db.transaction() as db:
                assert db.execute("SELECT local_date FROM archive_dirty").fetchone()[0] == day
    path = data_dir / "daily_archives" / day[:7] / f"{day}.md"
    assert not path.exists()
    with TestClient(app) as restarted:
        assert path.is_file()
        assert restarted.get(f"{API}/archives/daily/{day}").json()["projectIds"] == [response.json()["id"]]
        with app.state.repository.db.transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM archive_dirty").fetchone()[0] == 0


def test_filtered_date_exports_use_historical_region_and_only_matching_runs():
    day = "2026-12-08"
    now = [local(f"{day}T11:00:00")]

    def network(request):
        return html(request.url.path + " 项目记录", "公开的项目文档介绍技术工具，可以逐项核对引文和来源。")

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(network),
                     schedule_clock=lambda: now[0])
    with TestClient(app) as client:
        def add(url, region):
            result = client.post(f"{API}/projects/manual", json={"url": url, "region": region})
            assert result.status_code == 200
            return result.json()["id"]

        project = add(MAIN, "cn")
        other = add(SECOND, "global")
        now[0] = local("2026-12-09T12:00:00")
        assert add(MAIN, "global") == project
        def day_index(**scope):
            return client.get(f"{API}/archives/daily", params=scope).json()["items"]

        cn_index, = day_index(region="cn")
        assert (cn_index["date"], cn_index["cnCount"], cn_index["projectIds"]) == (day, 1, [project])
        historical = next(item for item in day_index(region="global") if item["date"] == day)
        detail = client.get(f"{API}/archives/daily/{day}", params={"region": "global"}).json()
        assert historical["globalCount"] == historical["projectCount"] == detail["projectCount"] == 1
        assert historical["runCount"] == detail["runCount"] and historical["projectIds"] == [other]
        assert day_index(section="papers") == []
        assert client.get(f"{API}/archives/daily", params={"sections": "invalid"}).status_code == 422
        # An older live-library record has this date but was never frozen in its daily archive.
        now[0] = local(f"{day}T17:00:00")
        legacy = add("https://www.python.org/doc/", "global")
        with app.state.repository.db.transaction(write=True) as db:
            db.execute("DELETE FROM archive_run_projects WHERE project_id = ?", (legacy,))
        request = {"dates": [day], "region": "global", "includeAuditTrail": True}
        chapter, = json.loads(client.post(f"{API}/export", json=request | {"format": "json"}).json()["content"])
        assert [p["id"] for p in chapter["projects"]] == [other]
        assert [entry["summary"]["query"] for entry in chapter["audit"]] == [SECOND]
        exported = client.post(f"{API}/export", json=request | {"format": "zip"}).json()
        with ZipFile(BytesIO(base64.b64decode(exported["content"]))) as package:
            assert all(MAIN not in package.read(name).decode("utf-8-sig") for name in package.namelist())


def test_daily_run_counts_include_failed_attempts_after_a_success():
    day = "2026-12-10"
    now = [local(f"{day}T09:00:00")]
    transport = httpx.MockTransport(lambda req: httpx.Response(404) if str(req.url) == NOT_FOUND
                                    else html("档案检查", "本工具提供真实项目每日内容，完整保留所有运行审计详情。"))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=transport,
                               schedule_clock=lambda: now[0])) as client:
        assert client.post(f"{API}/projects/manual", json={"url": MAIN}).status_code == 200
        now[0] = local(f"{day}T09:45:00")
        assert client.post(f"{API}/projects/manual", json={"url": NOT_FOUND}).status_code == 422
        index, = client.get(f"{API}/archives/daily").json()["items"]
        detail = client.get(f"{API}/archives/daily/{day}").json()
        assert detail["runCount"] == index["runCount"] == len(detail["runs"]) == 2
        assert index["lastRunAt"] == detail["updatedAt"] == f"{day} 09:45:00"


def test_historical_run_snapshot_keeps_the_capture_from_its_own_fetch(data_dir):
    import hashlib

    text = ["首次记录中有完整的原文说明，保存当天采集到的第一份公开正文。"]
    transport = httpx.MockTransport(lambda req: html("同一份来源", text[0]))
    with TestClient(create_app(enable_scheduler=False, outbound_transport=transport)) as client:
        def capture():
            project = client.post(f"{API}/projects/manual", json={"url": MAIN})
            assert project.status_code == 200
            run = client.get(f"{API}/audit/runs").json()["items"][0]
            detail = client.get(f"{API}/audit/runs/{run['jobId']}").json()
            return run["jobId"], detail["urlLogs"][0]

        first_job, first = capture()
        old_body = text[0]
        text[0] = "第二次采集已经替换原文。本次修改与第一份快照应能独立复核。"
        _, second = capture()
        route = f"{API}/snapshots/raw"
        for log, expected, excluded in ((first, old_body, text[0]), (second, text[0], old_body)):
            digest = log["snapshotSha256"]
            raw = client.get(route, params={"url": MAIN, "sha256": digest}).json()
            assert raw["snapshotMatch"] == "exact" and raw["revisionCount"] == 2
            assert raw["snapshotSha256"] == digest == hashlib.sha256(raw["latestText"].encode()).hexdigest()
            assert expected in raw["latestText"] and excluded not in raw["latestText"]

        repository = client.app.state.repository
        with repository.db.transaction(write=True) as db:
            db.execute("UPDATE audit_url_logs SET log_json = json_remove(log_json, '$.snapshotSha256') "
                       "WHERE job_id = ?", (first_job,))
        legacy = client.get(f"{API}/audit/runs/{first_job}").json()["urlLogs"][0]
        assert legacy["snapshotSha256"] == ""
        latest = client.get(route, params={"url": MAIN}).json()
        assert latest["snapshotMatch"] == "latest" and text[0] in latest["latestText"]
        assert client.get(route, params={"url": MAIN, "sha256": "0" * 64}).status_code == 404
        assert client.get(route, params={"url": MAIN, "sha256": "bad"}).status_code == 422
        # Losing the raw archive must never return the distinct project-evidence file for an exact request.
        (data_dir / first["snapshotPath"]).unlink()
        assert repository.snapshots.read_captures(MAIN)
        assert client.get(route, params={"url": MAIN, "sha256": first["snapshotSha256"]}).status_code == 404

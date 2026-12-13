from base64 import b64encode
from threading import Event
from urllib.parse import urlsplit

import httpx
import pytest
from bs4 import BeautifulSoup
from authorized_client import AuthorizedClient as TestClient

from app.analytics.diligence_models import DiligenceReport
from app.workspace.batch_models import BatchImport
from app.workspace.list_import import decode, parse_rows
from batch_fixtures import API, BlackboxReplay, application, replay_client, settled, submit


def test_frozen_public_award_claims_and_distinct_totals():
    source = BlackboxReplay()
    with replay_client(source) as client:
        batch = settled(client, submit(client, source.award_rows)["id"])
        wrong, correct = batch["rows"]
        assert wrong["awardClaim"]["verdict"] == "insufficient"
        assert not wrong["awardClaim"]["evidence"]
        assert wrong["activityClaim"]["verdict"] == "unchecked"
        assert correct["awardClaim"]["verdict"] == "match", correct
        assert correct["awardClaim"]["evidence"][0]["quote"]
        assert correct["awardClaim"]["evidence"][0]["anchor"]
        assert correct["awardClaim"]["decidedAt"]
        assert correct["report"]["awardDate"] == source.report.award_date
        assert correct["report"]["facts"]["latestCommitAt"] == source.report.facts.latest_commit_at
        assert correct["report"]["facts"]["activeWeeks90d"] is None
        assert wrong["report"]["awardEvent"] == correct["report"]["awardEvent"]
        assert [row["awardClaim"]["input"]["quote"] for row in batch["rows"]] == source.award_rows
        assert [row["anchor"] for row in batch["rows"]] == ["row=1", "row=2"]
        assert batch["totals"]["independentProjects"] == batch["totals"]["verifiedRepositories"] == 1
        assert batch["totals"]["awardMatches"] == batch["totals"]["awaitingReview"] == 1
        html = BeautifulSoup(client.get(f"{API}/{batch['id']}/brief").json()["content"], "html.parser")
        wrong_html, correct_html = html.select("tbody")
        assert "三等奖" in wrong_html.find("tr").get_text()
        assert "Grand Prize" in correct_html.find("tr").get_text()
        assert "奖项匹配" not in wrong_html.find("tr").get_text()
        assert "共收到 2 行，覆盖 1 个独立项目" in html.get_text()


@pytest.mark.parametrize("order", [(1, 0), (0,), (1,)])
def test_each_award_keeps_its_own_activity_on_reorder_and_reopen(order):
    source = BlackboxReplay()
    with replay_client(source) as client:
        rows = [source.award_rows[index] for index in order]
        batch = settled(client, submit(client, rows)["id"])
    with replay_client(source) as restarted:
        saved = restarted.get(f"{API}/{batch['id']}").json()
        assert saved["totals"]["awardMatches"] == saved["totals"]["postAwardActive"] == int(1 in order)
        assert saved["totals"]["awaitingReview"] == int(0 in order)
        brief = BeautifulSoup(restarted.get(f"{API}/{batch['id']}/brief").json()["content"], "html.parser")
        for idx, row, tbody in zip(order, saved["rows"], brief.select("tbody"), strict=True):
            assert row["originalText"] == source.award_rows[idx]
            assert row["activityClaim"]["verdict"] == ("match" if idx else "unchecked")
            assert ("赛后曾有开发记录" in tbody.find("tr").get_text()) == bool(idx)


def test_unknown_rows_have_disposition_and_can_be_corrected():
    seen = []

    def no_public_documents(request):
        seen.append(str(request.url))
        return httpx.Response(404)

    with TestClient(application(no_public_documents)) as client:
        batch = settled(client, submit(client, ["ProofVault", "ClassNote", "校园二手交易小程序", "开源代码审查工具"])["id"])
        assert batch["totals"]["unknown"] == batch["totals"]["awaitingReview"] == 4
        assert batch["verificationState"] == "unchecked"
        assert not seen
        assert all(row["checkStatus"] == "unchecked" and row["checkReason"] for row in batch["rows"])
        result = client.post(f"{API}/{batch['id']}/retry", json={"mode": "row", "rowIndex": 0, "softwareTrack": "software",
                                                                 "repositoryUrl": "https://gitee.com/team/tool"})
        assert result.status_code == 202, result.text
        corrected = settled(client, result.json()["id"])
        assert seen
        assert corrected["parentId"] == batch["id"]
        row = corrected["rows"][0]
        assert corrected["totals"]["unknown"] == 3 and corrected["totals"]["software"] == 1
        assert row["links"][0]["kind"] == "gitee" and row["links"][0]["disposition"] == "candidate"
        assert not row["repositoryUrls"] and row["checkedAt"]
        assert client.get(f"{API}/{batch['id']}").json() == batch


def test_pasted_rows_keep_duplicates_exclusions_and_multiple_link_roles():
    original = ("工具 | 研究组 | 赛事 · 一等奖 | https://devpost.com/software/fixture | "
                "https://github.com/test-team/tool | https://gitee.com/test-team/tool | https://www.python.org/fixture")
    filename, mime, raw = decode(BatchImport(text=f"{original}\n{original}\n3 | 无项目\n土壤调理材料"))
    rows = parse_rows(filename, mime, raw)
    assert [row.disposition for row in rows] == ["valid", "duplicate", "excluded", "valid"]
    assert rows[0].original_text == rows[1].original_text == original
    assert rows[1].anchor == "row=2" and rows[1].check_status == "unchecked"
    assert [(link.kind, link.disposition) for link in rows[0].links] == [
        ("devpost", "source"), ("github", "candidate"), ("gitee", "candidate"), ("unsupported", "unused"),
    ]
    assert rows[-1].software_track == "other" and rows[-1].check_reason


def test_retry_failures_sends_fresh_requests_and_keeps_revisions():
    source = BlackboxReplay()
    source.offline = True
    project = urlsplit(source.report.url)
    submission = (project.hostname, project.path)
    with replay_client(source) as client:
        base = settled(client, submit(client, source.award_rows)["id"])
        assert base["verificationState"] == "failed" and base["totals"]["failed"] == 2
        assert all(row["awardClaim"]["verdict"] == "failed" for row in base["rows"])
        calls = source.hits[submission]
        source.offline = False
        duplicated = submit(client, source.award_rows)
        assert duplicated["reused"] and duplicated["completedAt"] == base["completedAt"]
        assert source.hits[submission] == calls
        result = client.post(f"{API}/{base['id']}/retry", json={"mode": "failed"})
        assert result.status_code == 202, result.text
        child = settled(client, result.json()["id"])
        repeated = client.post(f"{API}/{base['id']}/retry", json={"mode": "failed"}).json()
        assert repeated["reused"] and repeated["id"] == child["id"]
        assert source.hits[submission] == calls + 2
        assert child["totals"]["failed"] == 0 and child["totals"]["awardMatches"] == 1
        unconditional = client.post(f"{API}/{child['id']}/retry", json={"mode": "all"})
        assert unconditional.status_code == 202
        latest = settled(client, unconditional.json()["id"])
        assert latest["parentId"] == child["id"] and source.hits[submission] == calls + 4
        assert client.get(f"{API}/{base['id']}").json() == base
    with replay_client(source) as restarted:
        items = restarted.get(API).json()["items"]
        assert [item["id"] for item in items] == [latest["id"], child["id"], base["id"]]
        assert all(item["status"] == "done" and item["completedAt"] for item in items)


def test_retry_mixed_batch_runs_only_failed_rows():
    source = BlackboxReplay()
    other_url = "https://devpost.com/software/temporary-outage-fixture"
    retry_seen = Event()
    switched = False

    def partial(request):
        if str(request.url) == other_url:
            if not switched:
                raise httpx.ReadTimeout("outage", request=request)
            retry_seen.set()
            return httpx.Response(404)
        return source(request)

    with replay_client(source, partial) as client:
        batch = settled(client, submit(client, [source.award_rows[1], f"Second tool | Team | {other_url}"])["id"])
        assert [row["checkStatus"] for row in batch["rows"]] == ["complete", "failed"]
        assert batch["verificationState"] == "partial"
        successes = source.hits.copy()
        switched = True
        result = client.post(f"{API}/{batch['id']}/retry", json={"mode": "failed"})
        retested = settled(client, result.json()["id"])
        assert retry_seen.is_set() and source.hits == successes
        assert retested["rows"][0] == batch["rows"][0]


def test_public_chinese_no_link_list_checks_year_track_institution_and_final_status(monkeypatch):
    hosts = {
        "https://contest.example.edu.cn/official": ("正式", "第一届", "高教主赛道", "示范大学", "一等奖"),
        "https://another.example.edu.cn/proposed": ("拟授奖", "第一届", "高教主赛道", "协作大学", "一等奖"),
        "https://other.example.edu.cn/official": ("正式", "第一届", "高教主赛道", "工程大学", "二等奖"),
        "https://contest.example.edu.cn/older": ("正式", "第二届", "产业赛道", "示范大学", "特等奖"),
    }
    project = "示范软件巡检项目"
    event = "中国国际大学生创新大赛"
    monkeypatch.setenv("PROOFVAULT_OFFICIAL_AWARDS_URLS", ",".join(hosts))

    def dispatch(request):
        if (entry := hosts.get(str(request.url))) is None:
            return httpx.Response(404)
        status, edition, track, institution, prize = entry
        year = 2026 if edition == "第一届" else 2025
        html = (f"<title>{event} · {edition} · {track} · {status}获奖名单</title>"
                f"<p>发布时间：{year}-11-10</p><table>"
                "<tr><th>作品名称</th><th>学校</th><th>获奖等级</th><th>成员</th></tr>"
                f"<tr><td>{project}</td><td>{institution}</td><td>{prize}</td><td>测试成员</td></tr></table>")
        return httpx.Response(200, html=html)

    raw = (f"作品名称,学校,赛事,届次,年份,赛道,获奖等级\n"
           f"{project},示范大学,{event},第一届,2026,高教主赛道,一等奖\n"
           f"{project},示范大学,{event},第一届,2026,高教主赛道,三等奖\n"
           f"{project},协作大学,{event},第一届,2026,高教主赛道,一等奖\n"
           f"{project},工程大学,{event},第一届,2026,高教主赛道,二等奖\n"
           f"{project},示范大学,{event},第二届,2025,产业赛道,特等奖\n"
           f"{project},示范大学,{event},第二届,2025,高教主赛道,特等奖\n")
    with TestClient(application(dispatch)) as client:
        response = client.post(API, json={"filename": "awards.csv", "content": b64encode(raw.encode()).decode()})
        assert response.status_code == 202, response.text
        batch = settled(client, response.json()["id"])
        assert [row["awardClaim"]["verdict"] for row in batch["rows"]] == [
            "match", "conflict", "insufficient", "match", "match", "insufficient",
        ], [(row["awardClaim"], row["checkReason"]) for row in batch["rows"]]
        assert batch["totals"]["independentProjects"] == 3
        assert batch["totals"]["awardMatches"] == 3
        assert batch["rows"][1]["awardClaim"]["evidence"][0]["anchor"] == "table=1&row=2"
        assert "拟授奖" in batch["rows"][2]["awardClaim"]["reason"]


def test_one_submission_retains_two_awards_and_two_distinct_repositories():
    source = BlackboxReplay()
    report = source.report
    other_event, other_tier = "Example Tools Hackathon", "Best Developer Tool"
    original_url = urlsplit(report.url)
    alternate_repo = "https://github.com/phasesixteen/fixture"
    alternate_readme = "https://api.github.com/repos/phasesixteen/fixture/readme"
    body = (
        f'<h1 id="app-title">{report.title}</h1><main><article>Developer tools improve reproducible results.</article></main>'
        f'<div class="software-list-content"><p><a href="https://datahub.devpost.com/">{report.award_event}</a></p>'
        f'<ul><li><span class="winner">Winner</span>{report.award_tier}</li></ul></div>'
        f'<div class="software-list-content"><p><a href="https://example-tools.devpost.com/">{other_event}</a></p>'
        f'<ul><li><span class="winner">Winner</span>{other_tier}</li></ul></div>'
        f'<div id="app-team"><a class="user-profile-link">{report.team[0].name}</a></div>'
        f'<div id="app-links"><a href="{report.related[0].url}">Primary</a><a href="{alternate_repo}">Companion</a></div>'
    )

    def dispatch(request):
        if (request.url.host, request.url.path) == (original_url.hostname, original_url.path):
            return httpx.Response(200, html=body)
        if str(request.url) == alternate_readme:
            encoded = b64encode(report.url.encode()).decode()
            return httpx.Response(200, json={"content": encoded, "encoding": "base64"})
        return source(request)

    with replay_client(source, dispatch) as client:
        batch = settled(client, submit(client, [source.award_rows[1], f"{report.title} | {report.team[0].name} | "
                                                      f"{other_event} · {other_tier} | {report.url}"])["id"])
        assert batch["totals"]["awardMatches"] == 2
        assert batch["totals"]["independentProjects"] == 1
        assert batch["totals"]["verifiedRepositories"] == 2
        for row in batch["rows"]:
            assert len(row["report"]["awardFindings"]) == 2
            assert len(row["repositoryUrls"]) == 2
        assert batch["rows"][0]["awardClaim"]["evidence"][0]["anchor"] != batch["rows"][1]["awardClaim"]["evidence"][0]["anchor"]


def test_legacy_batch_read_is_repeatable_preserves_bytes_and_can_resume(monkeypatch):
    import json

    source = BlackboxReplay()
    with replay_client(source) as first:
        batch = settled(first, submit(first, source.award_rows)["id"])
        service = first.app.state.workspace.batches
        key = batch["id"]
        original = first.get(f"/api/v1/research/snapshots/{batch['inputSha256']}").content
        assert first.patch(f"/api/v1/workspace/projects/{batch['rows'][1]['projectId']}/tracking",
                           json={"state": "review", "notes": "local synthetic note"}).status_code == 200
        old_fields = {"title", "institution", "award", "anchor", "softwareTrack", "status", "repositoryUrl",
                      "report", "error", "projectUrl", "projectId", "trackingState"}
        legacy = [{key: value for key, value in row.items() if key in old_fields} for row in batch["rows"]]
        with service.repository.db.transaction(write=True) as db:
            for index, row in enumerate(legacy):
                db.execute("UPDATE workspace_batch_rows SET row_json=? WHERE batch_id=? AND position=?",
                           (json.dumps(row), key, index))
            db.execute("UPDATE workspace_batches SET finished=0 WHERE id=?", (key,))
            db.execute("UPDATE workspace_batch_rows SET pending=1 WHERE batch_id=? AND position=0", (key,))
    before = source.hits[(urlsplit(source.report.url).hostname, urlsplit(source.report.url).path)]
    with replay_client(source) as restarted:
        first_read = restarted.get(f"{API}/{key}").json()
        assert first_read == restarted.get(f"{API}/{key}").json()
        old = first_read["rows"][1]
        assert old["checkReason"] == "旧版待复核" and old["awardClaim"]["verdict"] == "unchecked"
        assert old["originalText"] == source.award_rows[1] and old["trackingState"] == "review"
        assert first_read["totals"]["awardMatches"] == 0
        assert restarted.get(f"/api/v1/research/snapshots/{batch['inputSha256']}").content == original
        restarted.app.state.workspace.batches.resume_incomplete()
        resumed = settled(restarted, key)
        assert resumed["rows"][1] == old and resumed["rows"][0]["checkStatus"] == "complete"
        assert resumed["rows"][0]["event"] == "测试赛事甲"
        assert source.hits[(urlsplit(source.report.url).hostname, urlsplit(source.report.url).path)] == before + 1
        entry = restarted.get(f"/api/v1/workspace/projects/{old['projectId']}").json()
        assert entry["notes"] == "local synthetic note" and entry["state"] == "review"

from hashlib import sha256

import httpx
from authorized_client import AuthorizedClient as TestClient

from app.analytics.snapshot_diff import Observation, compare
from app.main import create_app


NOTICE = "https://www.tiaozhanbei.net/article/13/"
NAME = "河道水质监测终端"


def official_html(status):
    headings = "".join(f"<th>{value}</th>" for value in ("作品名称", "获奖等级", "学校", "团队成员"))
    rows = "".join(f"<tr><td>参赛作品{i}</td><td>三等奖</td><td>其他大学</td><td></td></tr>" for i in range(61))
    return f"""
        <meta charset="utf-8"><title>2026年挑战杯{status}</title><main>
        <p>发布日期：2026年1月2日</p>
        <table><tr>{headings}</tr>{rows}
        <tr><td>{NAME}</td><td>特等奖</td><td>示范科技大学</td><td>王小河</td></tr></table>
        <a href="https://github.com/example/monitor">原型仓库</a>
        <a href="https://gitee.com/example/same-name">同名候选</a>
        <a href="https://www.bilibili.com/video/BV1Example">路演</a>
        </main>
    """.encode()


def test_cold_chinese_award_checks_official_rows_and_cross_source_identity(monkeypatch):
    monkeypatch.setenv("PROOFVAULT_OFFICIAL_AWARDS_URLS", NOTICE)
    notice = official_html("正式获奖结果")
    requests = []

    def handler(request):
        target = str(request.url)
        requests.append(target)
        if target == NOTICE:
            return httpx.Response(200, headers={"Content-Type": "text/html"}, content=notice)
        if target == "https://github.com/example/monitor":
            return httpx.Response(200, text=f"<title>{NAME}</title><main>示范科技大学开发的公开代码与安装说明。</main>")
        if target == "https://gitee.com/example/same-name":
            return httpx.Response(200, text=f"<title>{NAME}</title><main>同名系统由其他高校独立开发。</main>")
        if target == "https://www.bilibili.com/video/BV1Example":
            return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"},
                                  text=f'<title>{NAME}</title><main><a href="{NOTICE}">官方结果</a>团队路演及现场操作演示录像</main>')
        if target == "https://api.github.com/repos/example/monitor":
            return httpx.Response(200, json={"private": False, "stargazers_count": 32, "license": {"spdx_id": "MIT"}})
        if target.startswith("https://api.github.com/repos/example/monitor/commits"):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    with TestClient(create_app(outbound_transport=httpx.MockTransport(handler), enable_scheduler=False)) as client:
        response = client.post("/api/v1/workspace/diligence", json={"query": NAME})
        assert response.status_code == 200, response.text
        entry = response.json()
        report = entry["report"]
        assert report["awardStatus"] == "confirmed"
        assert report["awardTier"] == "特等奖"
        assert report["awardInstitution"] == "示范科技大学"
        assert report["researchCategory"] == "early"
        evidence = next(row for row in report["evidence"] if row["anchor"])
        assert evidence["anchor"] == "table=1&row=63"
        assert evidence["sha256"] == sha256(notice).hexdigest()
        assert client.get(f"/api/v1/research/snapshots/{evidence['sha256']}").content == notice
        assert client.get(f"/api/v1/workspace/projects/{entry['id']}").json()["report"] == report
        assert {row["kind"]: row["status"] for row in report["related"] if "gitee" not in row["url"]} == {
            "repository": "verified", "demo": "verified",
        }, report["related"]
        candidate = next(row for row in report["related"] if "gitee" in row["url"])
        assert candidate["status"] == "candidate"
        assert "学校、成员或双向链接尚无充分证明" in candidate["reason"]
        assert report["investorSignals"]["observation"] == "baseline"
        assert report["investorSignals"]["delta24h"] is None
        assert report["investorSignals"]["delta7d"] is None
        assert report["facts"]["stars"] == 32
        assert report["facts"]["licenseReview"] == "permissive"
        assert not any("gitee.com/api/v5/repos/example/same-name" in url for url in requests)


def test_cold_provisional_result_stays_explicit_and_never_appears_in_awards(monkeypatch):
    monkeypatch.setenv("PROOFVAULT_OFFICIAL_AWARDS_URLS", NOTICE)
    body = official_html("拟授奖公示")

    def handler(request):
        if str(request.url) == NOTICE:
            return httpx.Response(200, headers={"Content-Type": "text/html"}, content=body)
        return httpx.Response(404)

    with TestClient(create_app(outbound_transport=httpx.MockTransport(handler), enable_scheduler=False)) as client:
        response = client.post("/api/v1/workspace/diligence", json={"query": NAME})
        assert response.status_code == 200, response.text
        report = response.json()["report"]
        assert report["awardStatus"] == "provisional"
        assert report["awardTier"] == "特等奖"
        assert report["researchCategory"] == "unreviewed"
        assert report["investorSignals"]["evidenceCount"] == 1
        assert client.get("/api/v1/projects?section=awards").json()["total"] == 0


def test_watch_comparison_does_not_join_observations_from_different_repositories():
    initial = Observation(observed_at="2026-11-30T12:00:00Z", sha256="a",
                          observed_repository="github.com/team/initial", stars=20, license="MIT")
    latest = Observation(observed_at="2026-12-01T12:00:00Z", sha256="b",
                         observed_repository="github.com/team/replacement", stars=200, license="GPL-3.0-only")
    assert compare(latest, [initial]) == []
    assert compare(latest, [initial.model_copy(update={"observed_repository": latest.observed_repository})])

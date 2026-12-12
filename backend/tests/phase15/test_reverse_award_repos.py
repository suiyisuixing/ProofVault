import base64
from pathlib import PurePosixPath

import httpx

from app.config import Settings
from app.connectors.cn_sources.reverse_award_repos import (
    allowed_organizer_links, disclosure, discover_award_repositories, inspect_award_repository,
)
from app.fetching import open_fetcher


URL = "https://github.com/independent-lab/robot-bridge"
README = (
    "# Robot Bridge\n\n"
    "AdventureX 2026 机器人赛道二等奖。\n"
    "比赛回顾 https://www.adventure-x.cn/zh/\n"
    "机器人仓库包含控制器和可复现实验。\n"
)


def payload_for_repo(request, *, url=URL, readme=README, files=4, fork=False):
    path = request.url.path
    if path.endswith("/readme"):
        return httpx.Response(200, json={
            "encoding": "base64", "content": base64.b64encode(readme.encode()).decode(),
            "html_url": url + "/blob/main/README.md",
        })
    if "/git/trees/" in path:
        return httpx.Response(200, json={"tree": [
            {"path": f"core/module_{n}.py", "type": "blob", "size": 726, "mode": "100644"}
            for n in range(files)
        ] + [{"path": "vendor/bundle.min.js", "type": "blob", "size": 800_000}]})
    if path.endswith("/commits"):
        return httpx.Response(200, json=[{"commit": {"committer": {"date": "2025-07-31T01:22:00Z"}}}])
    return httpx.Response(200, json={
        "private": False, "fork": fork, "description": "", "default_branch": "main", "html_url": url,
        "license": {"spdx_id": "MIT"},
    })


def test_disclosure_requires_specific_placing_near_the_right_event():
    assert disclosure("AdventureX 2026 Robotics Track Second Prize")[0:2] == ("AdventureX", "Second Prize")
    assert disclosure("荣获AdventureX 2026 机器人赛道二等奖")[:2] == ("AdventureX", "二等奖")
    assert disclosure("天池大模型赛道 Top10") is None
    assert disclosure("AdventureX Grand Prize Pool") is None
    assert disclosure("我们在 ModelScope 下载了权重。\n\n期末运动会冠军。") is None
    assert disclosure("可复用配置如下\n\n```json\nAdventureX 一等奖\n```") is None


def test_readback_keeps_exact_markdown_with_public_tree_and_commit_evidence():
    with open_fetcher(Settings(), httpx.MockTransport(payload_for_repo)) as fetcher:
        row = inspect_award_repository(fetcher, URL)
    assert row is not None and row.url == URL and row.code_files == 4
    assert row.license_spdx == "MIT"
    assert row.documents[1].body == README.encode()
    assert row.disclosure_document is row.documents[1]
    assert row.official_urls == ("https://www.adventure-x.cn/zh/",)
    assert row.latest_commit_at.startswith("2025-07-31")
    assert all(doc.http_code == 200 for doc in row.documents)


def test_tutorial_resource_and_code_free_repositories_are_filtered():
    for url, files, fork in ((URL, 0, False), (URL, 4, True), (URL + "-leetcode", 4, False)):
        with open_fetcher(Settings(), httpx.MockTransport(
            lambda request: payload_for_repo(request, files=files, url=url, fork=fork),
        )) as fetcher:
            assert inspect_award_repository(fetcher, url) is None


def test_claims_and_malformed_links_do_not_create_an_official_award():
    assert allowed_organizer_links(
        "[https://tianchi.aliyun.com/competition/entrance/123] https://tianchi.aliyun.com.evil.example/award "
        "https://[bad-address",
    ) == ("https://tianchi.aliyun.com/competition/entrance/123",)


def test_metadata_redirect_leaving_the_repository_is_never_requested():
    seen = []

    def redirect(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://example.com/mirrored"})

    with open_fetcher(Settings(), httpx.MockTransport(redirect)) as fetcher:
        assert inspect_award_repository(fetcher, URL) is None
    assert seen == ["api.github.com"]


def test_dual_search_preserves_token_boundary_and_uses_gitee_public_fallback():
    seen = []
    gitee_url = "https://gitee.com/team/other-bridge"

    def receive(request):
        host, path = request.url.host, request.url.path
        seen.append((host, path))
        assert (request.headers.get("Authorization") is None) == (host != "api.github.com")
        if host == "api.github.com" and path == "/search/repositories":
            assert "in:description,readme" in request.url.params["q"]
            return httpx.Response(200, json={"items": [{"html_url": URL, "description": "AdventureX 一等奖"}]})
        if host == "gitee.com" and path == "/api/v5/search/repositories":
            return httpx.Response(404)
        if host == "so.gitee.com":
            return httpx.Response(200, json={"hits": {"hits": [
                {"fields": {"url": [gitee_url], "description": ["天池冠军"]}},
            ]}})
        return payload_for_repo(request, url=gitee_url if host == "gitee.com" else URL)

    with open_fetcher(Settings(), httpx.MockTransport(receive)) as fetcher:
        result = discover_award_repositories(fetcher, github_token="fixture", limit=2)
    assert {row.url for row in result.candidates} == {URL, gitee_url}
    assert result.diagnostics["github"]["succeeded"] == 8
    assert result.diagnostics["gitee"]["succeeded"] == 8
    assert ("gitee.com", "/api/v5/search/repositories") in seen
    assert any(host == "so.gitee.com" and "widget" in PurePosixPath(path).parts for host, path in seen)

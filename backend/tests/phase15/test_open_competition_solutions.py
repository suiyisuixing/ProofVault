from dataclasses import replace

import httpx

from app.config import Settings
from app.connectors.cn_sources.open_competition_solutions import (
    OPEN_COMPETITION_PAGES, OpenCompetitionPage, discover_open_competition_solutions,
)
from app.fetching import FetchError, open_fetcher


SHOWCASE = OPEN_COMPETITION_PAGES[1]
TIANCHI = OPEN_COMPETITION_PAGES[2]
PADDLE = OPEN_COMPETITION_PAGES[-1]
SHELL = '<html><title>天池技术圈</title><div id="app"></div><script src="/bundle.js"></script></html>'


def repo_response(request, files=None, *, private=False):
    segments = request.url.path.split("/")
    if "/git/trees/" in request.url.path:
        return httpx.Response(200, json={"tree": files if files is not None else [
            {"type": "blob", "path": "src/agent.py", "size": 4400},
        ]})
    return httpx.Response(200, json={
        "size": 42, "private": private, "full_name": "/".join(segments[-2:]), "default_branch": "main",
        "license": {"spdx_id": "Apache-2.0"},
    })


def test_showcase_keeps_raw_evidence_and_only_checks_repositories_inside_project_cards():
    html = b'''<header><a href="https://github.com/program/website">Website</a></header>
        <article><h3>Lab A</h3><a href="https://github.com/team/agent">GitHub</a></article>
        <article><h3>Lab A</h3><a href="https://github.com/team/agent">Duplicate</a></article>'''
    requests = []

    def request_fixture(request):
        requests.append(request.url.path)
        if request.url.host == "hackathon.xiao-x-bao.com.cn":
            return httpx.Response(200, content=html, headers={"Content-Type": "text/html; charset=utf-8"})
        return repo_response(request)

    with open_fetcher(Settings(), httpx.MockTransport(request_fixture)) as fetcher:
        rows = discover_open_competition_solutions(fetcher, pages=(SHOWCASE,))
    assert len(rows) == 1
    row = rows[0]
    assert (row.title, row.rank, row.venue, row.license) == ("Lab A", "", "魔搭社区", "Apache-2.0")
    assert row.repository_url == row.solution_url == "https://github.com/team/agent"
    assert row.source.body == html
    assert row.repository.url == "https://api.github.com/repos/team/agent"
    assert row.implementation is not None
    assert b"src/agent.py" in row.implementation.body
    assert requests == ["/showcase", "/repos/team/agent", "/repos/team/agent/git/trees/main"]


def test_tianchi_uses_renderer_only_for_empty_shell_and_does_not_interpret_prediction_as_award():
    article = '''<title>世界杯冠军预测挑战赛 · 提交方案_天池技术圈</title>
        <article><a href="https://github.com/unrelated/reply">GitHub 评论区链接</a></article>
        <div class="forum-detail-body"><p>比赛参赛方案，包含可运行的 Agent 和真实模型代码。以下是参赛实现原仓。</p>
        <p>GitHub 仓库 <a href="https://github.com/team/agent">源码仓库</a></p></div>'''.encode()
    rendered, initial = [], []

    def render(document):
        rendered.append(document)
        return replace(document, body=article)

    def request_fixture(request):
        if request.url.host == "tianchi.aliyun.com":
            content = SHELL.encode() if len(initial) == 0 else article
            return httpx.Response(200, content=content, headers={"Content-Type": "text/html; charset=utf-8"})
        return repo_response(request)

    with open_fetcher(Settings(), httpx.MockTransport(request_fixture)) as fetcher:
        rows = discover_open_competition_solutions(fetcher, pages=(TIANCHI,), render=render, on_document=initial.append)
        rerun = discover_open_competition_solutions(fetcher, pages=(TIANCHI,), render=render)
    assert len(rendered) == 1
    assert [document.body for document in initial] == [SHELL.encode(), article]
    assert len(rows) == len(rerun) == 1
    assert rows[0].source.body == article
    assert rows[0].repository_url == "https://github.com/team/agent"
    assert rows[0].rank == ""


def test_unavailable_renderer_and_redirect_outside_venue_fail_independently():
    seen = []

    def request_fixture(request):
        seen.append(request.url.host)
        if request.url.host == "tianchi.aliyun.com":
            return httpx.Response(200, text=SHELL, headers={"Content-Type": "text/html; charset=utf-8"})
        return httpx.Response(302, headers={"Location": "https://unrelated.net/showcase"})

    def render(_):
        raise FetchError("Crawl4AI 尚未初始化")

    with open_fetcher(Settings(), httpx.MockTransport(request_fixture)) as fetcher:
        assert not discover_open_competition_solutions(fetcher, pages=(SHOWCASE, TIANCHI), render=render)
    assert set(seen) == {"hackathon.xiao-x-bao.com.cn", "tianchi.aliyun.com"}


def test_paddle_prioritizes_explicit_rank_and_preserves_exact_contributed_pr_evidence():
    markdown = ('## 1. 乒乓球时序动作定位大赛\n'
                '- [冠军模型TCANet++](https://github.com/PaddlePaddle/PaddleVideo/pull/437)\n'
                '- [比赛基线](https://github.com/PaddlePaddle/PaddleVideo)\n').encode()

    def request_fixture(request):
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, content=markdown, headers={"Content-Type": "text/plain; charset=utf-8"})
        if request.url.path.endswith("/pulls/437/files"):
            return httpx.Response(200, json=[{"filename": "paddlevideo/model/tca.py", "status": "added", "changes": 34}])
        return repo_response(request)

    with open_fetcher(Settings(), httpx.MockTransport(request_fixture)) as fetcher:
        rows = discover_open_competition_solutions(fetcher, pages=(PADDLE,))
    assert len(rows) == 1
    row = rows[0]
    assert row.rank == "冠军模型"
    assert row.event == "乒乓球时序动作定位大赛"
    assert row.solution_url.endswith("/pull/437")
    assert row.implementation.url.endswith("/pulls/437/files?per_page=100")
    assert row.source.body == markdown


def test_private_or_documentation_only_repository_never_passes_as_implementation():
    page = OpenCompetitionPage("https://hackathon.xiao-x-bao.com.cn/showcase", "魔搭社区")
    html = (b'<article><h3>Team 1</h3><a href="https://github.com/team/private">GitHub</a></article>'
            b'<article><h3>Team 2</h3><a href="https://github.com/team/docs">GitHub</a></article>')

    def request_fixture(request):
        if request.url.host == "hackathon.xiao-x-bao.com.cn":
            return httpx.Response(200, content=html, headers={"Content-Type": "text/html"})
        return repo_response(request, private=request.url.path.endswith("/private"), files=[
            {"type": "blob", "path": "docs/tutorial.py", "size": 2300},
            {"type": "blob", "path": "README.md", "size": 17000},
            {"type": "blob", "path": "src/__init__.py", "size": 10},
        ])

    with open_fetcher(Settings(), httpx.MockTransport(request_fixture)) as fetcher:
        assert not discover_open_competition_solutions(fetcher, pages=(page,))

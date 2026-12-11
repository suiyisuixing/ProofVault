from __future__ import annotations

import base64
from hashlib import sha256

import httpx
import pytest

from app.analytics import due_diligence as dd
from app.analytics.diligence_repository import tree_signals
from app.config import Settings
from app.fetching import FetchError
from app.provenance_gate import iso_utc


@pytest.fixture(autouse=True)
def skip_unrelated_public_search(monkeypatch):
    monkeypatch.setattr(dd, "public_related", lambda *args: None)


def test_repository_signals_and_public_team_are_snapshotted(repository):
    observed = iso_utc(repository.clock())
    readme = b"# Vault worker\n[Pricing](https://vault-worker.dev/pricing)\n[Contact](mailto:team@vault-worker.dev)"
    head = "3" * 40
    tree_sha = "4" * 40
    base = "/repos/seed/vault-worker"
    meta = {"name": "vault-worker", "html_url": "https://github.com/seed/vault-worker", "private": False,
            "default_branch": "main", "stargazers_count": 11, "description": "A test-indexing worker",
            "homepage": "https://vault-worker.dev", "license": {"spdx_id": "AGPL-3.0-only"}}
    folder = ["app/engine/core.py", "app/engine/io.py", "app/engine/store.py", "app/engine/reader.py",
              "tests/test_app.py", ".github/workflows/ci.yml", "pyproject.toml", "Dockerfile"]
    files = {
        base: meta,
        base + "/commits": [{"sha": head, "commit": {"tree": {"sha": tree_sha}, "committer": {"date": observed}}}],
        base + "/releases": [{"tag_name": "v0.2.0", "published_at": observed, "prerelease": True}],
        base + "/contributors": [{"login": "seed", "contributions": 3}, {"login": "labs", "contributions": 1}],
        base + "/git/trees/" + tree_sha: {"tree": [{"type": "blob", "path": path} for path in folder], "truncated": False},
        base + "/readme": {"encoding": "base64", "content": base64.b64encode(readme).decode()},
        base + "/contents/pyproject.toml": {
            "encoding": "base64", "content": base64.b64encode(b'[project]\ndependencies=["httpx"]\n').decode(),
        },
        "/users/seed": {"login": "seed", "name": "Seed Team", "company": "Example Research Lab",
                        "blog": "vault-worker.dev", "email": "team@vault-worker.dev", "twitter_username": "seedworker"},
        "/users/seed/repos": [{
            "html_url": "https://github.com/seed/vault-tools", "private": False, "fork": False,
            "name": "vault-tools",
        }],
        "/users/labs": {"login": "labs", "name": "Labs"},
    }

    def handler(request):
        if request.url.path in files:
            return httpx.Response(200, json=files[request.url.path])
        return httpx.Response(404)

    report = dd.run_due_diligence("https://github.com/seed/vault-worker", repository=repository,
                                  settings=Settings(), transport=httpx.MockTransport(handler))
    assert report.kind == "repository" and report.shape == "底层引擎/系统工程"
    assert report.facts.stars == 11 and report.facts.commits_30d == 1
    assert report.facts.latest_release == "v0.2.0" and report.facts.license_review == "copyleft"
    assert report.facts.latest_release_kind == "prerelease"
    assert any(signal.value == "v0.2.0 · 预发布" for signal in report.signals)
    assert report.facts.readme_sha256 == sha256(readme).hexdigest()
    assert {"定价页", "公开联系入口", "项目公开主页 vault-worker.dev"} <= set(report.facts.readme_signals)
    assert report.team[0].name == "Seed Team" and report.team[0].affiliation == "Example Research Lab"
    assert len(report.team[0].representative_repositories) == 1 and len(report.team[0].public_links) == 3
    assert report.team[1].role == "公开提交贡献者"
    assert report.team[2].public_links[0].url == "mailto:team@vault-worker.dev"
    assert "头部贡献者样本占比" in {s.label for s in report.signals}
    evidence = {item.sha256 for item in report.evidence}
    assert all(set(signal.evidence) <= evidence for signal in report.signals)
    assert all(sha256(repository.snapshots.read_blob(key)).hexdigest() == key for key in evidence)
    assert "私人尽调笔记" not in dd.render_memo(report)
    assert "私人尽调笔记" in dd.render_memo(report, notes="私人验证字段")


def test_document_only_or_thin_shapes_require_complete_specific_inputs():
    assert tree_signals(["README.md"], True, set(), "proof", [])[0] == "纯文档/资料列表"
    assert tree_signals(["README.md"], False, set(), "proof", [])[0] == "工程形态待核实"
    assert tree_signals(["src/App.tsx"], True, {"openai"}, "proof", ["manifest"])[0] == "早期原型/薄封装 Demo"
    assert tree_signals(["src/App.tsx"], True, set(), "proof", ["manifest"])[0] == "工程形态待核实"


def test_paper_author_affiliation_and_version_are_frozen(repository):
    atom = b"""
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
    <entry><id>http://arxiv.org/abs/2601.10123v2</id><title>Time Series Vault</title>
    <summary>Research substantiates the time-series method.</summary>
    <published>2026-01-01T01:01:00Z</published>
    <author><name>A. Lee</name><arxiv:affiliation>Example University</arxiv:affiliation></author>
    <arxiv:comment>Code https://github.com/seed/vault-worker</arxiv:comment>
    </entry></feed>"""
    report = dd.run_due_diligence("https://arxiv.org/pdf/2601.10123v2", repository=repository,
                                  settings=Settings(), transport=httpx.MockTransport(lambda request: httpx.Response(200, content=atom)))
    assert report.title == "Time Series Vault" and report.kind == "paper" and report.url.endswith("v2")
    assert report.team[0].affiliation == "Example University"
    assert report.related[0].status == "candidate"
    assert repository.snapshots.read_blob(report.team[0].evidence_sha256) == atom


def test_gitee_public_page_when_api_unavailable(repository):
    html = b'<html><head><title>Gitee project</title></head><body><article class="markdown-body">A verifiable file parser engine and useful details.</article><a href="/seed/app/blob/main/engine/io.py">io.py</a></body></html>'
    def handler(request):
        if request.url.path == "/seed/app":
            return httpx.Response(200, content=html, headers={"Content-Type": "text/html"})
        return httpx.Response(403)
    report = dd.run_due_diligence("https://gitee.com/seed/app", repository=repository, settings=Settings(),
                                  transport=httpx.MockTransport(handler))
    assert report.kind == "repository" and report.shape == "工程形态待核实"
    assert report.facts.stars is None and report.facts.releases is None
    assert report.signals[1].value.endswith("目录样本")


def test_unsupported_url_is_rejected_and_api_failure_is_bounded(repository):
    with pytest.raises(ValueError, match="仅支持"):
        dd.run_due_diligence("https://www.gov.cn/x", repository=repository, settings=Settings())
    transport = httpx.MockTransport(lambda request: httpx.Response(403))
    with pytest.raises(FetchError):
        dd.run_due_diligence("https://github.com/seed/app", repository=repository, settings=Settings(), transport=transport)


@pytest.mark.parametrize("repo_path", ["seed/app", "outsider/different-repo"])
def test_gitee_repository_markdown_checks_exact_identity(repository, repo_path):
    readme = b"# Web toolkit\r\n[Pricing](https://vault-worker.dev/pricing)\r\n"
    header = (
        f"# App\r\n\r\n**Repository Path**: {repo_path}\r\n\r\n## Basic Information\r\n"
        "- **Project Name**: App\r\n- **License**: MIT\r\n- **Homepage**: https://vault-worker.dev\r\n"
        "## Statistics\r\n- **Stars**: 1,234\r\n- **Last Updated**: 2026-12-10\r\n## README\r\n\r\n"
    ).encode()
    payload = header + readme

    def handler(request):
        if request.url.path == "/seed/app":
            return httpx.Response(200, content=payload, headers={"Content-Type": "text/plain; charset=utf-8"})
        return httpx.Response(403)

    def scan():
        return dd.run_due_diligence("https://gitee.com/seed/app", repository=repository, settings=Settings(),
                                    transport=httpx.MockTransport(handler))

    if repo_path != "seed/app":
        with pytest.raises(FetchError, match="核验公开仓库身份"):
            scan()
        return
    report = scan()
    assert report.facts.stars == 1234 and report.facts.license == "MIT"
    assert report.facts.latest_commit_at == "" and report.facts.commits_30d is None
    assert repository.snapshots.read_blob(report.evidence[0].sha256) == payload
    assert repository.snapshots.read_blob(report.facts.readme_sha256) == readme
    assert "定价页" in report.facts.readme_signals

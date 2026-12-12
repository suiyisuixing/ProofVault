from csv import DictReader
from io import StringIO
import json

import httpx
import pytest


PAGE = "https://docs.python.org/fixture/project-page"
PROJECT = "https://github.com/fixture/owned-app"
DEPENDENCY = "https://github.com/dependencies/toolkit"
API = "/api/v1/"
SNIPPETS = {
    PROJECT: f'<p>项目官方仓库 <a href="{PROJECT}">应用源码</a> · 7 Stars</p>',
    DEPENDENCY: f'<p>第三方依赖库 <a href="{DEPENDENCY}">依赖源码</a> · 4,321 Stars</p>',
}


@pytest.mark.parametrize("order", [(DEPENDENCY, PROJECT), (PROJECT, DEPENDENCY)])
@pytest.mark.parametrize("backlink", [True, False])
def test_manual_import_uses_scope_and_corroboration_in_both_orders(mock_client, order, backlink):
    def handle(request):
        url = str(request.url)
        if url == PAGE:
            heading = "<html><title>归属测试</title><article><h1>数据处理应用</h1>"
            return httpx.Response(200, html=heading + "".join(SNIPPETS[key] for key in order) + "</article></html>")
        if url in order:
            return httpx.Response(200, text="Public repository fixture with a source overview.")
        if request.url.host == "api.github.com":
            if "/commits" in request.url.path:
                return httpx.Response(200, json=[])
            repo = DEPENDENCY if request.url.path.endswith("/dependencies/toolkit") else PROJECT
            return httpx.Response(200, json={
                "html_url": repo, "private": False, "homepage": PAGE if backlink else "",
                "stargazers_count": 4321 if repo == DEPENDENCY else 7,
            })
        raise AssertionError(f"Unexpected fixture request to {request.url.host}")

    with mock_client(handle) as client:
        result = client.post(API + "projects/manual", json={"url": PAGE})
        assert result.status_code == 200, result.text
        record = result.json()
        expected = PROJECT if backlink else ""
        assert record["github"]["url"] == expected
        assert record["verifiedRepositoryUrl"] == expected
        assert record["github"]["stars"] == (7 if backlink else 0)
        candidates = {candidate["url"]: candidate for candidate in record["repositoryCandidates"]}
        assert candidates[DEPENDENCY]["role"] == "dependency"
        assert candidates[DEPENDENCY]["status"] == "not_checked"
        assert candidates[PROJECT]["status"] == ("matched" if backlink else "insufficient")
        assert "项目官方仓库" in candidates[PROJECT]["quote"]
        saved = client.get(API + "projects/" + record["id"]).json()
        assert saved["repositoryCandidates"] == record["repositoryCandidates"]
        outputs = {}
        for kind in ("csv", "markdown", "json"):
            export = client.post(API + "export", json={"format": kind, "projectIds": [record["id"]]})
            assert export.status_code == 200, export.text
            outputs[kind] = export.json()["content"]
        export_rows = list(DictReader(StringIO(outputs["csv"].lstrip("\ufeff"))))
        assert export_rows and all(row["已确认归属的公开仓库"] == expected for row in export_rows)
        assert {row["Stars"] for row in export_rows} == ({"7"} if backlink else {""})
        title = next(line for line in outputs["markdown"].splitlines() if line.startswith("## "))
        assert (PROJECT in title) is backlink
        assert DEPENDENCY not in title
        assert json.loads(outputs["json"])[0]["repositoryCandidates"] == record["repositoryCandidates"]


def test_linked_dependency_alone_is_never_project_telemetry(mock_client):
    def handle(request):
        if str(request.url) == PAGE:
            return httpx.Response(200, html="<article><h1>工具集合</h1>" + SNIPPETS[DEPENDENCY] + "</article>")
        raise AssertionError("A dependency link should not trigger a repository telemetry request.")

    with mock_client(handle) as client:
        record = client.post(API + "projects/manual", json={"url": PAGE}).json()
        assert not record["github"]["hasRepo"]
        assert not record["verifiedRepositoryUrl"]
        assert record["repositoryCandidates"][0]["role"] == "dependency"


def test_old_manual_dependency_loses_project_stats_but_keeps_its_candidate(repository):
    from datetime import UTC, datetime

    from app.analytics.project_trust import project_trust
    from app.provenance_gate import SnapshotStore
    from app.schemas import GithubTelemetry, IntelligenceRecord, SourceEvidence

    stamp = "2025-01-02T03:00:00Z"
    quotes = {PAGE: "An application mentions tooling as a third-party dependency.", DEPENDENCY: stamp}
    sources = []
    for url, quote in quotes.items():
        source = SourceEvidence(title="Public fixture", url=url, domain=httpx.URL(url).host,
                                quote=quote, snapshot_path=SnapshotStore.path_for(url),
                                http_code=200, status="公开样本", fetched_at=stamp)
        sources.append(source)
    historical = IntelligenceRecord(id="manual-old", name="Manual project", region="global", topic="Software",
                                    github=GithubTelemetry(has_repo=True, url=DEPENDENCY, stars=4321,
                                                           last_commit_iso=stamp),
                                    sources=sources)
    for source in sources:
        repository.snapshots.save_snapshot(source.url, quotes[source.url])
    result = project_trust(historical, repository.snapshots, now=datetime(2026, 12, 12, 6, tzinfo=UTC))
    assert result.repository_candidates[0].origin == "legacy"
    assert result.repository_candidates[0].url == DEPENDENCY
    assert result.latest_activity_at == "" and result.latest_commit_at == ""
    assert not result.github.has_repo and not result.verified_repository_url
    assert historical.github.stars == 4321 and historical.sources == sources

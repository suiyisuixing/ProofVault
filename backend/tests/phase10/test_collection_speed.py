from threading import Barrier, get_ident
from types import SimpleNamespace

import httpx

from app.config import Settings
from app.connectors.common import RequestPacer
from app.connectors.global_sources.github_connector import RepositoryPageCache, discover_github, search_repo_details
from app.fetching import open_fetcher
from app.orchestrator import collection
from app.schemas import CollectJobCreate, IntelligenceRecord


def test_github_search_proof_reuses_counts_and_one_cached_source_page():
    url = "https://github.com/encode/fixture"
    pushed_at = "2026-12-10T01:02:03Z"
    calls = []

    def network(request):
        calls.append(request.url.path)
        if request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items": [{
                "html_url": url, "full_name": "encode/fixture", "description": "Verified Python project.",
                "stargazers_count": 1200, "forks_count": 355, "open_issues_count": 12,
                "language": "Python", "license": {"spdx_id": "MIT"}, "pushed_at": pushed_at,
            }]})
        assert str(request.url) == url
        return httpx.Response(200, html=(
            '<main><article class="markdown-body"><h1>Fixture</h1><p>Verified Python project.</p></article></main>'
        ))

    with open_fetcher(Settings(), httpx.MockTransport(network)) as fetcher:
        [candidate] = discover_github(fetcher, "fixture", 1, "", radar=False)
        pages = RepositoryPageCache()
        first = pages.read(fetcher, url)
        assert pages.read(fetcher, url) is first
        repo = search_repo_details(candidate, first)
    assert calls == ["/search/repositories", "/encode/fixture"]
    assert repo.telemetry.stars == 1200 and repo.telemetry.stack == ["Python"]
    assert repo.telemetry.last_commit_iso == ""
    assert 'pushed_at' in candidate.support.text
    assert {entry.source.url for entry in repo.evidence} == {first.url, candidate.support.source.url}


def test_model_refinement_fans_out_six_then_persists_on_coordinator_in_order(monkeypatch):
    barrier = Barrier(6)
    coordinator = get_ident()
    persisted = []

    def refine(record, *args, **kwargs):
        assert get_ident() != coordinator
        barrier.wait(timeout=3)
        return record

    def merge_project(record, *, run, **kwargs):
        assert get_ident() == coordinator and run.project_id == record.id
        persisted.append(record.id)
        return record, True

    monkeypatch.setattr(collection, "refine_record", refine)
    runner = collection.CollectionRunner(SimpleNamespace(snapshots=None, merge_project=merge_project), None)
    recorder = SimpleNamespace(with_project=lambda audit: audit)
    rows = [(IntelligenceRecord(id=str(i), name=str(i), region="cn", topic="test", sources=[]), {})
            for i in range(7)]
    job = CollectJobCreate(mode="radar", region="cn", max_items=6)
    added = []
    runner.persist(rows, added, set(), job, Settings(), recorder, separate_section=True)
    assert added == persisted == [str(i) for i in range(6)]


def test_first_origin_request_does_not_wait_and_busy_origin_does_not_block_other_hosts(monkeypatch):
    waits = []
    monkeypatch.setattr("app.connectors.common.monotonic", lambda: 10)
    monkeypatch.setattr("app.connectors.common.sleep", waits.append)
    pacer = RequestPacer(3)
    pacer.wait("https://export.arxiv.org/api/query")
    pacer.wait("https://cn.bing.com/search")
    assert not waits
    pacer.wait("https://export.arxiv.org/api/query?limit=15")
    assert waits == [3]

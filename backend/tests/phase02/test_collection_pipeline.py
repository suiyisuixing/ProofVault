import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.provenance_gate import SnapshotStore, iso_utc
from app.connectors.common import Candidate
from app.orchestrator import collection
from app.schemas import CurationPatch, GithubTelemetry, IntelligenceRecord, MetricItem, SourceEvidence
from test_connectors import COMMIT, REPO, github_metadata, mock_github, notice_bytes

API = "/api/v1"
PAPER = "https://www.tiaozhanbei.net/fixture-notice.pdf"
DEVPOST = "https://devpost.com/software/fixture"
DOCS = "https://docs.python.org/phase02-evidence"
GALLERY = """
<article><a href="/software/fixture"><h3>Fixture</h3></a>
<span class="winner-badge">Winner</span></article>
"""
ARTICLE = """
<html><head><title>Fixture</title></head>
<main><h1>Fixture</h1><p>Fixture makes source evidence auditable by storing original documents.</p></main></html>
"""


def offline_sources(request):
    host, path = request.url.host, request.url.path
    if host == "api.github.com":
        if path == "/search/repositories":
            return httpx.Response(200, json={"items": [github_metadata()]})
        return mock_github(request)
    if host == "github.com":
        if path == "/trending":
            return httpx.Response(200, html='<article><h2><a href="/encode/fixture">encode/fixture</a></h2></article>')
        return httpx.Response(200, html=ARTICLE.replace(
            "</main>", '<article class="markdown-body"><p>F1: 94.2%.</p></article>'
            f'<div id="latest-commit"><relative-time datetime="{COMMIT}"></relative-time></div></main>',
        ))
    if host == "hn.algolia.com":
        return httpx.Response(200, json={"hits": [{"title": "Fixture", "url": REPO, "points": 20, "num_comments": 5}]})
    if host == "devpost.com":
        if path == "/software/search":
            return httpx.Response(200, html=GALLERY)
        return httpx.Response(200, html=ARTICLE.replace(
            "</main>", f'<a href="{REPO}">Source repository</a><aside id="app-prizes">Grand Prize Winner</aside></main>',
        ))
    if host == "docs.python.org":
        return httpx.Response(200, html=ARTICLE)
    return httpx.Response(503)


def events_for(client, job):
    stream = client.get(f"{API}/collect/jobs/{job['jobId']}/stream")
    assert stream.status_code == 200 and stream.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
    assert [event["step"] for event in events] == [1, 2, 3, 4, 4]
    assert [event["stage"] for event in events] == [
        "discover", "extract", "github_telemetry", "verify_persist", "verify_persist",
    ]
    assert all(event["totalSteps"] == 4 and event["jobId"] == job["jobId"] for event in events)
    assert [event["status"] for event in events[:-1]] == ["running"] * 4
    assert all(len(event["addedIds"]) == event["addedCount"] for event in events)
    return events


def collect(client, mode, region, query, max_items=2):
    response = client.post(f"{API}/collect/jobs", json={
        "mode": mode, "region": region, "query": query, "maxItems": max_items,
    })
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "running"
    return events_for(client, response.json())[-1]


@pytest.mark.parametrize(("mode", "query"), [
    ("radar", ""), ("topic", "fixture"), ("target", "Fixture"),
])
def test_global_modes_store_github_and_devpost_with_grounded_metrics(mock_client, mode, query):
    with mock_client(offline_sources) as client:
        final = collect(client, mode, "global", query)
        assert final["status"] == "done" and final["addedCount"] == 1
        [record] = client.get(f"{API}/projects", params={"region": "global"}).json()["items"]
        assert record["id"] == final["addedIds"][0]
        assert record["github"]["url"] == REPO and record["github"]["lastCommitIso"]
        assert {DEVPOST, REPO} <= {source["url"] for source in record["sources"]}
        assert any(metric["label"] == "F1" and metric["value"] == "94.2%" for metric in record["metrics"])
        assert record["award"]["tier"]
        if query:
            assert any(source["domain"] == "hn.algolia.com" for source in record["sources"])


def test_target_url_is_fetched_first_and_reverse_search_merges_sources(mock_client):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return offline_sources(req)

    with mock_client(handler) as client:
        first = collect(client, "target", "global", DOCS, max_items=1)
        project_id = first["addedIds"][0]
        assert calls[0] == DOCS
        assert any(path.startswith("https://devpost.com/software/search?") for path in calls[1:])
        assert client.patch(f"{API}/projects/{project_id}/curation", json={
            "bookmarked": True, "notes": "保留人工复核", "rating": 5, "tags": ["复核"],
        }).status_code == 200
        second = collect(client, "target", "global", DOCS, max_items=1)
        assert second["status"] == "done" and second["addedCount"] == 0
        [record] = client.get(f"{API}/projects").json()["items"]
        assert record["id"] == project_id and record["curation"]["notes"] == "保留人工复核"
        assert record["curation"]["bookmarked"] and record["curation"]["tags"] == ["复核"]
        urls = [source["url"] for source in record["sources"]]
        assert {DOCS, DEVPOST, REPO} <= set(urls) and len(urls) == len(set(urls))


def test_all_runs_both_regions_pdf_anchor_and_max_items(mock_client, data_dir):
    pdf = notice_bytes()

    def handler(request):
        if request.url.host == "cn.bing.com":
            rss = f'<rss><channel><item><title>挑战杯获奖名单</title><link>{PAPER}</link></item></channel></rss>'
            return httpx.Response(200, content=rss, headers={"content-type": "application/rss+xml"})
        if request.url.host == "www.tiaozhanbei.net":
            return httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"})
        return offline_sources(request)

    with mock_client(handler) as client:
        final = collect(client, "topic", "all", "证据引擎", max_items=2)
        assert final["status"] == "done" and final["addedCount"] == 2
        response = client.get(f"{API}/projects").json()
        assert response["counts"] == {"all": 2, "cn": 1, "global": 1}
        cn = next(row for row in response["items"] if row["region"] == "cn")
        [source] = cn["sources"]
        assert source["url"] == PAPER + "#page=2" and cn["award"]["tier"] == "全国一等奖"
        assert "全国一等奖" in (data_dir / source["snapshotPath"]).read_text()
        assert cn["github"]["url"] == ""
        repeat = collect(client, "topic", "all", "证据引擎", max_items=1)
        assert repeat["status"] == "done" and repeat["addedCount"] == 0


def test_disabled_scope_and_unverified_target_return_failure(mock_client):
    def no_calls(request):
        pytest.fail("disabled/invalid target made an outbound request")

    with mock_client(no_calls) as client:
        client.put(f"{API}/settings", json={"enableGlobalSources": False})
        final = collect(client, "radar", "global", "")
        assert final["status"] == "failed" and "关闭" in final["message"]
        final = collect(client, "target", "cn", "http://127.0.0.1:18765/")
        assert final["status"] == "failed" and final["addedIds"] == []
        assert client.get(f"{API}/projects").json()["total"] == 0


def test_schedule_run_now_uses_real_pipeline_and_keeps_contract(mock_client):
    with mock_client(offline_sources) as client:
        response = client.post(f"{API}/schedules", json={
            "name": "夜间核验", "region": "global", "topics": ["Fixture"], "cronExpr": "30 8 * * *",
        })
        rule = response.json()
        accepted = client.post(f"{API}/schedules/{rule['id']}/run-now")
        assert accepted.status_code == 202 and set(accepted.json()) == {"jobId"}
        final = events_for(client, accepted.json())[-1]
        assert final["status"] == "done"
        assert client.get(f"{API}/schedules").json()["items"][0]["lastRunAt"]


def test_legacy_schedule_all_topics_does_not_search_for_the_ui_label(mock_client):
    with mock_client(offline_sources) as client:
        for topics, expected in [(["全部课题"], ""), (["全部课题", "Fixture"], "Fixture"), ([], "")]:
            rule = client.post(f"{API}/schedules", json={
                "name": "例行采集", "region": "global", "topics": topics, "cronExpr": "30 8 * * *",
            }).json()
            job_id = client.post(f"{API}/schedules/{rule['id']}/run-now").json()["jobId"]
            jobs = client.get(f"{API}/collect/jobs").json()["items"]
            assert next(job["query"] for job in jobs if job["jobId"] == job_id) == expected


def make_source(url, quote, time):
    return SourceEvidence(
        title="Fixture", domain=httpx.URL(url).host, url=url, http_code=200,
        status="200 OK · 本地快照已存", fetched_at=iso_utc(time), quote=quote, snapshot_path=SnapshotStore.path_for(url),
    )


def draft(project_id, name, sources, github=None, metrics=()):
    return IntelligenceRecord(
        id=project_id, name=name, topic="证据", region="global", sources=sources,
        github=github or GithubTelemetry(), metrics=list(metrics),
    )


def test_db_merge_rekeys_metrics_keeps_prior_versions_and_measures_star_delta(repository):
    now = datetime.now(UTC)
    metadata = "https://api.github.com/repos/encode/fixture"
    previous_quote = '{"full_name":"encode/fixture","stargazers_count": 50}'
    next_quote = '{"full_name":"encode/fixture","stargazers_count": 53}'
    old_original = "Fixture reports the original evaluation F1: 90.2% on the held-out set."
    new_original = "Fixture reports a new evaluation F1: 91.2% on a different held-out set."
    article_url = "https://docs.python.org/fixture-details"
    first_sources = [
        make_source(DOCS, old_original, now - timedelta(days=4)),
        make_source(metadata, previous_quote, now - timedelta(days=4)),
    ]
    first = draft("old-id", "Fixture", first_sources,
                  GithubTelemetry(url=REPO, repo="encode/fixture", stars=50),
                  [MetricItem(label="F1", value="90.2%", refIdx=0)])
    old, inserted = repository.merge_project(first, captures={item.url: item.quote for item in first_sources})
    assert inserted
    repository.patch_curation(old.id, CurationPatch(notes="careful review", bookmarked=True))
    next_sources = [
        make_source(article_url, "Fixture supplementary reference records accuracy: 99.1%.", now),
        make_source(DOCS, new_original, now),
        make_source(metadata, next_quote, now),
    ]
    updated, inserted = repository.merge_project(draft(
        "new-id", "Fixture update", next_sources, GithubTelemetry(url=REPO, repo="encode/fixture", stars=53),
        [MetricItem(label="accuracy", value="99.1%", refIdx=0), MetricItem(label="F1", value="91.2%", refIdx=1)],
    ), captures={item.url: item.quote for item in next_sources})
    assert not inserted and updated.id == old.id and updated.created_at == old.created_at
    assert updated.curation.bookmarked and updated.curation.notes == "careful review"
    assert updated.github.stars == 53 and updated.github.stars_delta.startswith("+3 / 4")
    assert len(updated.sources) == 3 and len(updated.metrics) == 2
    assert [(item.value, updated.sources[item.ref_idx].url) for item in updated.metrics] == [
        ("90.2%", DOCS), ("99.1%", article_url),
    ]
    assert repository.snapshots.read_captures(DOCS) == [old_original, new_original]


def test_database_merges_concurrent_normalized_names_and_keeps_distinct_repos(repository):
    def add(index):
        url = f"https://docs.python.org/fixture-{index}"
        quote = f"The evidence for this fixture project comes from supporting source number {index}."
        row = draft(str(index), "Ｆｉｘｔｕｒｅ" if index == 0 else "fixture", [make_source(url, quote, datetime.now(UTC))])
        return repository.merge_project(row, captures={url: quote})

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(add, range(5)))
    assert sum(inserted for _, inserted in results) == 1
    [matched] = repository.list_projects().items
    assert len(matched.sources) == 5
    for number in range(2):
        repo_url = f"https://github.com/awesome-lab-{number}/fixture"
        proof = make_source(repo_url, "Verified repository owns this uniquely identifiable project.", datetime.now(UTC))
        repository.merge_project(
            draft(f"repo-{number}", "Fixture", [proof], GithubTelemetry(url=repo_url)),
            captures={repo_url: proof.quote},
        )
    records = repository.list_projects().items
    assert len(records) == 2 and records[0].github.url != records[1].github.url


def test_target_rejects_a_paper_that_only_mentions_a_homonym_in_the_abstract(mock_client):
    import html
    url = "https://arxiv.org/abs/2603.00001"
    atom = f'''
    <feed xmlns="http://www.w3.org/2005/Atom">
        <entry><id>{html.escape(url)}</id><title>Vessel surface chemistry</title>
        <summary>The liquid was mixed in a fixture flask at room temperature.</summary></entry>
    </feed>
    '''

    def handler(request):
        if request.url.host == "export.arxiv.org":
            return httpx.Response(200, content=atom, headers={"content-type": "application/atom+xml"})
        if request.url.host == "arxiv.org":
            return httpx.Response(200, html="<main><h1>Vessel surface chemistry</h1><p>The liquid was mixed in a fixture flask at room temperature.</p></main>")
        return offline_sources(request)

    with mock_client(handler) as client:
        final = collect(client, "target", "global", REPO, max_items=1)
        assert final["status"] == "done"
        record = client.get(f"{API}/projects/{final['addedIds'][0]}").json()
        assert {source["domain"] for source in record["sources"]}.isdisjoint({"arxiv.org", "export.arxiv.org"})


def test_target_includes_english_release_and_excludes_similarly_named_repositories(mock_client, monkeypatch):
    release, other = DOCS + "/notes", DOCS + "/toolkit"
    monkeypatch.setattr(collection, "discover", lambda *args, **kwargs: [
        ("global", Candidate(release)), ("global", Candidate(other)),
    ])

    def handler(request):
        if str(request.url) == release:
            return httpx.Response(200, html="<h1>Fixture release notes</h1><p>This release adds a new parser.</p>")
        if str(request.url) == other:
            return httpx.Response(200, html="<h1>Parser toolkit</h1><p>Source lives at encode/fixture-tools.</p>")
        return offline_sources(request)

    with mock_client(handler) as client:
        result = collect(client, "target", "global", REPO, max_items=1)
        project = client.get(f"{API}/projects/{result['addedIds'][0]}").json()
        urls = {source["url"] for source in project["sources"]}
        assert release in urls
        assert other not in urls


def test_duplicate_metric_from_a_second_source_keeps_one_ref_and_both_sources(repository):
    now = datetime.now(UTC)
    a = make_source(DOCS, "Fixture measures F1: 93.1% on the verification set.", now)
    b = make_source(DEVPOST, "The public replay records the same F1: 93.1% on the verification set.", now)
    metric = MetricItem(label="F1", value="93.1%", refIdx=0)
    repository.merge_project(draft("a", "Fixture", [a], metrics=[metric]), captures={a.url: a.quote})
    record, inserted = repository.merge_project(
        draft("b", "Fixture", [b], metrics=[metric]), captures={b.url: b.quote}
    )
    assert not inserted and len(record.sources) == 2
    [saved_metric] = record.metrics
    assert (saved_metric.label, saved_metric.value, saved_metric.ref_idx) == (metric.label, metric.value, metric.ref_idx)
    assert saved_metric.evidence.quote == a.quote

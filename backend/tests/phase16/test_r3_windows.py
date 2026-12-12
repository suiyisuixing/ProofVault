"""Snapshot replay must distinguish the requested interval from a missing observation."""
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import pytest

from app.config import Settings
from app.fetching import open_fetcher
from app.provenance_gate import iso_utc
from app.research.enrichment import observe_repository
from batch_fixtures import BlackboxReplay, archived_blob, observation_clock, replay_key


def test_replay_matches_the_recorded_query_instead_of_just_the_path():
    source = BlackboxReplay()
    archived = next(p for p in source.report.evidence if urlsplit(p.url).path.endswith("/commits"))
    url = urlsplit(archived.url)
    params = parse_qsl(url.query)
    observed = datetime.fromisoformat(dict(params)["since"]) + timedelta(days=30)
    reordered = url._replace(query=urlencode(params[::-1])).geturl()
    with httpx.Client(transport=httpx.MockTransport(source)) as client:
        assert client.get(reordered).content == archived_blob(archived.sha256)
        for change in (
            {"since": iso_utc(observed - timedelta(days=90))},
            {"since": iso_utc(observed - timedelta(days=30, seconds=1))},
            {"page": "2"}, {"per_page": "1"}, {"until": iso_utc(observed)}, {"sha": "other"},
        ):
            request = url._replace(query=urlencode({**dict(params), **change})).geturl()
            assert client.get(request).status_code == 404, request
        assert client.get(url._replace(query="").geturl()).status_code == 404
        assert client.get(url._replace(path="/repos/other/repo/commits").geturl()).status_code == 404
        assert client.post(archived.url).status_code == 404


def test_replay_keeps_the_historical_commit_but_has_no_ninety_day_coverage(repository):
    source = BlackboxReplay()
    with source.frozen_clock(), open_fetcher(Settings(), httpx.MockTransport(source)) as fetcher:
        observation, proofs = observe_repository(fetcher, repository.snapshots, source.report.related[0].url)
    assert observation.observed_at == iso_utc(source.observed_at)
    assert observation.latest_commit_at == source.report.facts.latest_commit_at
    assert observation.active_weeks_90d is None
    assert any("90 日" in reason for reason in observation.activity_limits)
    commits = [proof for proof in proofs if urlsplit(proof.url).path.endswith("/commits")]
    assert len(commits) == 1
    archive = next(p for p in source.report.evidence if urlsplit(p.url).path.endswith("/commits"))
    assert commits[0].sha256 == archive.sha256 and commits[0].url == archive.url
    assert "30 天" in commits[0].label


@pytest.mark.parametrize(("mode", "expected_count", "expected_weeks", "queries"), [
    ("complete", 1, 3, [90]),
    ("short-only", 1, None, [90, 30]),
    ("link-truncated", 1, None, [90, 30]),
    ("both-truncated", None, None, [90, 30]),
    ("unavailable", None, None, [90, 30, None]),
    ("empty", 0, 0, [90, None]),
])
def test_synthetic_intervals_keep_missing_and_zero_distinct(repository, mode, expected_count, expected_weeks, queries):
    """Synthetic rows only. These are never used as archived public responses."""
    now = datetime(2026, 12, 12, 6, tzinfo=UTC)
    repo = "https://github.com/synthetic/window-check"
    base = "https://api.github.com/repos/synthetic/window-check"
    endpoint = base + "/commits"
    windows = {
        replay_key(httpx.URL(endpoint, params={"since": iso_utc(now - timedelta(days=d)), "per_page": 100})): d
        for d in (30, 90)
    }
    windows[replay_key(endpoint + "?per_page=1")] = None
    seen = []

    def handle(request):
        if str(request.url) == base:
            return httpx.Response(200, json={"private": False, "html_url": repo})
        if str(request.url) == base + "/releases?per_page=8":
            return httpx.Response(200, json=[])
        days = windows[replay_key(request.url)]
        seen.append(days)
        if mode == "unavailable" or (mode == "short-only" and days == 90):
            return httpx.Response(503)
        if mode == "empty":
            return httpx.Response(200, json=[])
        rows = [{"sha": f"{age:040x}", "commit": {"committer": {"date": iso_utc(now - timedelta(days=age))}}}
                for age in (10, 45, 80) if age <= days]
        headers = {}
        if mode == "link-truncated" and days == 90:
            headers["Link"] = f'<{request.url}&page=2>; rel="next"'
        if mode == "both-truncated":
            headers["X-Next-Page"] = "2"
        return httpx.Response(200, json=rows, headers=headers)

    repository.clock = lambda: now
    with observation_clock(repository.clock), open_fetcher(Settings(), httpx.MockTransport(handle)) as fetcher:
        observation, proofs = observe_repository(fetcher, repository.snapshots, repo)
    assert seen == queries
    assert observation.observed_at == iso_utc(now)
    assert observation.commit_count_30d == expected_count
    assert observation.active_weeks_90d == expected_weeks
    if mode in {"empty", "unavailable"}:
        assert not observation.latest_commit_at
    else:
        assert observation.latest_commit_at == iso_utc(now - timedelta(days=10))
    if "truncated" in mode:
        assert any("分页截断" in reason for reason in observation.activity_limits)
    if expected_count is None:
        assert not observation.recent_commit_evidence and observation.activity_limits
    else:
        # Empty release and commit pages have the same content hash. Match the URL too.
        days = 90 if expected_weeks is not None else 30
        accepted, = [proof for proof in proofs if windows.get(replay_key(proof.url)) == days]
        assert observation.recent_commit_evidence == [accepted.sha256]

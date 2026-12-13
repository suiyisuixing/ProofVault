import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.leaderboard.models import LeaderboardItem
from app.leaderboard.store import observe
from app.main import create_app
from app.provenance_gate import iso_utc

API = "/api/v1"
BOARD = API + "/github/leaderboard"
TARGET = "atlas-lab/evidence-index"
TARGET_URL = f"https://github.com/{TARGET}"


def repo_payload(repo, stars, *, language="Python", **fields):
    return {
        "full_name": repo, "html_url": f"https://github.com/{repo}", "description": "Public source evidence project.",
        "private": False, "stargazers_count": stars, "forks_count": 15,
        "language": language, "license": {"spdx_id": "MIT"}, **fields,
    }


def trending_html(label, language="Python"):
    return f"""<article class="Box-row">
      <h2><a href="/{TARGET}">Atlas lab</a></h2><p>Public telemetry source.</p>
      <span itemprop="programmingLanguage">{language}</span>
      <a href="/{TARGET}/stargazers">5,432</a><a href="/{TARGET}/forks">100</a>
      <span class="float-sm-right">1,234 stars {label}</span>
    </article>"""


def never_ai(request):
    pytest.fail("榜单不得调用 AI")


def test_live_total_real_search_sorted_and_public_cache(data_dir):
    traffic = []
    token = "ghp_leaderboard-fixture-token"
    deepseek = "sk-leaderboard-fixture4"

    def outgoing(request):
        traffic.append(request)
        assert request.method == "GET" and request.url.host == "api.github.com"
        assert request.url.path == "/search/repositories"
        assert request.headers["Authorization"] == f"Bearer {token}"
        assert request.url.params["sort"] == "stars"
        assert 'language:"Python"' in request.url.params["q"]
        assert "is:public" in request.url.params["q"]
        return httpx.Response(200, json={"items": [
            repo_payload("atlas-lab/beta", 2200),
            repo_payload(TARGET, 4200, temp_clone_token="private-json-credential"),
            repo_payload("private-lab/private", 9000, private=True),
        ]})

    app = create_app(outbound_transport=httpx.MockTransport(outgoing),
                     model_transport=httpx.MockTransport(never_ai), enable_scheduler=False)
    with TestClient(app) as client:
        assert client.put(f"{API}/settings", json={"githubToken": token, "deepseekApiKey": deepseek}).status_code == 200
        initial = client.get(BOARD, params={"language": "Python"}).json()
        assert initial["items"] == [] and initial["aiTokensUsed"] == initial["autoRefreshMinutes"] == 0
        assert traffic == []
        refreshed = client.post(BOARD + "/refresh", json={"language": "Python"}).json()
        assert refreshed["aiTokensUsed"] == 0 and refreshed["refreshedAt"]
        assert [(i["rank"], i["repo"], i["stars"]) for i in refreshed["items"]] == [
            (1, TARGET, 4200), (2, "atlas-lab/beta", 2200),
        ]
        cached = client.get(BOARD, params={"language": "PYTHON", "window": "monthly", "limit": 1}).json()
        assert [i["repo"] for i in cached["items"]] == [TARGET]
        assert len(traffic) == 1
        snapshot = client.get(f"{API}/snapshots/raw", params={"url": refreshed["items"][0]["sourceUrl"]}).json()
        assert "4200" in snapshot["latestText"] and "private-lab/private" not in snapshot["latestText"]
        assert "private-json-credential" not in snapshot["latestText"]
        with app.state.repository.db.transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM github_star_observations").fetchone()[0] == 2
    with TestClient(app) as restarted:
        assert restarted.get(BOARD, params={"language": "Python"}).json()["items"][0]["stars"] == 4200
        assert len(traffic) == 1


@pytest.mark.parametrize(("window", "description"), [("daily", "today"), ("weekly", "this week"), ("monthly", "this month")])
def test_trending_growth_reads_only_explicit_window(window, description):
    calls = []

    def outgoing(request):
        calls.append(request)
        assert request.url.host == "github.com" and request.url.params["since"] == window
        assert unquote(request.url.path) == "/trending/python"
        return httpx.Response(200, text=trending_html(description), headers={"content-type": "text/html"})

    app = create_app(outbound_transport=httpx.MockTransport(outgoing),
                     model_transport=httpx.MockTransport(never_ai), enable_scheduler=False)
    with TestClient(app) as client:
        result = client.post(BOARD + "/refresh", json={
            "board": "star_growth", "window": window, "language": "Python",
        }).json()
        item, = result["items"]
        assert result["aiTokensUsed"] == 0 and item["growthStars"] == 1234
        assert item["stars"] == 5432 and item["forks"] == 100 and "GitHub Trending" in item["growthLabel"]
        assert item["rank"] == 1 and len(calls) == 1


def test_rate_limit_trending_then_existing_cache_survives_outage():
    available = [True]
    calls = []

    def outgoing(request):
        calls.append(request.url.host)
        if request.url.host == "api.github.com":
            return httpx.Response(429)
        if available[0]:
            return httpx.Response(200, text=trending_html("this week"), headers={"content-type": "text/html"})
        return httpx.Response(503)

    app = create_app(outbound_transport=httpx.MockTransport(outgoing),
                     model_transport=httpx.MockTransport(never_ai), enable_scheduler=False)
    with TestClient(app) as client:
        fallback = client.post(BOARD + "/refresh", json={}).json()
        assert fallback["items"][0]["stars"] == 5432
        assert fallback["items"][0]["sourceUrl"].startswith("https://github.com/trending")
        available[0] = False
        recovered = client.post(BOARD + "/refresh", json={}).json()
        assert recovered == fallback
        assert calls == ["api.github.com", "github.com", "api.github.com", "github.com"]


def test_tracked_windowed_growth_and_telemetry_observation():
    latest = [400]
    clock = [datetime.now(UTC) + timedelta(seconds=1)]
    calls = []

    def outgoing(request):
        calls.append((request.url.host, request.url.path))
        assert request.method == "GET"
        if request.url.host == "github.com" and request.url.path == f"/{TARGET}":
            return httpx.Response(200, html="<article><h1>Evidence index</h1><p>Public repository introduction and source material.</p></article>")
        if request.url.host == "api.github.com" and request.url.path == f"/repos/{TARGET}":
            return httpx.Response(200, json=repo_payload(TARGET, latest[0]))
        if request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items":[repo_payload("atlas-lab/separate", 3222)]})
        return httpx.Response(404)

    app = create_app(outbound_transport=httpx.MockTransport(outgoing),
                     model_transport=httpx.MockTransport(never_ai), enable_scheduler=False,
                     schedule_clock=lambda: clock[0])
    with TestClient(app) as client:
        record = client.post(f"{API}/projects/manual", json={"url": TARGET_URL}).json()
        db = app.state.repository.db
        with db.transaction(write=True) as connection:
            row = connection.execute("SELECT stars, forks FROM github_star_observations").fetchone()
            assert (row["stars"], row["forks"]) == (400, 15)
            for age, stars in ((7, 100), (14, 20)):
                item = LeaderboardItem(repo=TARGET, name="evidence-index", url=TARGET_URL, stars=stars,
                                       forks=15, source_url=TARGET_URL)
                observe(connection, item, iso_utc(clock[0] - timedelta(days=age)))
        for window, growth in (("weekly", 300), ("monthly", 380)):
            result = client.get(BOARD, params={"source": "tracked", "board": "star_growth", "window": window}).json()
            assert result["items"][0]["growthStars"] == growth
            assert result["items"][0]["inVaultProjectId"] == record["id"]
        assert client.get(BOARD, params={"source": "tracked", "board": "star_growth",
                                         "window": "daily"}).json()["items"] == []
        before = len(calls)
        assert client.get(BOARD, params={"source": "tracked", "language": "Rust"}).json()["items"] == []
        assert len(calls) == before
        latest[0] = 451
        clock[0] += timedelta(minutes=2)
        assert client.post(BOARD + "/refresh", json={}).status_code == 200
        refreshed = client.get(BOARD, params={"source": "tracked"}).json()["items"][0]
        assert refreshed["stars"] == 451 and refreshed["inVaultProjectId"] == record["id"]


def test_auto_scheduler_intervals_disabled_and_coalesced():
    clock = [datetime(2026, 12, 9, 12, tzinfo=UTC)]
    calls = []

    def outgoing(request):
        calls.append(str(request.url))
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"items":[repo_payload(TARGET, 4220)]})
        return httpx.Response(200, text=trending_html("this week"), headers={"content-type": "text/html"})

    app = create_app(outbound_transport=httpx.MockTransport(outgoing),
                     model_transport=httpx.MockTransport(never_ai), enable_scheduler=False,
                     schedule_clock=lambda: clock[0])
    with TestClient(app) as client:
        assert client.get(f"{API}/settings").json()["githubLeaderboardAutoMinutes"] == 0
        for invalid in (True, 20, "15", -1):
            assert client.put(f"{API}/settings", json={"githubLeaderboardAutoMinutes": invalid}).status_code == 422
        sched = app.state.scheduler

        async def schedule():
            await sched.tick()
            assert not calls
            for minutes in (1440, 360, 60, 15):
                changed = client.put(f"{API}/settings", json={"githubLeaderboardAutoMinutes": minutes})
                assert changed.json()["githubLeaderboardAutoMinutes"] == minutes
                await sched.tick()
                assert not calls
            clock[0] += timedelta(minutes=14, seconds=59)
            await sched.tick()
            assert not calls
            clock[0] += timedelta(seconds=1)
            await sched.tick()
            await sched.refreshing
            assert len(calls) == 2
            assert client.post(BOARD + "/refresh", json={}).json()["aiTokensUsed"] == 0
            assert len(calls) == 2
            client.put(f"{API}/settings", json={"githubLeaderboardAutoMinutes": 0})
            clock[0] += timedelta(days=1)
            await sched.tick()
            assert len(calls) == 2

        asyncio.run(schedule())
        assert client.get(BOARD, params={"board": "star_growth"}).json()["items"][0]["growthStars"] == 1234
        assert client.get(BOARD, params={"limit": 0}).status_code == 422
        assert client.get(BOARD, params={"limit": 51}).status_code == 422
        assert client.post(BOARD + "/refresh", json={"language": 'Python" is:private'}).status_code == 422


def test_small_language_total_stars_and_confirmed_empty_refresh_replace_previous_results():
    entries = [repo_payload("atlas-lab/small", 87, language="Smalltalk")]
    requests = []

    def outbound(request):
        requests.append(request.url)
        if request.url.path != "/search/repositories":
            return httpx.Response(503)
        # This language has no repositories above the old global cutoff.
        results = [] if "stars:>1000" in request.url.params["q"] else entries
        return httpx.Response(200, json={"total_count": len(results), "incomplete_results": False, "items": results})

    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(outbound))
    with TestClient(app) as client:
        query = {"language": "Smalltalk"}
        first = client.post(BOARD + "/refresh", json=query).json()
        assert [item["stars"] for item in first["items"]] == [87]
        entries.clear()
        second = client.post(BOARD + "/refresh", json=query).json()
        assert second["items"] == [] and second["refreshedAt"]
        assert client.get(BOARD, params=query).json()["items"] == []
        assert all(url.path == "/search/repositories" for url in requests)


def test_tracked_refresh_contacts_only_tracked_repositories(seeded, client, monkeypatch):
    requests = []

    def outbound(request):
        requests.append(request.url.path)
        assert request.url.host == "api.github.com" and request.url.path == "/repos/encode/httpx"
        return httpx.Response(200, json=repo_payload("encode/httpx", 789))

    board = client.app.state.leaderboard
    monkeypatch.setattr(board, "transport", httpx.MockTransport(outbound))
    refreshed = client.post(BOARD + "/refresh", json={"source": "tracked", "language": "Python"})
    assert refreshed.status_code == 200
    result = refreshed.json()
    assert result["source"] == "tracked" and result["items"][0]["stars"] == 789
    assert requests == ["/repos/encode/httpx"]
    assert board.watched is None


def test_live_refresh_reports_outage_without_cache_and_can_retry_immediately(client, monkeypatch):
    ready = False

    def outbound(request):
        if ready and request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items": [repo_payload(TARGET, 98)]})
        return httpx.Response(503)

    board = client.app.state.leaderboard
    monkeypatch.setattr(board, "transport", httpx.MockTransport(outbound))
    client.put(f"{API}/settings", json={"githubLeaderboardAutoMinutes": 15})
    assert client.get(BOARD).json()["items"] == []
    assert client.post(BOARD + "/refresh", json={}).status_code == 503
    ready = True
    result = client.post(BOARD + "/refresh", json={})
    assert result.status_code == 200 and result.json()["items"][0]["stars"] == 98


def test_tracked_board_distinguishes_missing_star_counts_from_an_observed_zero(client, repository, domestic_record):
    domestic_record.github.stars = domestic_record.github.forks = 0
    repository.upsert_project(domestic_record, captures={s.url: s.quote for s in domestic_record.sources})
    params = {"source": "tracked"}
    assert client.get(BOARD, params=params).json()["items"] == []
    item = LeaderboardItem(repo="encode/httpx", name="httpx", url=domestic_record.github.url, stars=0,
                           forks=0, source_url=domestic_record.github.url)
    with repository.db.transaction(write=True) as db:
        observe(db, item, iso_utc(repository.clock()))
    result = client.get(BOARD, params=params).json()
    assert len(result["items"]) == 1 and result["items"][0]["stars"] == 0

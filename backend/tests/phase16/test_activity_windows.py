from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.analytics.award_state import LEGACY_ACTIVITY_LIMIT, assess_vitality, vitality_label
from app.analytics.diligence_models import DiligenceReport
from app.config import Settings
from app.fetching import open_fetcher
from app.research.enrichment import observe_repository
from app.research.models import Association, Observation, ResearchItem
from app.research.signals import calculate_signals


NOW = datetime(2026, 12, 12, 6, tzinfo=UTC)
OBSERVED = "2026-12-12T06:00:00Z"


def item(award_date: str) -> ResearchItem:
    return ResearchItem(
        id="test-project", title="Project Aurora", region="global", captured_at=OBSERVED,
        status="confirmed", award_date=award_date,
        associations=[Association(url="https://github.com/test/aurora", title="Aurora",
                                  kind="repository", status="verified", reason="匹配团队原文")],
    )


def test_historical_activity_after_award_does_not_imply_recent_maintenance():
    observation = Observation(observed_at=OBSERVED, evidence_sha256="metadata",
                              latest_commit_at="2021-01-02T04:00:00Z", commit_count_30d=0,
                              active_weeks_90d=0, recent_commit_evidence=["commits"])
    result = calculate_signals(item("2021-01-01"), [observation], now=NOW)
    assert result.vitality == "confirmed_post_award_active"
    assert "曾有" in vitality_label(result.vitality)
    assert result.latest_commit_at == "2021-01-02T04:00:00Z"
    assert result.commit_count_30d == result.active_weeks_90d == 0


def test_date_only_same_day_is_unknown_and_never_stalled():
    result = assess_vitality(repository_found=True, repository_verified=True,
                             award_date="2026-12-12", last_activity_at="2026-12-12T04:00:00Z", observed_at=NOW)
    assert result == "same_day_timing_unknown"


def test_timestamp_without_timezone_is_not_used_for_chronology():
    result = assess_vitality(repository_found=True, repository_verified=True,
                             award_date="2026-12-01", last_activity_at="2026-12-09T04:00:00", observed_at=NOW)
    assert result == "insufficient_evidence"


@pytest.fixture
def observed_clock(monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, zone=None):
            return NOW.astimezone(zone)

    monkeypatch.setattr("app.fetching.datetime", FixedClock)


def commit(stamp, digest="abc"):
    return {"sha": digest, "commit": {"committer": {"date": stamp}}}


def test_complete_windows_and_separate_release_record(repository, observed_clock):
    dates = ("2026-12-11T00:00:00Z", "2026-12-02T00:00:00Z", "2026-11-19T00:00:00Z", "2026-09-14T00:00:00Z")
    rows = [commit(stamp, str(index)) for index, stamp in enumerate(dates)]

    def handler(request):
        if request.url.path.endswith("/commits"):
            since = datetime.fromisoformat(request.url.params["since"])
            assert NOW - since == timedelta(days=90)
            return httpx.Response(200, json=rows)
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=[
                {"published_at": "2026-12-11T23:00:00Z", "draft": True},
                {"published_at": "2026-12-12T04:00:00Z", "draft": False},
            ])
        return httpx.Response(200, json={"private": False, "stargazers_count": 7})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        observation, sources = observe_repository(fetcher, repository.snapshots, "https://github.com/test/aurora")
    result = calculate_signals(item("2026-09-01"), [observation], now=NOW)
    assert result.latest_commit_at == "2026-12-11T00:00:00.000000Z"
    assert result.latest_release_at == result.latest_activity_at == "2026-12-12T04:00:00.000000Z"
    assert result.commit_count_30d == 3 and result.active_weeks_90d == 4
    assert result.vitality == "recent_post_award_maintenance"
    assert result.recent_commit_evidence == [proof.sha256 for proof in sources if "/commits?" in proof.url]
    assert result.activity_limits == []
    assert all(repository.snapshots.read_blob(proof.sha256) for proof in sources)

    # Earlier commits do not make a new award a multi-week post-award history.
    new_award = calculate_signals(item("2026-12-09"), [observation], now=NOW)
    assert new_award.vitality == "confirmed_post_award_active"
    assert new_award.post_award_weeks_90d == 1
    assert calculate_signals(item("2026-09-01"), [observation],
                             now=NOW + timedelta(days=2)).vitality == "confirmed_post_award_active"


def test_pagination_can_prove_only_the_shorter_window(repository, observed_clock):
    def handler(request):
        if request.url.path.endswith("/commits"):
            if NOW - datetime.fromisoformat(request.url.params["since"]) == timedelta(days=90):
                return httpx.Response(200, json=[commit("2026-10-21T04:00:00Z")],
                                      headers={"Link": '<https://api.github.com/example?page=2>; rel="next"'})
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/releases"):
            return httpx.Response(503)
        return httpx.Response(200, json={"private": False, "stargazers_count": 7})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        observation, _ = observe_repository(fetcher, repository.snapshots, "https://github.com/test/aurora")
    result = calculate_signals(item("2026-09-01"), [observation], now=NOW)
    assert result.commit_count_30d == 0 and result.active_weeks_90d is None
    assert result.latest_commit_at.startswith("2026-10-21")
    assert result.latest_release_at == ""
    assert any("分页截断" in reason for reason in result.activity_limits)
    assert any("发版采集失败" in reason for reason in result.activity_limits)


@pytest.mark.parametrize("bad_date", ["2026-12-12T04:00:00", "2026-12-12T07:00:00Z"])
def test_invalid_commit_timestamps_do_not_create_zero_counts(repository, observed_clock, bad_date):
    def handler(request):
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[commit(bad_date)])
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"private": False})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        observation, _ = observe_repository(fetcher, repository.snapshots, "https://github.com/test/aurora")
    result = calculate_signals(item("2026-12-10"), [observation], now=NOW)
    assert result.commit_count_30d is result.active_weeks_90d is None
    assert not result.latest_commit_at and result.vitality == "insufficient_evidence"
    assert any("时区" in reason for reason in result.activity_limits)


def test_release_only_is_not_presented_as_commit_or_recent_maintenance():
    observation = Observation(observed_at=OBSERVED, evidence_sha256="metadata",
                              latest_release_at="2026-12-12T04:00:00Z", commit_count_30d=0,
                              active_weeks_90d=0, recent_commit_evidence=["commits"])
    result = calculate_signals(item("2026-12-01"), [observation], now=NOW)
    assert result.vitality == "confirmed_post_award_active"
    assert result.latest_commit_at == "" and result.latest_release_at == "2026-12-12T04:00:00Z"
    assert result.commit_count_30d == 0
    without_award_date = calculate_signals(item(""), [observation], now=NOW)
    assert any("获奖基准日" in reason for reason in without_award_date.activity_limits)


def test_legacy_serialized_report_reviews_same_day_and_unproven_counts_on_every_load():
    original = {
        "key": "legacy", "query": "Project Aurora", "title": "Project Aurora", "kind": "award",
        "url": "https://example.com/award", "capturedAt": OBSERVED, "awardDate": "2026-12-12",
        "vitality": "pre_award_only_stalled",
        "facts": {"latestCommitAt": "2026-12-12T04:00:00Z", "commits30d": 0},
    }
    report = DiligenceReport.model_validate(original)
    assert report.vitality == "same_day_timing_unknown" and report.facts.commits_30d is None
    assert report.facts.activity_limits == [LEGACY_ACTIVITY_LIMIT]
    payload = report.model_dump_json(by_alias=True)
    assert DiligenceReport.model_validate_json(payload).model_dump_json(by_alias=True) == payload
    assert original["facts"]["commits30d"] == 0


def test_direct_diligence_shows_distinct_public_activity_and_valid_window_counts(repository, observed_clock):
    from app.analytics.due_diligence import run_due_diligence

    repository.clock = lambda: NOW
    code = "https://github.com/test/aurora"
    head_at = "2026-12-11T17:00:00Z"
    release_at = "2026-12-12T04:00:00Z"
    responses = {
        "/repos/test/aurora": {"name": "Aurora", "html_url": code, "private": False},
        "/repos/test/aurora/commits": [
            commit(head_at, "a" * 40), commit("2026-11-20T04:00:00Z", "b" * 40),
            commit("2026-10-09T04:00:00Z", "c" * 40),
        ],
        "/repos/test/aurora/releases": [{"published_at": release_at, "tag_name": "v0.8.0", "draft": False}],
    }

    def handler(request):
        response = responses.get(request.url.path)
        return httpx.Response(200, json=response) if response is not None else httpx.Response(404)

    report = run_due_diligence(code, repository=repository, settings=Settings(),
                               transport=httpx.MockTransport(handler))
    assert report.facts.latest_commit_at.startswith("2026-12-11T17:00:00")
    assert report.facts.latest_release_at.startswith("2026-12-12T04:00:00")
    assert report.facts.commits_30d == 2 and report.facts.active_weeks_90d == 3
    assert report.vitality == "recent_activity_award_date_unknown"
    assert any("获奖基准日" in limit for limit in report.facts.activity_limits)
    exported = report.model_dump(mode="json", by_alias=True)["facts"]
    assert exported["commits30d"] == 2 and exported["activeWeeks90d"] == 3
    assert exported["latestCommitAt"] != exported["latestReleaseAt"]
    assert exported["recentCommitEvidence"] and exported["activityObservedAt"]


def test_shorter_window_is_not_exact_when_it_contradicts_wider_page(repository, observed_clock):
    def handler(request):
        if request.url.path.endswith("/commits"):
            if NOW - datetime.fromisoformat(request.url.params["since"]) == timedelta(days=90):
                return httpx.Response(200, json=[commit("2026-12-11T04:00:00Z")],
                                      headers={"Link": '<https://api.github.com/example?page=2>; rel="next"'})
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"private": False})

    with open_fetcher(Settings(), httpx.MockTransport(handler)) as fetcher:
        observation, _ = observe_repository(fetcher, repository.snapshots, "https://github.com/test/aurora")
    calibrated = calculate_signals(item("2026-12-01"), [observation], now=NOW)
    assert calibrated.latest_commit_at.startswith("2026-12-11")
    assert calibrated.commit_count_30d is calibrated.active_weeks_90d is None
    assert any("记录不一致" in reason for reason in calibrated.activity_limits)

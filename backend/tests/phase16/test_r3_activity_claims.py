"""A positive activity decision must cite both sides of the same chronological comparison."""
from datetime import datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import httpx
import pytest

from app.analytics.diligence_claims import report_claims
from app.analytics.due_diligence import render_memo, run_due_diligence
from app.workspace.brief import single_brief
from batch_fixtures import BlackboxReplay


def investigate(repository, commit="2026-11-17T08:00:00Z", release=""):
    replay = BlackboxReplay()

    def handle(request):
        if request.url.path.endswith("/commits"):
            since = request.url.params.get("since")
            rows = []
            if commit and (not since or datetime.fromisoformat(since) <= datetime.fromisoformat(commit)):
                rows.append({"sha": "a" * 40, "commit": {"committer": {"date": commit}}})
            return httpx.Response(200, json=rows)
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=[{"draft": False, "published_at": release}] if release else [])
        return replay(request)

    with replay.frozen_clock():
        return run_due_diligence(replay.report.url, repository=repository, settings=repository.settings.read(),
                                 transport=httpx.MockTransport(handle))


def by_kind(report, kind="activity"):
    return next(row for row in report.claims if row.kind == kind)


def test_activity_connects_project_award_date_repo_and_timed_commit_in_offline_output(repository):
    report = investigate(repository)
    claim = by_kind(report)
    assert claim.verdict == "match"
    dates = next(row.evidence for row in report.signals if row.label == "获奖公布日")
    attribution = next(row for row in report.related if row.url == report.observed_repository)
    digests = {row.sha256 for row in claim.evidence}
    assert set(dates) <= digests and attribution.evidence_sha256 in digests
    assert set(report.award_findings[0].evidence) <= digests
    assert any(urlsplit(row.url).path.endswith("/commits") and row.quote for row in claim.evidence)
    assert not any(urlsplit(row.url).path.endswith("/releases") for row in claim.evidence)
    assert report.award_date in claim.reason
    rendered = BeautifulSoup(single_brief(report), "html.parser")
    decision = next(li for li in rendered.select("li") if li.get_text().startswith("赛后开发活动"))
    targets = [rendered.find(id=a["href"][1:]) for a in decision.select("a.citation")]
    assert {target.find("code").get_text() for target in targets} == digests
    assert claim.reason in render_memo(report)


@pytest.mark.parametrize("break_link", ["date", "announcement", "edition", "project", "repo", "telemetry", "clock"])
def test_unbound_activity_cannot_inherit_a_positive_result(repository, break_link):
    report = investigate(repository)
    date_signal = next(row for row in report.signals if row.label == "获奖公布日")
    if break_link == "date":
        report.signals.remove(date_signal)
    elif break_link == "announcement":
        report.evidence = [proof for proof in report.evidence if proof.sha256 != date_signal.evidence[1]]
    elif break_link == "edition":
        report.award_findings[0].year = str(int(report.award_date[:4]) - 1)
    elif break_link == "project":
        report.url = "https://devpost.com/software/another-project"
    elif break_link == "repo":
        for link in report.related:
            link.status = "candidate"
    elif break_link == "telemetry":
        for proof in report.evidence:
            if urlsplit(proof.url).path.endswith("/commits"):
                proof.url = "https://api.github.com/repos/other/team/commits"
    else:
        report.facts.latest_commit_at = "2026-09-09T03:00:00Z"
    report.claims = report_claims(report, decided_at=report.captured_at)
    assert by_kind(report).verdict == "insufficient"
    assert "赛后曾有" not in by_kind(report).value
    if break_link in {"date", "announcement", "telemetry", "clock"}:
        assert by_kind(report, "award").verdict == "match"
        assert by_kind(report, "repository-0").verdict == "match"


@pytest.mark.parametrize(("day", "status"), [("09", "pre_award_only_stalled"), ("10", "same_day_timing_unknown")])
def test_no_positive_activity_before_or_on_award_day(repository, day, status):
    report = investigate(repository, commit=f"2026-09-{day}T08:00:00Z")
    assert report.vitality == status
    assert by_kind(report).verdict == "insufficient"


def test_release_alone_cites_release_not_older_commit(repository):
    report = investigate(repository, commit="2026-09-09T08:00:00Z", release="2026-09-11T15:00:00Z")
    claim = by_kind(report)
    assert claim.verdict == "match" and report.vitality == "confirmed_post_award_active"
    assert any(urlsplit(row.url).path.endswith("/releases") and "2026-09-11" in row.quote for row in claim.evidence)
    assert not any(urlsplit(row.url).path.endswith("/commits") for row in claim.evidence)
    assert "发版" in claim.reason and report.award_date in claim.reason


def test_matching_snapshot_hash_cannot_redirect_to_another_award_or_repository(repository):
    report = investigate(repository)
    award = by_kind(report, "award").evidence[0]
    commit = by_kind(report, "latest-commit").evidence[0]
    report.evidence.extend([
        award.model_copy(update={"anchor": "award=78", "quote": "another prize"}),
        commit.model_copy(update={"url": "https://api.github.com/repos/another/owner/commits"}),
    ])
    report.claims = report_claims(report, decided_at=report.captured_at)
    html = BeautifulSoup(single_brief(report), "html.parser")
    decision = next(li for li in html.select("li") if li.get_text().startswith("赛后开发活动"))
    pointers = [html.find(id=a["href"][1:]) for a in decision.select("a.citation")]
    assert all("another prize" not in target.get_text() for target in pointers)
    assert all("/another/owner" not in report.evidence[int(target["id"].rsplit("-", 1)[1]) - 1].url
               for target in pointers)
    assert all("/another/owner" not in proof.url for claim in report.claims for proof in claim.evidence)


def test_empty_release_page_does_not_prove_zero_commits(repository):
    report = investigate(repository, commit="")
    assert report.facts.commits_30d == 0
    for kind in ("commits", "weeks"):
        count = by_kind(report, kind)
        assert count.verdict == "match" and count.evidence
        assert all(urlsplit(proof.url).path.endswith("/commits") and "since=" in proof.url for proof in count.evidence)

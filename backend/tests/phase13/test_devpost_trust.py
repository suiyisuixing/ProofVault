from hashlib import sha256
import json
from types import SimpleNamespace

import httpx

from app.connectors.global_sources.devpost_community_connector import devpost_article
from app.analytics.project_trust import association_matches
from app.fetching import open_fetcher
from app.schemas import AwardInfo
from app.workspace.example_data import example_blob, example_reports


def test_audionova_award_preserves_placed_prize_and_nonempty_event(repository):
    # The submission page has a thumbnail link and a second textual link to
    # the same event, then "Winner" in a span and its actual prize in the li.
    body = """
      <h1 id="app-title">AudioNova</h1><main><p>A local voice generation tool targets Windows on Arm.</p></main>
      <figure><a href="https://wos-ai.devpost.com/"><img alt="cover"></a></figure>
      <div class="software-list-content">
        <p><a href="https://wos-ai.devpost.com/">Windows on Snapdragon AI Hackathon</a></p>
        <ul><li><span class="winner label radius small all-caps">Winner</span>1st Place</li></ul>
      </div>
    """
    with open_fetcher(repository.settings.read(), httpx.MockTransport(lambda _: httpx.Response(200, html=body))) as fetcher:
        award = devpost_article(fetcher.get("https://devpost.com/software/audionova"))
    assert award.award == AwardInfo(tier="1st Place", event="Windows on Snapdragon AI Hackathon",
                                    short_event="Windows on Snapdragon AI Hackathon")
    assert "Winner 1st Place" in award.evidence[0].source.quote
    assert "Windows on Snapdragon AI Hackathon" in award.evidence[0].source.quote


def test_frozen_example_retains_correlated_official_repo_and_activity():
    report, = example_reports()
    assert report.vitality == "confirmed_post_award_active"
    assert report.award_date == "2026-09-10"
    assert report.latest_activity_at.startswith("2026-11-27")
    assert report.first_captured_at and any("未核验" in item for item in report.questions)
    for proof in report.evidence:
        body = example_blob(proof.sha256)
        assert body and sha256(body).hexdigest() == proof.sha256
    commit = next(proof for proof in report.evidence if "/commits?" in proof.url)
    recent, *_ = json.loads(example_blob(commit.sha256))
    assert recent["commit"]["committer"]["date"] == "2026-11-27T08:05:53Z"
    assert any(signal.url == recent["html_url"] and commit.sha256 in signal.evidence for signal in report.signals)


def test_regular_archive_recognizes_frozen_readme_backlink_for_the_same_award(repository):
    report, = example_reports()
    linked = next(link for link in report.related if link.kind == "repository" and link.status == "verified")
    proof = next(row for row in report.evidence if row.sha256 == linked.evidence_sha256)
    assert repository.snapshots.save_blob(example_blob(proof.sha256)) == proof.sha256
    assert association_matches(proof, linked, report.url, repository.snapshots)
    assert not association_matches(proof, linked, "https://devpost.com/software/same-name", repository.snapshots)
    target = SimpleNamespace(kind="repository", url="https://github.com/someone/other-project")
    assert not association_matches(proof, target, report.url, repository.snapshots)

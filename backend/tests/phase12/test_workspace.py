from datetime import UTC, datetime, timedelta

from app.analytics.noise_filter import category_for
from app.analytics.snapshot_diff import Observation, baselines, compare
from app.provenance_gate import iso_utc
from app.search.models import SearchItem
from app.search.service import WebResults
from app.workspace.models import Entry, TrackingPatch
from app.workspace.store import WorkspaceStore


def test_early_mode_classifies_verified_identity_without_inventing_company_status(monkeypatch):
    classify = lambda title, url, **extra: category_for(title=title, urls=(url,), **extra)
    assert classify("A compiler", "https://github.com/microsoft/TypeScript") == "major_org"
    assert classify("Docs", "https://github.com/someone/awesome-agents") == "resource_list"
    assert classify("Proof of concept", "https://github.com/independent/prototype") == "unreviewed"
    assert classify("Research prototype", "https://github.com/independent/prototype", verified_identity=True) == "early"
    assert classify("Project results", "https://news.university.edu.cn/result", verified_award=True) == "early"
    assert classify("Project guide", "https://research.example.org/overview") == "unreviewed"
    monkeypatch.setenv("PROOFVAULT_MAJOR_REPOSITORY_OWNERS", "Example-Org")
    assert classify("Another compiler", "https://gitee.com/example-org/compiler") == "major_org"


def stamp(year=2026, month=12, day=11):
    return datetime(year, month, day, 8, tzinfo=UTC)


def archive(observed, sha, **values):
    return Observation(observed_at=iso_utc(observed), sha256=sha, **values)


def test_structured_changes_and_honest_windows():
    today = stamp()
    past = archive(today - timedelta(days=7), "past", stars=100, latest_release="v0.1", license="MIT",
                   latest_commit_at=iso_utc(today - timedelta(days=62)), readme_sha256="old-readme")
    newest = archive(today, "now", stars=240, latest_release="v0.2", license="AGPL-3.0-only",
                    latest_commit_at=past.latest_commit_at, readme_sha256="new-readme",
                    readme_signals=["定价页"])
    assert not compare(newest, [])
    assert [value.label for value in baselines(newest, [past])] == ["previous", "7d"]
    raw = {"old-readme": b"Product\n", "new-readme": b"Product\nPricing page\n"}
    changes = compare(newest, [past], read_blob=raw.get)
    assert {x.kind for x in changes} == {"stars_spike", "stale", "license", "release", "commercial"}
    assert len([x for x in changes if x.kind == "release"]) == 1
    assert all(x.before_sha256 == "past" and x.after_sha256 == "now" for x in changes)
    assert "+Pricing page" in next(x for x in changes if x.kind == "commercial").text_diff
    missing = archive(today, "missing")
    assert compare(missing, [past]) == []


def test_atomic_tracking_patch_and_historical_report_do_not_drop_private_notes(repository):
    store = WorkspaceStore(repository.db, repository.snapshots)
    now = stamp()
    starter = Entry(id="test-project", title="项目", query="项目")
    first = store.patch(starter, TrackingPatch(watching=True, notes="本机私记", state="review", intervalHours=24), now)
    assert not store.due(now)
    assert store.due(now + timedelta(days=1))
    due = store.claim_due(now + timedelta(days=1), 1)
    assert [item.id for item in due] == [first.id]
    assert not store.claim_due(now + timedelta(days=1), 1)
    starter.report = {"safe": "公开证据"}
    record = store.save_report(starter, archive(now, "digest", stars=3), now)
    assert record.notes == "本机私记" and record.state == "review" and record.watching
    unchanged = store.save_report(starter, archive(now, "other", stars=8), now)
    assert unchanged.last_checked_at == record.last_checked_at and unchanged.changes == []
    updated = store.patch(starter, TrackingPatch(watching=False, state="pass", passReasons=[" 公开资料少 ", "公开资料少"]), now)
    assert not store.watched() and updated.next_check_at == "" and updated.pass_reasons == ["公开资料少"]


def test_project_tracking_available_for_existing_records_without_diligence(client, seeded):
    url = f"/api/v1/workspace/projects/{seeded[0].id}"
    before = client.get(url).json()
    assert before["state"] == "unread" and before["report"] is None
    response = client.patch(url + "/tracking", json={
        "watching": True, "notes": "仅本机", "state": "contacted", "intervalHours": 0,
    })
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/workspace/watchlist").json()["items"][0]["notes"] == "仅本机"
    assert client.get(url + "/memo").status_code == 404
    assert client.get("/api/v1/workspace/projects/unknown").status_code == 404


def test_early_web_search_excludes_major_and_directory_verified_docs(client, repository, monkeypatch):
    store = WorkspaceStore(repository.db, repository.snapshots)
    now = stamp()
    doc_url = "https://github.com/individual/nameless"
    store.save_report(Entry(id="due-docs", title="目录扫描", query=doc_url,
                           report={"url": doc_url, "shape": "纯文档/资料列表"}), archive(now, "fixture"), now)

    def make_row(key: str, url: str) -> SearchItem:
        return SearchItem(
            id=key, title=key, url=url, source_name="fixture", section="github", region="global",
            snippet="Repository description long enough for the independent lead filter.",
        )

    found = WebResults(items=[
        make_row("public prototype", "https://github.com/early-team/real-prototype"),
        make_row("major", "https://github.com/microsoft/TypeScript"),
        make_row("verified docs", doc_url),
    ], sources=["fixture"])
    monkeypatch.setattr(client.app.state.live_search, "_fetch", lambda *args: found)
    url = "/api/v1/search/live"
    results = client.post(url, json={"query": "new prototype", "limit": 15}).json()
    assert [row["researchCategory"] for row in results["items"]] == ["early", "major_org", "resource_list"]
    filtered = client.post(url, json={"query": "new prototype", "limit": 15, "earlyResearch": True}).json()
    assert filtered["webMatchesCount"] == 1 and filtered["items"][0]["id"] == "public prototype"

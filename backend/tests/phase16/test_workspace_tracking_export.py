import asyncio
from datetime import datetime, timedelta

import httpx
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.provenance_gate import iso_utc
from app.scheduler.radar import RadarScheduler
from app.workspace.store import WorkspaceStore
from batch_fixtures import BlackboxReplay, observation_clock

API = "/api/v1/workspace"


def offline_engine(transport, clock):
    return TestClient(create_app(
        outbound_transport=httpx.MockTransport(transport),
        enable_scheduler=False,
        schedule_clock=clock,
    ))


def automatic_watch_tick(client: TestClient, now: datetime) -> bool:
    state = client.app.state
    scheduler = RadarScheduler(state.repository, state.collector, clock=lambda: now, workspace=state.workspace)

    async def run():
        await scheduler.tick(recover=True)
        if scheduler.watching is None:
            return False
        await scheduler.watching
        return True

    return asyncio.run(run())


def test_follow_state_enrolls_without_traffic_and_automatic_failure_survives_restart():
    fail = False
    requests = []
    replay = BlackboxReplay()
    example, now = replay.report, replay.observed_at

    def transport(request):
        requests.append(str(request.url))
        if fail:
            raise httpx.ReadTimeout("simulated timeout")
        return replay(request)

    with observation_clock(lambda: now), offline_engine(transport, lambda: now) as client:
        result = client.post(API + "/diligence", json={"query": example.url})
        assert result.status_code == 200, result.text
        project = result.json()
        key = project["id"]
        tracking = f"{API}/projects/{key}/tracking"
        assert not project["watching"]
        count = len(requests)
        manual = client.patch(tracking, json={"state": "watching", "notes": "临时私记"}).json()
        assert manual["watching"] and manual["intervalHours"] == 0 and manual["nextCheckAt"] == ""
        assert [row["id"] for row in client.get(API + "/watchlist").json()["items"]] == [key]
        assert len(requests) == count
        planned = client.patch(tracking, json={"intervalHours": 24}).json()
        assert planned["nextCheckAt"] == iso_utc(now + timedelta(hours=24))
        paused = client.patch(tracking, json={"watchPaused": True}).json()
        assert paused["watching"] and paused["watchPaused"] and paused["nextCheckAt"] == ""
        now += timedelta(hours=24)
        workspace = client.app.state.workspace
        assert not workspace.has_due(now)
        assert not automatic_watch_tick(client, now)
        assert client.post(API + "/watchlist/refresh").json()["errors"] == []
        assert len(requests) == count
        resumed = client.patch(tracking, json={"watchPaused": False}).json()
        assert resumed["nextCheckAt"] == iso_utc(now + timedelta(hours=24))

    now += timedelta(hours=24)
    fail = True
    with observation_clock(lambda: now), offline_engine(transport, lambda: now) as restarted:
        workspace = restarted.app.state.workspace
        assert workspace.has_due(now)
        assert automatic_watch_tick(restarted, now)
        failed, = restarted.get(API + "/watchlist").json()["items"]
        assert len(requests) > count and failed["id"] == key
        assert failed["lastRefreshError"]
        assert failed["lastAttemptAt"] == iso_utc(now)
        assert failed["lastCheckedAt"] == project["lastCheckedAt"]
        assert failed["report"] == project["report"]
        assert failed["nextCheckAt"] == iso_utc(now + timedelta(hours=24))
        assert not workspace.has_due(now)

    with observation_clock(lambda: now), offline_engine(transport, lambda: now) as restarted:
        item, = restarted.get(API + "/watchlist").json()["items"]
        assert item["notes"] == "临时私记" and item["lastRefreshError"]
        assert item["report"] == project["report"]
        fail = False
        now += timedelta(hours=24)
        assert automatic_watch_tick(restarted, now)
        recovered, = restarted.get(API + "/watchlist").json()["items"]
        assert recovered["lastRefreshError"] == ""
        assert recovered["lastCheckedAt"] == iso_utc(now)
        removed = restarted.patch(tracking, json={"watching": False}).json()
        assert not removed["watching"] and removed["state"] == "review" and removed["notes"] == "临时私记"
        assert removed["report"] and restarted.get(API + "/watchlist").json()["items"] == []
        rejoined = restarted.patch(tracking, json={"state": "watching"}).json()
        assert rejoined["watching"] and rejoined["watchPaused"] and rejoined["nextCheckAt"] == ""


def test_legacy_watch_intent_migrates_once_without_scheduling_or_losing_history(client, seeded):
    key = seeded[0].id
    service = client.app.state.workspace
    legacy = service.entry(key).model_copy(update={"state": "watching", "interval_hours": 24, "notes": "旧私人笔记"})
    with service.repository.db.transaction(write=True) as db:
        db.execute(
            "INSERT INTO workspace_entries (id, watched, due_at, entry_json) VALUES (?, 0, NULL, ?)",
            (key, legacy.model_dump_json(by_alias=True, exclude_unset=True)),
        )
    first = WorkspaceStore(service.repository.db, service.repository.snapshots).watched()
    second = WorkspaceStore(service.repository.db, service.repository.snapshots).watched()
    assert first == second
    item, = second
    assert item.state == "watching" and item.watching and item.watch_paused
    assert item.notes == "旧私人笔记" and item.interval_hours == 24 and item.next_check_at == ""


def test_unsupported_query_and_version_guards_do_not_export_unseen_reports_or_notes():
    transport = BlackboxReplay()
    example, now = transport.report, transport.observed_at
    with observation_clock(lambda: now), offline_engine(transport, lambda: now) as client:
        investigation = API + "/diligence"
        started = client.post(investigation, json={"query": example.url}).json()
        expected = started["report"]["capturedAt"]
        project = f"{API}/projects/{started['id']}"
        unsupported = client.post(investigation, json={"query": "https://example.org/event/announcements"})
        assert unsupported.status_code == 422
        assert client.get(f"{project}/brief", params={"expectedCapturedAt": expected}).status_code == 200
        with_note = client.patch(f"{project}/tracking", json={"notes": "上一版含需删除内容"}).json()
        default = client.get(f"{project}/memo").json()["content"]
        assert "私人尽调笔记" not in default and "需删除内容" not in default
        explicit_params = {
            "expectedCapturedAt": expected,
            "includeNotes": True,
            "notesRevision": 1,
        }
        exported = client.get(f"{project}/memo", params=explicit_params)
        assert with_note.get("notesRevision") == 1
        assert exported.status_code == 200 and "需删除内容" in exported.json()["content"]
        clean = client.patch(f"{project}/tracking", json={"notes": "已清理"}).json()
        assert client.get(f"{project}/memo", params=explicit_params).status_code == 409
        explicit_params["notesRevision"] = clean["notesRevision"]
        content = client.get(f"{project}/memo", params=explicit_params).json()["content"]
        assert "已清理" in content and "需删除内容" not in content
        now += timedelta(minutes=5)
        assert client.post(investigation, json={"query": example.url, "projectId": started["id"]}).status_code == 200
        assert client.get(f"{project}/brief", params={"expectedCapturedAt": expected}).status_code == 409
        assert client.get(f"{project}/memo", params=explicit_params).status_code == 409

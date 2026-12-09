import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.scheduler.radar import RadarScheduler, next_occurrence
from app.schemas import JobEvent, ScheduleCreate, ScheduleRule

ROOT = "/api/v1/schedules"
SHANGHAI = ZoneInfo("Asia/Shanghai")


class Clock:
    def __init__(self, hour=8, minute=29, second=0):
        self.current = datetime(2026, 12, 9, hour, minute, second, tzinfo=SHANGHAI)

    def __call__(self):
        return self.current

    def advance(self, **delta):
        self.current += timedelta(**delta)


def wait_until(condition, timeout=4):
    deadline = monotonic() + timeout
    while not condition():
        if monotonic() >= deadline:
            raise AssertionError("Timed out waiting for the scheduler state to advance")
        sleep(0.01)


def test_cron_create_patch_pause_and_dynamic_next_run_at():
    clock = Clock()
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock)) as client:
        payload = {"name": "工作日巡航", "region": "cn", "cronExpr": "30 8 * * 1-5"}
        response = client.post(ROOT, json=payload)
        assert response.status_code == 201 and response.json()["nextRunAt"] == "2026-12-09 08:30"
        identifier = response.json()["id"]
        path = f"{ROOT}/{identifier}"
        updated = client.patch(path, json={"cronExpr": "0 20 * * *"})
        assert updated.json()["nextRunAt"] == "2026-12-09 20:00"
        assert client.patch(path, json={"enabled": False}).json()["nextRunAt"] == ""
        assert client.get(ROOT).json()["items"][0]["nextRunAt"] == ""
        clock.advance(hours=12)
        assert client.patch(path, json={"enabled": True}).json()["nextRunAt"] == "2026-12-10 20:00"
        clock.advance(days=1)
        assert client.get(ROOT).json()["items"][0]["nextRunAt"] == "2026-12-11 20:00"
        assert client.patch(path, json={"cronExpr": "0 8 31 2 *"}).status_code == 422


def test_default_rules_first_production_start_preserves_user_deletion_on_restart():
    clock = Clock()
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock)) as client:
        assert client.get(ROOT).json() == {"items": []}
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock, seed_default_schedules=True)) as client:
        first, second = client.get(ROOT).json()["items"]
        assert first["name"] == "每日 08:30 全球赛事获奖与 GitHub 高潜项目巡航"
        assert (first["region"], first["cronExpr"], first["enabled"], first["nextRunAt"]) == (
            "all", "30 8 * * *", True, "2026-12-09 08:30",
        )
        assert (second["region"], second["cronExpr"], second["enabled"], second["nextRunAt"]) == (
            "cn", "0 20 * * *", False, "",
        )
        assert client.get("/api/v1/health").json()["activeSchedulesCount"] == 1
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock, seed_default_schedules=True)) as restarted:
        assert restarted.get(ROOT).json()["items"] == [first, second]
        for rule in (first, second):
            assert restarted.delete(f"{ROOT}/{rule['id']}").status_code == 200
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock, seed_default_schedules=True)) as restarted:
        assert restarted.get(ROOT).json()["items"] == []


def test_production_seed_respects_existing_custom_rules():
    clock = Clock()
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock)) as client:
        custom = client.post(ROOT, json={"name": "人工设置", "region": "all", "cronExpr": "0 12 * * *"}).json()
    with TestClient(create_app(enable_scheduler=False, schedule_clock=clock, seed_default_schedules=True)) as client:
        assert client.get(ROOT).json()["items"] == [custom]


def test_lifespan_radar_emits_real_job_and_shared_claim_prevents_overlap():
    clock = Clock(minute=28, second=40)
    entered, release = Event(), Event()
    ids = []

    def sources(request):
        if request.url.path == "/trending":
            return httpx.Response(200, html='<article><h2><a href="/encode/schedule-fixture">Archive</a></h2></article>')
        if request.url.host == "github.com" and request.url.path == "/encode/schedule-fixture":
            return httpx.Response(200, html="<main><h1>Archive</h1><p>Routine run stores verified public release notes.</p></main>")
        return httpx.Response(503)

    app = create_app(schedule_clock=clock, outbound_transport=httpx.MockTransport(sources))
    with TestClient(app) as client:
        original = app.state.collector.run

        def blocked(job_id):
            ids.append(job_id)
            entered.set()
            assert release.wait(6)
            original(job_id)

        app.state.collector.run = blocked
        rule = client.post(ROOT, json={"name": "每分钟巡航", "region": "global", "cronExpr": "* * * * *"}).json()
        schedule_id = rule["id"]
        assert rule["nextRunAt"] == "2026-12-09 08:29"
        try:
            clock.advance(seconds=20)
            assert entered.wait(4)
            [active] = client.get("/api/v1/collect/jobs").json()["items"]
            assert active["jobId"] == ids[0] and active["mode"] == "radar" and active["status"] == "running"
            assert client.post(f"{ROOT}/{schedule_id}/run-now").json() == {"jobId": ids[0]}
            clock.advance(minutes=1)
            wait_until(lambda: app.state.scheduler.pending[schedule_id].due_at.minute == 31)
            [state] = client.get(ROOT).json()["items"]
            assert (state["lastRunAt"], state["nextRunAt"]) == ("2026-12-09 08:29", "2026-12-09 08:31")
            assert len(ids) == 1
        finally:
            release.set()
        stream = client.get(f"/api/v1/collect/jobs/{ids[0]}/stream")
        frames = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
        assert frames[-1]["status"] == "done" and frames[-1]["addedCount"] == 1
    assert app.state.scheduler.loop.done()
    assert app.state.scheduler.stopping.is_set() and not app.state.scheduler.running


def test_shutdown_drains_already_claimed_job(repository):
    clock = Clock(minute=28, second=40)
    entered, release = Event(), Event()
    repository.create_schedule(ScheduleCreate(name="每分钟巡航", region="all", cron_expr="* * * * *"))

    class Collector:
        def run(self, job_id):
            entered.set()
            assert release.wait(4)
            repository.record_job_event(JobEvent(
                job_id=job_id, stage="verify_persist", step=4, status="done", progress=100, message="done",
            ))

    async def scenario():
        scheduler = RadarScheduler(repository, Collector(), clock=clock)
        await scheduler.start()
        clock.advance(seconds=20)
        await scheduler.tick()
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            stopping = asyncio.create_task(scheduler.stop())
            await scheduler.stopping.wait()
            assert not stopping.done()
        finally:
            release.set()
        await stopping
        assert scheduler.loop.done() and not scheduler.running

    asyncio.run(scenario())
    [job] = repository.list_jobs()
    assert job.status == "done"


def test_next_occurrence_uses_wall_clock_across_dst():
    zone = ZoneInfo("America/New_York")
    rule = ScheduleRule(id="fixture", name="巡航", region="all", cron_expr="30 8 * * *")
    now = datetime(2026, 3, 7, 12, tzinfo=zone)
    next_at = next_occurrence(rule, now)
    assert next_at == datetime(2026, 3, 8, 8, 30, tzinfo=zone)
    assert next_at.utcoffset() != now.utcoffset()

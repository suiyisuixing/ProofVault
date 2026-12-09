import asyncio

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app.routers.dependencies import Repo
from app.scheduler.radar import schedule_view
from app.schemas import (
    DeletedResponse,
    JobIdResponse,
    ScheduleCreate,
    SchedulePatch,
    ScheduleRule,
    SchedulesResponse,
)

router = APIRouter(prefix="/schedules")


@router.get("")
def list_schedules(repository: Repo, request: Request) -> SchedulesResponse:
    now = request.app.state.scheduler.clock()
    return SchedulesResponse(items=[schedule_view(rule, now) for rule in repository.list_schedules()])


@router.post("", status_code=201)
async def create_schedule(payload: ScheduleCreate, repository: Repo, request: Request) -> ScheduleRule:
    rule = await asyncio.to_thread(repository.create_schedule, payload)
    scheduler = request.app.state.scheduler
    now = scheduler.clock()
    scheduler.refresh_rule(rule, now)
    return schedule_view(rule, now)


@router.patch("/{schedule_id}")
async def patch_schedule(
    schedule_id: str, payload: SchedulePatch, repository: Repo, request: Request,
) -> ScheduleRule:
    rule = await asyncio.to_thread(repository.patch_schedule, schedule_id, payload)
    if rule is None:
        raise HTTPException(404, detail="定时规则不存在")
    scheduler = request.app.state.scheduler
    now = scheduler.clock()
    scheduler.refresh_rule(rule, now)
    return schedule_view(rule, now)


@router.post("/{schedule_id}/run-now", status_code=202)
def run_now(schedule_id: str, repository: Repo, tasks: BackgroundTasks, request: Request) -> JobIdResponse:
    job = repository.start_schedule_job(schedule_id, now=request.app.state.scheduler.clock())
    if job is None:
        raise HTTPException(404, detail="定时规则不存在")
    if job.created:
        tasks.add_task(request.app.state.collector.run, job.job_id)
    return JobIdResponse(job_id=job.job_id)


@router.delete("/{schedule_id}")
async def delete_schedule(schedule_id: str, repository: Repo, request: Request) -> DeletedResponse:
    if not await asyncio.to_thread(repository.delete_schedule, schedule_id):
        raise HTTPException(404, detail="定时规则不存在")
    request.app.state.scheduler.pending.pop(schedule_id, None)
    return DeletedResponse(id=schedule_id)

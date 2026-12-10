import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.repository import Repository
from app.routers.dependencies import Repo
from app.routers.updater import require_local_update_origin
from app.schemas import CollectJob, CollectJobCreate, JobsResponse

router = APIRouter(prefix="/collect/jobs")


@router.post("", status_code=202, dependencies=[Depends(require_local_update_origin)])
def start_job(payload: CollectJobCreate, repository: Repo, tasks: BackgroundTasks, request: Request) -> CollectJob:
    job = repository.start_job(payload)
    tasks.add_task(request.app.state.collector.run, job.job_id)
    return job


@router.get("")
def list_jobs(repository: Repo) -> JobsResponse:
    return JobsResponse(items=repository.list_jobs())


async def event_stream(repository: Repository, job_id: str) -> AsyncIterator[str]:
    cursor = 0
    next_heartbeat = asyncio.get_running_loop().time() + 10
    while True:
        events = await asyncio.to_thread(repository.job_events_after, job_id, cursor)
        for cursor, event in events:
            yield f"data: {event.model_dump_json(by_alias=True)}\n\n"
            if event.status in {"done", "failed"}:
                return
        if asyncio.get_running_loop().time() >= next_heartbeat:
            yield ": keep-alive\n\n"
            next_heartbeat = asyncio.get_running_loop().time() + 10
        await asyncio.sleep(0.15)


@router.get("/{job_id}/stream", response_class=StreamingResponse)
def stream_job(job_id: str, repository: Repo) -> StreamingResponse:
    if not repository.job_exists(job_id):
        raise HTTPException(404, detail="采集任务不存在")
    return StreamingResponse(
        event_stream(repository, job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

import os
import secrets
from time import monotonic
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.build_identity import current_build_id
from app.config import SettingsStore, get_data_dir
from app.db.database import Database
from app.db.repository import Repository
from app.desktop_web import API_PREFIX, DesktopWebMount
from app.leaderboard.service import GithubLeaderboard
from app.orchestrator.collection import CollectionRunner
from app.provenance_gate import SnapshotStore
from app.research.service import ResearchService
from app.routers import (
    archives, audit, collect, export, health, leaderboard, llm, obsidian, projects, research, schedules, search, settings, updater, workspace,
)
from app.routers.dependencies import DEV_ORIGIN, require_local_origin, require_write_session, valid_secret
from app.scheduler.radar import DEFAULT_RULES, RadarScheduler
from app.search.service import LiveSearch
from app.updater.service import Updater
from app.version import current_release
from app.workspace.service import Workspace


LOCAL_HTTP_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def create_app(
    *,
    outbound_transport: httpx.BaseTransport | None = None,
    model_transport: httpx.BaseTransport | None = None,
    enable_scheduler: bool = True,
    seed_default_schedules: bool = False,
    schedule_clock: Callable[[], datetime] | None = None,
    web_dir: str | Path | None = None,
    app_bundle: str | Path | None = None,
    parent_pid: int | None = None,
    offline: bool = False,
    ui_ticket: str | None = None,
) -> FastAPI:
    configured_bundle = app_bundle or os.environ.get("PROOFVAULT_APP_BUNDLE")
    bundle = Path(configured_bundle).expanduser() if configured_bundle else None
    version, release_channel = current_release(bundle)
    if offline:
        offline_transport = httpx.MockTransport(lambda _: httpx.Response(503))
        outbound_transport = outbound_transport if outbound_transport is not None else offline_transport
        model_transport = model_transport if model_transport is not None else offline_transport

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        data_dir = get_data_dir()
        db = Database(data_dir)
        db.initialize()
        application.state.settings_store = SettingsStore(data_dir)
        repository = Repository(db, SnapshotStore(data_dir), clock=schedule_clock, settings=application.state.settings_store)
        repository.fail_interrupted_jobs()
        if not offline:
            repository.obsidian.auto_sync(repository.archives.dirty())
        application.state.repository = repository
        application.state.live_search = live_search = LiveSearch(repository, outbound_transport)
        application.state.outbound_transport = outbound_transport
        application.state.model_transport = model_transport
        application.state.research = research_service = ResearchService(repository, outbound_transport)
        application.state.workspace = workspace_service = Workspace(repository, outbound_transport)
        application.state.collector = collector = CollectionRunner(
            repository, application.state.settings_store, outbound_transport, model_transport,
            research=research_service,
        )
        application.state.leaderboard = board_service = GithubLeaderboard(repository, outbound_transport)
        application.state.updater = update_service = Updater(
            application.state.settings_store, version, release_channel=release_channel, app_bundle=bundle, parent_pid=parent_pid,
            transport=outbound_transport, clock=schedule_clock,
        )
        if seed_default_schedules and not offline:
            repository.seed_default_schedules(DEFAULT_RULES)
        application.state.scheduler = scheduler = RadarScheduler(
            repository, collector, clock=schedule_clock, leaderboard=board_service, updater=update_service,
            research=research_service, workspace=workspace_service,
        )
        if enable_scheduler and not offline:
            await scheduler.start()
            workspace_service.batches.resume_incomplete()
        try:
            yield
        finally:
            live_search.close()
            workspace_service.batches.close()
            update_service.stopping.set()
            await scheduler.stop()

    application = FastAPI(title="ProofVault", version=version, lifespan=lifespan)
    application.state.build_id = current_build_id()
    application.state.offline = offline
    application.state.write_token = secrets.token_hex(32)
    ticket_deadline = monotonic() + 120
    # The launcher hands the ticket to just its own window. The public launch ID
    # is for readiness checks and is never an authorization credential.
    @application.post(API_PREFIX + "/session", dependencies=[Depends(require_local_origin)], include_in_schema=False)
    async def start_session(request: Request):
        nonlocal ui_ticket
        if (not ui_ticket or len(ui_ticket) != 64 or monotonic() > ticket_deadline
                or not valid_secret(request, "X-ProofVault-Ticket", ui_ticket)):
            return JSONResponse({"detail": "启动凭证无效或已过期"}, status_code=403)
        # No suspension point between validation and consumption in this single-worker app.
        ui_ticket = None
        return JSONResponse({"token": application.state.write_token}, headers={"Cache-Control": "no-store"})

    application.add_middleware(
        CORSMiddleware, allow_origin_regex=DEV_ORIGIN.pattern, allow_methods=["*"], allow_headers=["*"]
    )
    application.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HTTP_HOSTS, www_redirect=False)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        if request.url.path == "/api/v1/settings":
            return JSONResponse(status_code=422, content={"detail": "设置参数无效"})
        return JSONResponse(status_code=422, content={"detail": [
            {key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()
        ]})

    api = APIRouter(prefix=API_PREFIX, dependencies=[Depends(require_local_origin), Depends(require_write_session)])
    for router in (health.router, projects.router, settings.router, schedules.router, collect.router,
                   export.router, archives.router, audit.router, leaderboard.router, updater.router, research.router,
                   llm.router, obsidian.router, search.router, workspace.router):
        api.include_router(router)
    application.include_router(api)
    if web_dir is not None:
        application.router.routes.append(DesktopWebMount(web_dir))
    return application


app = create_app()

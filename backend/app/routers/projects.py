from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.audit.models import AiAudit
from app.audit.recording import RunRecorder
from app.extractor.refinement import record_with_rule_metrics, refine_record
from app.fetching import FetchError
from app.link_checks import verify_project_links
from app.local_time import validate_day
from app.manual_ingest import build_manual_record
from app.provenance_gate import ProvenanceError
from app.routers.dependencies import Repo, SettingsDep
from app.routers.updater import require_local_update_origin
from app.schemas import (
    ContentSection,
    CurationPatch,
    DeletedResponse,
    IntelligenceRecord,
    LinkCheckResponse,
    ManualProject,
    ProjectsResponse,
    ProjectSort,
    RegionScope,
)

router = APIRouter(prefix="/projects")


@router.get("")
def list_projects(
    repository: Repo,
    region: RegionScope = "all",
    topic: str = "",
    q: str = "",
    only_active: Annotated[Literal["true", "false"], Query(alias="onlyActive")] = "false",
    sort: ProjectSort = "updated",
    date: str | None = None,
    dates: str | None = None,
    section: ContentSection = "all",
) -> ProjectsResponse:
    try:
        days = sorted({validate_day(value.strip()) for value in (
            ([date] if date is not None else []) + (dates.split(",") if dates else [])
        )}, reverse=True)
    except ValueError:
        raise HTTPException(422, detail="日期须为有效的 YYYY-MM-DD") from None
    return repository.list_projects(
        region=region, topic=topic, q=q, only_active=only_active == "true", sort=sort, dates=days, section=section,
    )


@router.post("/manual", dependencies=[Depends(require_local_update_origin)])
def create_manual_project(
    payload: ManualProject, request: Request, repository: Repo, settings: SettingsDep
) -> IntelligenceRecord:
    config = settings.read()
    job_id = f"manual-{repository.clock():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}"
    recorder = RunRecorder(job_id, repository.audit, repository.snapshots, config)
    with repository.db.transaction(write=True) as db:
        repository.audit.start(db, job_id, "manual", "all" if payload.region == "auto" else payload.region,
                               recorder.redactor.url(payload.url))
    saved = None
    audit = None
    try:
        record, captures = build_manual_record(payload, config, request.app.state.outbound_transport, recorder=recorder)
        record = record_with_rule_metrics(record, captures)
        audit = AiAudit(project_id=record.id, project_name=record.name)
        record = refine_record(
            record, captures, config, repository.snapshots, request.app.state.model_transport, audit=audit,
        )
        saved = repository.upsert_project(record, captures=captures, run=recorder.with_project(audit))
        return saved
    except (FetchError, ProvenanceError) as error:
        if audit:
            recorder.rejected_project(audit, str(error))
        raise HTTPException(422, detail=recorder.redactor.text(str(error))) from None
    finally:
        with repository.db.transaction(write=True) as db:
            repository.audit.finish(db, job_id, "done" if saved else "failed")
        repository.finish_archives(job_id, success=saved is not None)


@router.get("/{project_id}")
def get_project(project_id: str, repository: Repo) -> IntelligenceRecord:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(404, detail="项目不存在")
    return project


@router.post("/{project_id}/verify-links")
def verify_links(project_id: str, request: Request, repository: Repo, settings: SettingsDep) -> LinkCheckResponse:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(404, detail="项目不存在")
    return verify_project_links(project, settings.read(), repository.snapshots, request.app.state.outbound_transport)


@router.patch("/{project_id}/curation")
def patch_curation(project_id: str, payload: CurationPatch, repository: Repo) -> IntelligenceRecord:
    project = repository.patch_curation(project_id, payload)
    if project is None:
        raise HTTPException(404, detail="项目不存在")
    return project


@router.delete("/{project_id}")
def delete_project(project_id: str, repository: Repo) -> DeletedResponse:
    if not repository.delete_project(project_id):
        raise HTTPException(404, detail="项目不存在")
    return DeletedResponse(id=project_id)

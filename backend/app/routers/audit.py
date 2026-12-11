from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.audit.models import AuditDetail, AuditRuns, ProjectAudit, RawSnapshot
from app.audit.store import Redactor
from app.provenance_gate import ProvenanceError, sha256_text, validate_source_url
from app.routers.archives import requested_day
from app.routers.dependencies import Repo, SettingsDep

router = APIRouter()


@router.get("/audit/runs")
def list_runs(repository: Repo, date: str | None = None) -> AuditRuns:
    return AuditRuns(items=repository.audit.runs(requested_day(date) if date is not None else ""))


@router.get("/audit/runs/{job_id}")
def get_run(job_id: str, repository: Repo) -> AuditDetail:
    result = repository.audit.detail(job_id)
    if result is None:
        raise HTTPException(404, detail="运行记录不存在")
    return result


@router.get("/projects/{project_id}/audit")
def get_project_audit(project_id: str, repository: Repo, settings: SettingsDep) -> ProjectAudit:
    project = repository.get_project(project_id)
    if project is None:
        raise HTTPException(404, detail="项目不存在")
    result = repository.audit.project(project)
    return ProjectAudit.model_validate(Redactor(settings.read()).data(result.model_dump()))


@router.get("/snapshots/raw")
def read_raw(
    url: str, repository: Repo, settings: SettingsDep,
    sha256: Annotated[str | None, Query(pattern=r"^[A-Fa-f0-9]{64}$")] = None,
) -> RawSnapshot:
    try:
        validate_source_url(url)
        raw = repository.snapshots.read_captures(url, raw=True)
        revisions = raw if raw or sha256 is not None else repository.snapshots.read_captures(url)
    except ProvenanceError:
        raise HTTPException(404, detail="本地快照不存在或无法读取") from None
    if not revisions:
        raise HTTPException(404, detail="本地快照不存在")
    if sha256 is None:
        content = revisions[-1]
        digest = sha256_text(content)
    else:
        digest = sha256.lower()
        content = next((item for item in reversed(revisions) if sha256_text(item) == digest), None)
        if content is None:
            raise HTTPException(404, detail="未找到与本次抓取指纹一致的原文快照")
    redactor = Redactor(settings.read())
    return RawSnapshot(
        url=redactor.url(url), snapshot_path=repository.snapshots.path_for(url, raw=bool(raw)),
        revision_count=len(revisions), latest_text=redactor.text(content),
        snapshot_match="exact" if sha256 else "latest", snapshot_sha256=digest,
    )

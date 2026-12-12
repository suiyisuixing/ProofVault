from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError

from app.analytics.due_diligence import DiligenceReport
from app.audit.store import Redactor
from app.fetching import FetchError
from app.provenance_gate import ProvenanceError
from app.schemas import ExportResponse
from app.workspace.batch_models import BatchHistoryItem, BatchImport, BatchReport, BatchRetry, MAX_INPUT_BYTES
from app.workspace.batches import BatchInProgress, BatchMissing
from app.workspace.brief import batch_brief, single_brief
from app.workspace.example_data import example_reports
from app.workspace.models import DiligenceRequest, Entry, TrackingPatch, Watchlist
from app.workspace.service import ExportOutdated, ProjectMissing, Workspace, WorkspaceBusy

def prevent_caching(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/workspace", dependencies=[Depends(prevent_caching)])


def workspace(request: Request) -> Workspace:
    return request.app.state.workspace


def report_view(entry: Entry) -> Entry:
    if not entry.report:
        return entry
    report = DiligenceReport.model_validate(entry.report)
    return entry.model_copy(update={"report": report.model_dump(mode="json", by_alias=True)})


@router.post("/diligence")
def diligence(payload: DiligenceRequest, request: Request) -> Entry:
    try:
        return report_view(workspace(request).diligence(payload))
    except ProjectMissing:
        raise HTTPException(404, "项目不存在") from None
    except FetchError:
        raise HTTPException(502, "公开来源暂不可用，未生成新的尽调快照") from None
    except ProvenanceError:
        raise HTTPException(422, "该来源未提供可保存的公开证据") from None
    except ValueError:
        raise HTTPException(422, "请输入支持的公开链接（GitHub、Gitee、arXiv、Devpost、微信公众号文章）或可区分的获奖作品名称") from None


@router.get("/examples")
def examples() -> dict[str, list[DiligenceReport]]:
    return {"items": example_reports()}


@router.post("/batches", status_code=202)
async def submit_batch(request: Request) -> BatchReport:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > ((MAX_INPUT_BYTES + 2) // 3) * 4 + 512_000:
            raise HTTPException(413, "名单附件不能超过 20 MiB")
        body.extend(chunk)
    try:
        payload = BatchImport.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "请输入名单文本或受支持的附件") from None
    from starlette.concurrency import run_in_threadpool
    try:
        return await run_in_threadpool(workspace(request).batches.submit, payload)
    except (ValueError, ProvenanceError) as error:
        raise HTTPException(422, str(error)) from None


@router.get("/batches")
def batch_history(request: Request) -> dict[str, list[BatchHistoryItem]]:
    return {"items": workspace(request).batches.history()}


@router.post("/batches/{key}/retry", status_code=202)
def retry_batch(key: str, payload: BatchRetry, request: Request) -> BatchReport:
    try:
        return workspace(request).batches.retry(key, payload)
    except BatchMissing:
        raise HTTPException(404, "找不到原批次") from None
    except BatchInProgress:
        raise HTTPException(409, "原批次仍在运行，请等待其完成") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@router.get("/batches/{key}")
def batch_entry(key: str, request: Request) -> BatchReport:
    result = workspace(request).batches.get(key)
    if not result:
        raise HTTPException(404, "找不到已保存的批量名单")
    return result


@router.get("/batches/{key}/brief", response_model_exclude_none=True)
def export_batch_brief(key: str, request: Request) -> ExportResponse:
    batch = batch_entry(key, request)
    if batch.status != "done":
        raise HTTPException(409, "名单仍在核验，请稍后导出")
    redactor = Redactor(workspace(request).repository.settings.read())
    cleaned = BatchReport.model_validate(redactor.data(batch.model_dump(mode="json", by_alias=True)))
    return ExportResponse(filename="ProofVault_名单穿透核验总表.html", mime_type="text/html", content=batch_brief(cleaned))


@router.get("/projects/{key}")
def entry(key: str, request: Request) -> Entry:
    try:
        return report_view(workspace(request).entry(key))
    except ProjectMissing:
        raise HTTPException(404, "项目不存在") from None


@router.patch("/projects/{key}/tracking")
def patch(key: str, payload: TrackingPatch, request: Request) -> Entry:
    try:
        return report_view(workspace(request).patch(key, payload))
    except ProjectMissing:
        raise HTTPException(404, "项目不存在") from None


@router.get("/projects/{key}/memo", response_model_exclude_none=True)
def memo(key: str, request: Request, includeNotes: bool = False, expectedCapturedAt: str = "",
         notesRevision: int | None = None) -> ExportResponse:
    try:
        body = workspace(request).memo(key, includeNotes, expected_capture=expectedCapturedAt,
                                       notes_revision=notesRevision)
    except ProjectMissing:
        raise HTTPException(404, "请先生成技术尽调底稿") from None
    except ExportOutdated:
        raise HTTPException(409, "报告或私人笔记已更新，重新打开项目后再导出") from None
    return ExportResponse(filename="ProofVault_项目技术尽调.md", mime_type="text/markdown", content=body)


@router.get("/projects/{key}/brief", response_model_exclude_none=True)
def export_project_brief(key: str, request: Request, expectedCapturedAt: str = "") -> ExportResponse:
    service = workspace(request)
    try:
        entry = service.entry(key)
    except ProjectMissing:
        raw = next((report.model_dump(mode="json", by_alias=True) for report in example_reports() if report.key == key), None)
    else:
        raw = entry.report
    if not raw:
        raise HTTPException(404, "请先生成项目尽调报告")
    if expectedCapturedAt and raw.get("capturedAt") != expectedCapturedAt:
        raise HTTPException(409, "报告已更新，重新打开项目后再导出")
    cleaned = DiligenceReport.model_validate(Redactor(service.repository.settings.read()).data(raw))
    return ExportResponse(filename="ProofVault_项目调查简报.html", mime_type="text/html", content=single_brief(cleaned))


@router.get("/watchlist")
def watchlist(request: Request) -> Watchlist:
    return Watchlist(items=[report_view(item) for item in workspace(request).store.watched()])


@router.post("/watchlist/refresh")
def refresh(request: Request) -> Watchlist:
    try:
        result = workspace(request).refresh()
        return Watchlist(items=[report_view(item) for item in result.items], errors=result.errors)
    except WorkspaceBusy:
        raise HTTPException(409, "盯盘复测正在运行") from None

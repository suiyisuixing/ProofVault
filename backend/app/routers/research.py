import base64
import json
from io import BytesIO
from typing import Annotated, Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.analytics.award_state import vitality_label
from app.audit.snapshot_preview import SnapshotPreview, paginate, text_preview
from app.audit.store import Redactor
from app.provenance_gate import ProvenanceError
from app.research.models import ResearchResponse
from app.research.service import ResearchBusy, ResearchService
from app.routers.dependencies import SettingsDep
from app.schemas import ExportResponse
from app.workspace.example_data import example_blob

router = APIRouter(prefix="/research")


def get_research(request: Request) -> ResearchService:
    return request.app.state.research


def redacted(response: ResearchResponse, store: SettingsDep) -> ResearchResponse:
    redactor = Redactor(store.read())
    return ResearchResponse.model_validate(redactor.data(response.model_dump(by_alias=True)))


@router.get("")
def state(request: Request, settings: SettingsDep) -> ResearchResponse:
    return redacted(get_research(request).state(probe=True), settings)


@router.post("/refresh")
def refresh(request: Request, settings: SettingsDep) -> ResearchResponse:
    try:
        return redacted(get_research(request).refresh(settings.read()), settings)
    except ResearchBusy:
        raise HTTPException(409, detail="正在更新投研信源，请等待本轮完成") from None


def archived_bytes(request: Request, sha256: str) -> bytes:
    try:
        data = get_research(request).snapshots.read_blob(sha256)
        if data is None:
            data = example_blob(sha256)
    except ProvenanceError:
        raise HTTPException(404, detail="找不到可核验的原始快照") from None
    if data is None:
        raise HTTPException(404, detail="找不到可核验的原始快照")
    return data


@router.get("/snapshots/{sha256}")
def snapshot(request: Request, sha256: str) -> Response:
    data = archived_bytes(request, sha256)
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="proofvault-{sha256[:12]}.bin"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
    })


@router.get("/snapshots/{sha256}/preview")
def preview_snapshot(
    request: Request, response: Response, sha256: str, settings: SettingsDep,
    mime_type: Annotated[str, Query(alias="mimeType", max_length=200)] = "",
    offset: Annotated[int, Query(ge=0, le=30_000_000)] = 0,
) -> SnapshotPreview:
    raw = archived_bytes(request, sha256)
    text, kind = text_preview(raw, "", mime_type.split(";", 1)[0].strip().lower())
    response.headers["Cache-Control"] = "no-store"
    return paginate(sha256, Redactor(settings.read()).text(text), kind, offset)


def markdown_text(value: str) -> str:
    return " ".join(value.split()).replace("<", "&lt;").replace(">", "&gt;")


def render_report(report: ResearchResponse) -> str:
    lines = ["# ProofVault 投研证据索引", ""]
    statuses = {"confirmed": "正式获奖", "provisional": "拟授奖公示", "lead": "早期线索"}
    for item in report.items:
        signals = item.signals
        lines.extend((
            f"## {markdown_text(item.title)}",
            f"- 状态 · {statuses[item.status]}",
            f"- 首次捕获 · {item.captured_at}",
        ))
        if item.event:
            lines.append(f"- 赛事及结果 · {markdown_text(' / '.join(x for x in (item.event, item.edition, item.track, item.tier) if x))}")
        if item.award_date:
            lines.append(f"- 获奖日 · {item.award_date}")
        if item.published_at:
            lines.append(f"- 公告或原文发布日 · {item.published_at}")
        lines.append(f"- {vitality_label(signals.vitality)}")
        if signals.latest_release_at:
            lines.append(f"- 最近观测发版 · {signals.latest_release_at}")
        stats = (
            ("近 30 日提交", signals.commit_count_30d),
            ("近 90 日有提交的周数", signals.active_weeks_90d),
        )
        if signals.observed_at or signals.activity_limits:
            for label, value in stats:
                lines.append(f"- {label} · {value if value is not None else '待观测'}")
        if signals.activity_limits:
            lines.append(f"- 观测限制 · {markdown_text('；'.join(signals.activity_limits))}")
        if item.description:
            lines.append(markdown_text(item.description))
        stars = "待核实" if signals.stars is None else str(signals.stars)
        delta_24h = "无可用基线" if signals.delta_24h is None else str(signals.delta_24h)
        delta_7d = "无可用基线" if signals.delta_7d is None else str(signals.delta_7d)
        lines.append(f"- Stars {stars} · 24h {delta_24h} · 7d {delta_7d} · 证据 {signals.evidence_count}/4")
        lines.append(f"- 观测时间 {signals.observed_at or '待核实'} · 最近提交 {signals.latest_commit_at or '待核实'} · 协议 {signals.license or '待核实'}")
        for proof in item.evidence:
            lines.extend((
                f"- {markdown_text(proof.label)} · <{proof.url}> · {proof.anchor or '全文'}",
                f"  - SHA-256 `{proof.sha256}` · 抓取时刻 {proof.fetched_at} · HTTP {proof.http_status}",
            ))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


@router.get("/export", response_model_exclude_none=True)
def export(request: Request, settings: SettingsDep, format: Literal["markdown", "zip"] = "markdown") -> ExportResponse:
    service = get_research(request)
    report = redacted(service.state(), settings)
    content = render_report(report)
    if format == "markdown":
        return ExportResponse(filename="ProofVault_投研证据.md", mime_type="text/markdown", content=content)
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("ProofVault_投研证据.md", content)
        archive.writestr("research-evidence.json", json.dumps(report.model_dump(by_alias=True), ensure_ascii=False, indent=2))
    return ExportResponse(filename="ProofVault_投研证据.zip", mime_type="application/zip",
                          content=base64.b64encode(stream.getvalue()).decode("ascii"), encoding="base64")

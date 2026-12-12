import base64
import csv
import json
from dataclasses import dataclass
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException

from app.archives.rendering import render_csv, render_markdown
from app.archives.service import ArchiveBatch, ArchiveScope, latest_projects, nested_markdown, render_day
from app.audit.models import AuditDetail
from app.audit.store import Redactor
from app.db.repository import Repository
from app.routers.dependencies import Repo
from app.schemas import ContentSection, ExportRequest, ExportResponse, IntelligenceRecord, OutputLanguage

router = APIRouter()
EMPTY_SELECTION = "当前筛选范围内没有可导出的项目"


def record_json(record: IntelligenceRecord) -> dict:
    return record.model_dump(mode="json", by_alias=True)


@dataclass
class DayExport:
    date: str
    batches: list[ArchiveBatch]
    remaining: list[IntelligenceRecord]
    audits: list[AuditDetail]
    language: OutputLanguage
    expanded: bool
    section: ContentSection

    def projects(self) -> list[IntelligenceRecord]:
        return [*latest_projects(self.batches), *self.remaining]

    def markdown(self, with_audit: bool) -> str:
        return render_day(self.date, self.projects(), self.audits if with_audit else [],
                          language=self.language, opened=self.expanded, section=self.section,
                          evidence_records=[record for batch in self.batches for record in batch.records] + self.remaining)

    def audit_json(self) -> list[dict]:
        return [audit.model_dump(mode="json", by_alias=True) for audit in self.audits]


def build_sections(payload: ExportRequest, repository: Repository, scope: ArchiveScope) -> list[DayExport]:
    selected = scope.project_ids
    days = payload.dates
    if not days:
        records = repository.projects_for_export(payload.project_ids)
        with repository.db.transaction() as db:
            archived_days = {
                row[0] for row in db.execute(
                    """SELECT DISTINCT local_date FROM archive_run_projects WHERE
                       ? = 0 OR project_id IN (SELECT value FROM json_each(?))""",
                    (len(selected), json.dumps(list(selected))),
                )
            }
        project_days = {
            repository.local_day(stamp) for record in records for stamp in (record.created_at, record.updated_at)
        }
        days = sorted((archived_days | project_days) - {""}, reverse=True)
    if not days and payload.format == "zip":
        days = [repository.clock().date().isoformat()]

    sections = []
    settings = repository.settings.read()
    for day in days:
        day_batches = repository.archives.batches(day)
        batches, _ = repository.archives.select(day_batches, scope)
        remaining = []
        # Explicit archive selections must contain exactly the frozen projects in the reader.
        # Grouping the live library (or a legacy day with no archive) still includes dated projects.
        if not payload.dates or (not day_batches and not scope.software_only):
            archived = {record.id for batch in day_batches for record in batch.records}
            remaining = [record for record in repository.list_projects(dates=[day], region=scope.region).items
                         if record.id not in archived and scope.matches(record)]
        if scope.software_only and not batches and not remaining:
            continue
        audits = repository.audit.details_for_day(day) if payload.include_audit_trail or payload.format == "zip" else []
        audits = repository.archives.relevant_audits(audits, batches, filtered=scope.filtered)
        sections.append(DayExport(day, batches, remaining, audits, settings.output_language,
                                  settings.audit_default_expanded, payload.section))
    if scope.software_only and not sections:
        raise HTTPException(status_code=422, detail=EMPTY_SELECTION)
    return sections


def csv_for_days(sections: list[DayExport]) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output)
    header = next(csv.reader(StringIO(render_csv([]).lstrip("\ufeff"))))
    writer.writerow(["日期", *header])
    for chapter in sections:
        rows = csv.reader(StringIO(render_csv(chapter.projects()).lstrip("\ufeff")))
        next(rows)
        writer.writerows((chapter.date, *row) for row in rows)
    return "\ufeff" + output.getvalue()


def zip_for_days(sections: list[DayExport], include_summary: bool, redactor: Redactor) -> str:
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for item in sections:
            day = item.date
            archive.writestr(f"{day}_ProofVault_情报归档.md", redactor.text(item.markdown(include_summary)))
            archive.writestr(
                f"{day}_爬取与AI审计证据.json",
                json.dumps({"date": day, "items": redactor.data(item.audit_json())}, ensure_ascii=False, indent=2),
            )
        archive.writestr("summary.csv", redactor.text(csv_for_days(sections)))
    return base64.b64encode(stream.getvalue()).decode("ascii")


@router.post("/export", response_model_exclude_unset=True)
def export_projects(payload: ExportRequest, repository: Repo) -> ExportResponse:
    settings = repository.settings.read()
    redactor = Redactor(settings)
    today = repository.clock().date().isoformat()
    scope = ArchiveScope(payload.section, payload.region,
                         tuple(payload.sections) if payload.sections is not None else None,
                         frozenset() if payload.dates else frozenset(payload.project_ids),
                         early_research=payload.early_research, software_only=payload.software_only,
                         documentation_repos=repository.documentation_repos() if payload.early_research else frozenset())
    by_date = bool(payload.dates or payload.group_by_date or payload.include_audit_trail)
    if payload.format == "zip":
        content = zip_for_days(build_sections(payload, repository, scope), payload.include_audit_trail, redactor)
        return ExportResponse(filename=f"ProofVault_多日情报归档_{today}.zip", mime_type="application/zip",
                              content=content, encoding="base64")

    if by_date:
        chapters = build_sections(payload, repository, scope)
        if payload.format == "markdown":
            lines = ["# ProofVault 多日情报归档", ""]
            for item in chapters:
                lines.extend(nested_markdown(item.markdown(payload.include_audit_trail), 1))
                lines.append("")
            extension, mime_type, content = "md", "text/markdown", "\n".join(lines)
        elif payload.format == "csv":
            extension, mime_type, content = "csv", "text/csv", csv_for_days(chapters)
        else:
            extension, mime_type = "json", "application/json"
            content = json.dumps([
                {
                    "date": item.date,
                    "runs": [batch.summary.model_dump(mode="json", by_alias=True) for batch in item.batches],
                    "projects": [record_json(record) for record in item.projects()],
                    **({"audit": item.audit_json()} if payload.include_audit_trail else {}),
                } for item in chapters
            ], ensure_ascii=False, indent=2)
    else:
        records = [record for record in repository.projects_for_export(payload.project_ids)
                   if scope.matches(record)]
        if payload.software_only and not records:
            raise HTTPException(status_code=422, detail=EMPTY_SELECTION)
        if payload.format == "markdown":
            extension, mime_type, content = "md", "text/markdown", render_markdown(
                records, language=settings.output_language, opened=settings.audit_default_expanded,
            )
        elif payload.format == "csv":
            extension, mime_type, content = "csv", "text/csv", render_csv(records, include_notes=True)
        else:
            extension, mime_type = "json", "application/json"
            content = json.dumps([record_json(record) for record in records], ensure_ascii=False, indent=2)

    # The original three-key wire response is preserved for legacy callers.
    encoding = {"encoding": "utf-8"} if payload.model_fields_set & {"dates", "group_by_date", "include_audit_trail"} else {}
    return ExportResponse(
        filename=f"ProofVault_情报简报_{today}.{extension}", mime_type=mime_type,
        content=redactor.text(content), **encoding,
    )

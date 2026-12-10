import base64
import csv
import json
from dataclasses import dataclass
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter

from app.archives.rendering import render_csv, render_markdown
from app.archives.service import ArchiveBatch, latest_projects, nested_markdown, render_day
from app.audit.models import AuditDetail
from app.audit.store import Redactor
from app.db.repository import Repository
from app.routers.dependencies import Repo
from app.schemas import ContentSection, ExportRequest, ExportResponse, IntelligenceRecord, OutputLanguage

router = APIRouter()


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


def matches_export_scope(record: IntelligenceRecord, payload: ExportRequest) -> bool:
    return ((payload.section == "all" or record.section == payload.section)
            and (payload.region == "all" or record.region == payload.region))


def build_sections(payload: ExportRequest, repository: Repository) -> list[DayExport]:
    selected = set(payload.project_ids) if not payload.dates else set()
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
        batches = []
        seen = set()
        for batch in repository.archives.batches(day):
            records = [record for record in batch.records
                       if (not selected or record.id in selected) and matches_export_scope(record, payload)]
            if records:
                batches.append(ArchiveBatch(batch.summary, records, batch.positions))
                seen.update(record.id for record in records)
        remaining = [record for record in repository.list_projects(
            dates=[day], section=payload.section, region=payload.region,
        ).items
                     if record.id not in seen and (not selected or record.id in selected)]
        audits = repository.audit.details_for_day(day) if payload.include_audit_trail or payload.format == "zip" else []
        audits = repository.archives.relevant_audits(audits, batches, payload.section)
        sections.append(DayExport(day, batches, remaining, audits, settings.output_language,
                                  settings.audit_default_expanded, payload.section))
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
                json.dumps({"date": day, "items": item.audit_json()}, ensure_ascii=False, indent=2),
            )
        archive.writestr("summary.csv", redactor.text(csv_for_days(sections)))
    return base64.b64encode(stream.getvalue()).decode("ascii")


@router.post("/export", response_model_exclude_unset=True)
def export_projects(payload: ExportRequest, repository: Repo) -> ExportResponse:
    settings = repository.settings.read()
    redactor = Redactor(settings)
    today = repository.clock().date().isoformat()
    by_date = bool(payload.dates or payload.group_by_date or payload.include_audit_trail)
    if payload.format == "zip":
        content = zip_for_days(build_sections(payload, repository), payload.include_audit_trail, redactor)
        return ExportResponse(filename=f"ProofVault_多日情报归档_{today}.zip", mime_type="application/zip",
                              content=content, encoding="base64")

    if by_date:
        chapters = build_sections(payload, repository)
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
                   if matches_export_scope(record, payload)]
        if payload.format == "markdown":
            extension, mime_type, content = "md", "text/markdown", render_markdown(
                records, language=settings.output_language, opened=settings.audit_default_expanded,
            )
        elif payload.format == "csv":
            extension, mime_type, content = "csv", "text/csv", render_csv(records)
        else:
            extension, mime_type = "json", "application/json"
            content = json.dumps([record_json(record) for record in records], ensure_ascii=False, indent=2)

    # The original three-key wire response is preserved for legacy callers.
    encoding = {"encoding": "utf-8"} if payload.model_fields_set & {"dates", "group_by_date", "include_audit_trail"} else {}
    return ExportResponse(
        filename=f"ProofVault_情报简报_{today}.{extension}", mime_type=mime_type,
        content=redactor.text(content), **encoding,
    )

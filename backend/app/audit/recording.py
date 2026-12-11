import json
from datetime import UTC, datetime
from functools import partial
from urllib.parse import parse_qs, urlsplit

from app.audit.models import AiAudit, AuditPhase, UrlLog
from app.audit.store import AuditStore, Redactor, RunProject, url_key
from app.config import Settings
from app.fetching import REDIRECT_STATUSES, FetchError, FetchedDocument, PublicFetcher
from app.manual_ingest import extract_html, extract_pdf
from app.provenance_gate import SnapshotStore, iso_utc, sha256_text


def discover_query(url: str) -> str:
    parts = urlsplit(url)
    params = parse_qs(parts.query)
    for field in ("q", "query", "search_query"):
        if params.get(field):
            return params[field][0]
    if parts.hostname == "github.com" and parts.path == "/trending":
        return "github trending"
    if parts.hostname == "gitee.com" and parts.path == "/explore":
        return "gitee explore"
    return ""


def raw_document_text(document: FetchedDocument) -> str:
    if document.content_type == "application/pdf" or document.body.startswith(b"%PDF-"):
        return extract_pdf(document).text
    if document.content_type in {"text/html", "application/xhtml+xml"}:
        page = extract_html(document)
        return "\n\n".join(dict.fromkeys(item for item in (page.title, page.description, page.text) if item))
    if document.content_type.startswith("text/") or document.content_type in {
        "application/json", "application/xml", "application/rss+xml", "application/atom+xml",
    }:
        body = document.body.decode(document.encoding or "utf-8", errors="replace")
        if urlsplit(document.url).hostname == "api.github.com" and document.content_type == "application/json":
            data = json.loads(body)
            if isinstance(data, dict) and data.get("private"):
                raise FetchError("GitHub 响应包含非公开仓库资料")
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                public = [row for row in data["items"] if not isinstance(row, dict) or not row.get("private")]
                if len(public) != len(data["items"]):
                    body = json.dumps(data | {"items": public}, ensure_ascii=False)
        return body
    return ""


class RunRecorder:
    def __init__(self, job_id: str, store: AuditStore, snapshots: SnapshotStore, settings: Settings):
        self.job_id = job_id
        self.store = store
        self.snapshots = snapshots
        self.redactor = Redactor(settings)

    def fetcher(self, fetcher: PublicFetcher, phase: AuditPhase) -> PublicFetcher:
        return fetcher.observed(partial(self.record_fetch, phase))

    def found(self, urls: list[str]) -> None:
        self.store.found(self.job_id, urls)

    def reject(self, phase: AuditPhase, url: str, reason: str) -> None:
        self.store.reject(self.job_id, phase, url, self.redactor.text(reason))

    def record_fetch(
        self, phase: AuditPhase, requested: str, document: FetchedDocument | None,
        error: FetchError | None, duration_ms: int,
    ) -> None:
        snapshot = ""
        digest = ""
        url = self.redactor.url(document.url if document else requested)
        query = discover_query(requested) if phase == "discover" else ""
        if document and document.http_code in REDIRECT_STATUSES:
            code, stamp, size = document.http_code, document.fetched_at, 0
            outcome, reason = "accepted", f"HTTP {code} · 重定向"
        elif document:
            code, size, stamp = document.http_code, len(document.body), document.fetched_at
            try:
                text = raw_document_text(document)
                if not text.strip():
                    raise FetchError("响应没有可存档的文本")
                stored = self.redactor.text(text)
                snapshot = self.snapshots.save_snapshot(url, stored, raw=True)
                digest = sha256_text(stored)
                outcome, reason = "accepted", f"{code} {document.reason} · 快照已落盘"
            except (ValueError, RecursionError, LookupError) as exc:
                outcome, reason = "rejected", str(exc)
        else:
            code, size, stamp = (error.status_code or 0) if error else 0, 0, iso_utc(datetime.now(UTC))
            outcome, reason = "rejected", str(error) if error else "未取得网络响应"
        self.store.log_url(
            self.job_id, url_key(requested),
            UrlLog(phase=phase, url=url, http_code=code, outcome=outcome, bytes=size, duration_ms=duration_ms,
                   reason=self.redactor.text(reason), snapshot_path=snapshot, snapshot_sha256=digest, fetched_at=stamp),
            self.redactor.text(query),
        )

    def with_project(self, audit: AiAudit) -> RunProject:
        public = AiAudit.model_validate(self.redactor.data(audit.model_dump()))
        return RunProject(self.job_id, self.store.clock(), public, self.redactor)

    def rejected_project(self, audit: AiAudit, reason: str) -> None:
        audit.note = (audit.note + "\n最终入库校验未通过 · " + reason).strip()
        public = AiAudit.model_validate(self.redactor.data(audit.model_dump()))
        with self.store.db.transaction(write=True) as db:
            self.store.add_ai(db, self.job_id, public)

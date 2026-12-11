import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from app.config import Settings
from app.fetching import FetchError, FetchedDocument, PublicFetcher, open_fetcher
from app.manual_ingest import extract_page
from app.provenance_gate import ProvenanceError, SnapshotStore, iso_utc, normalize_text
from app.schemas import IntelligenceRecord, LinkCheckItem, LinkCheckResponse, SourceEvidence


def check_readable(document: FetchedDocument) -> None:
    media = document.content_type
    if media == "application/json" or media.endswith("+json"):
        try:
            if not json.loads(document.body):
                raise ValueError
        except (ValueError, RecursionError):
            raise FetchError("来源没有可读的 JSON 正文") from None
    elif media in {"application/xml", "text/xml"} or (media.endswith("+xml") and media != "application/xhtml+xml"):
        if b"<!DOCTYPE" in document.body.upper():
            raise FetchError("来源正文的 XML 格式无法安全读取")
        try:
            root = ElementTree.fromstring(document.body)
        except ElementTree.ParseError:
            raise FetchError("来源没有可读的 XML 正文") from None
        if len(normalize_text(" ".join(root.itertext()))) < 10:
            raise FetchError("来源没有可读的 XML 正文")
    else:
        extract_page(document)


def check_source(
    source: SourceEvidence, fetcher: PublicFetcher, snapshots: SnapshotStore, github_token: str,
) -> LinkCheckItem:
    try:
        revisions = snapshots.read_captures(source.url, raw=True) or snapshots.read_captures(source.url)
        saved = bool(revisions and revisions[-1].strip())
    except ProvenanceError:
        saved = False

    code = 0
    is_github_api = urlsplit(source.url).hostname == "api.github.com"
    try:
        page = fetcher.get(source.url, github_token=github_token if is_github_api else "", api=is_github_api)
        code = page.http_code
        check_readable(page)
    except FetchError as error:
        code = error.status_code or code
        if code in {404, 410}:
            detail = f"{code} · 原链失效"
            if saved:
                detail += " · 本地快照可查"
        elif code:
            detail = f"{code} · 当前无法读取原文" if code == 200 else str(error)
        else:
            detail = str(error)
        return LinkCheckItem(url=source.url, alive=False, http_code=code, detail=detail, has_local_snapshot=saved)
    return LinkCheckItem(
        url=source.url, alive=True, http_code=code,
        detail=f"{code} {page.reason} · 原网页在线", has_local_snapshot=saved,
    )


def verify_project_links(
    record: IntelligenceRecord, settings: Settings, snapshots: SnapshotStore,
    transport: httpx.BaseTransport | None = None,
) -> LinkCheckResponse:
    token = settings.github_token.get_secret_value()
    with open_fetcher(settings, transport) as fetcher, ThreadPoolExecutor(max_workers=5) as workers:
        results = list(workers.map(lambda source: check_source(source, fetcher, snapshots, token), record.sources))
    alive = sum(result.alive for result in results)
    return LinkCheckResponse(
        project_id=record.id, checked_at=iso_utc(datetime.now(UTC)),
        alive_count=alive, dead_count=len(results) - alive, results=results,
    )

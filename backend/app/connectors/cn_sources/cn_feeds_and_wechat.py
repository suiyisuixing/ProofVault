"""Read unauthenticated public RSS, Atom, and JSON Feed evidence."""

import json
import re
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.cn_sources.wechat_public import canonical_wechat_url
from app.fetching import FetchError, FetchedDocument, PublicFetcher, validate_fetch_target
from app.provenance_gate import ProvenanceError, iso_utc, normalize_text
from app.research.repository_links import extract_repository_links
from app.research_feed_config import MAX_RESEARCH_FEEDS

FeedStatus = Literal["not_configured", "offline", "empty", "degraded", "ready"]
FeedSourceStatus = Literal["ready", "empty", "offline", "invalid", "timeout"]
FEED_ACCEPT = "application/rss+xml, application/atom+xml, application/feed+json, application/xml, text/xml, */*;q=0.5"
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 75
FEED_IO_TIMEOUT = 5.0
FEED_WALL_TIMEOUT = 7.0
ATOM = "{http://www.w3.org/2005/Atom}"
ARTICLE_QUERY_IDS = {
    "aid", "article_id", "articleid", "docid", "id", "itemid", "p", "post_id", "postid", "sid", "storyid",
}


@dataclass(frozen=True)
class FeedEntry:
    url: str
    title: str
    summary: str
    published_at: str
    document: FetchedDocument
    publisher: str = ""
    repository_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class FeedSourceResult:
    url: str
    final_url: str
    status: FeedSourceStatus
    http_status: int | None
    elapsed_ms: int
    items: tuple[FeedEntry, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class FeedPoll:
    status: FeedStatus
    items: tuple[FeedEntry, ...] = ()
    checked_at: str = ""
    succeeded: int = 0
    total: int = 0
    sources: tuple[FeedSourceResult, ...] = ()


def article_identity(url: str) -> str:
    wechat = canonical_wechat_url(url)
    parts = urlsplit(wechat or url)
    base = (parts.hostname or "").removeprefix("www.") + parts.path.rstrip("/")
    if wechat:
        return f"{base}?{parts.query}" if parts.query else base
    # Some publishers identify articles only through the query string (e.g. Solidot story?sid=...).
    try:
        ids = sorted((key.casefold(), value) for key, value in parse_qsl(parts.query, max_num_fields=64)
                     if key.casefold() in ARTICLE_QUERY_IDS and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value))
    except ValueError:
        ids = []
    return f"{base}?{urlencode(ids)}" if ids else base


def date_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        date = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return ""
    if date.tzinfo is None:
        return ""
    try:
        return iso_utc(date)
    except (ValueError, OverflowError):
        return ""


def xml_value(item: ElementTree.Element, *names: str) -> str:
    for name in names:
        if (node := item.find(name)) is not None:
            value = " ".join(node.itertext()).strip()
            if value:
                return value
    return ""


def xml_markup(item: ElementTree.Element, *names: str) -> str:
    for name in names:
        if (node := item.find(name)) is not None and ((node.text or "").strip() or len(node)):
            children = "".join(ElementTree.tostring(child, encoding="unicode") for child in node)
            # ElementTree prefixes Atom XHTML tags; the HTML link extractor expects a.
            return (node.text or "") + re.sub(r"(</?)[\w.-]+:(?=[A-Za-z])", r"\1", children)
    return ""


def article_entry(url: object, title: object, summary: object, published: object,
                  document: FetchedDocument, *, publisher: str, repository_text: object = "") -> FeedEntry | None:
    if not isinstance(url, str) or not isinstance(title, str) or not title.strip() or len(url) > 3000:
        return None
    try:
        parts = validate_fetch_target(urljoin(document.url, url.strip()))
    except (FetchError, ProvenanceError, ValueError):
        return None
    content = BeautifulSoup(summary[:64_000], "html.parser").get_text(" ", strip=True) if isinstance(summary, str) else ""
    link_content = "\n".join(value[:64_000] for value in (summary, repository_text) if isinstance(value, str))
    return FeedEntry(
        urlunsplit(parts._replace(fragment="")),
        normalize_text(title)[:160],
        normalize_text(content)[:4_000],
        date_text(published),
        document,
        normalize_text(publisher)[:120],
        extract_repository_links(link_content) if link_content.strip() else (),
    )


def hugging_face_rows(payload: list, url: str) -> list[tuple] | None:
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname != "huggingface.co"
            or parts.path != "/api/daily_papers"):
        return None
    rows = []
    for entry in payload[:MAX_ITEMS]:
        if not isinstance(entry, dict) or not isinstance(entry.get("paper"), dict):
            continue
        paper = entry["paper"]
        paper_id = paper.get("id")
        if not isinstance(paper_id, str) or not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", paper_id):
            continue
        repository = paper.get("githubRepo") or entry.get("githubRepo") or ""
        rows.append(("https://huggingface.co/papers/" + paper_id, paper.get("title") or entry.get("title"),
                     paper.get("summary") or entry.get("summary"), paper.get("publishedAt") or entry.get("publishedAt"),
                     repository))
    return rows


def parse_feed(document: FetchedDocument) -> tuple[FeedEntry, ...] | None:
    if len(document.body) > MAX_FEED_BYTES:
        return None
    try:
        text = document.body.decode(document.encoding or "utf-8-sig")
    except (UnicodeError, LookupError):
        return None
    rows = []
    publisher = ""
    if text.lstrip().startswith(("{", "[")):
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if isinstance(payload, list):
            rows = hugging_face_rows(payload, document.url)
            if rows is None:
                return None
            publisher = "Hugging Face Daily Papers"
        elif not isinstance(payload, dict):
            return None
        else:
            publisher = payload.get("title") if isinstance(payload.get("title"), str) else ""
            entries = payload.get("items")
            if not isinstance(entries, list):
                return None
            rows = [
                (entry.get("url") or entry.get("external_url"), entry.get("title"),
                 entry.get("content_text") or entry.get("summary") or entry.get("content_html"),
                 entry.get("date_published") or entry.get("date_modified"), entry.get("content_html"))
                for entry in entries[:MAX_ITEMS] if isinstance(entry, dict)
            ]
    else:
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
            return None
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            return None
        if root.tag == ATOM + "feed":
            publisher = xml_value(root, ATOM + "title")
            for node in root.findall(ATOM + "entry")[:MAX_ITEMS]:
                link = next((link.get("href", "") for link in node.findall(ATOM + "link")
                             if link.get("rel", "alternate") == "alternate" and link.get("href")), "")
                rows.append((link, xml_value(node, ATOM + "title"),
                             xml_markup(node, ATOM + "content", ATOM + "summary"),
                             xml_value(node, ATOM + "published", ATOM + "updated"),
                             xml_markup(node, ATOM + "summary")))
        elif root.tag == "rss" and (channel := root.find("channel")) is not None:
            publisher = xml_value(channel, "title")
            for node in root.findall("./channel/item")[:MAX_ITEMS]:
                rows.append((xml_value(node, "link"), xml_value(node, "title"),
                             xml_markup(node, "{http://purl.org/rss/1.0/modules/content/}encoded", "description"),
                             xml_value(node, "pubDate", "{http://purl.org/dc/elements/1.1/}date"),
                             xml_markup(node, "description")))
        else:
            return None
    deduped: dict[str, FeedEntry] = {}
    for url, title, summary, published, repository_text in rows:
        if item := article_entry(url, title, summary, published, document,
                                 publisher=publisher, repository_text=repository_text):
            identity = article_identity(item.url)
            existing = deduped.get(identity)
            if existing is None or item.published_at > existing.published_at:
                deduped[identity] = item
    return tuple(sorted(deduped.values(), key=lambda item: item.published_at, reverse=True))


def read_public_feed(fetcher: PublicFetcher, url: str) -> FeedSourceResult:
    started = monotonic()
    network = fetcher.fast_requests(connect=4, read=FEED_IO_TIMEOUT).limited(FEED_IO_TIMEOUT)
    try:
        doc = network.get(url, accept=FEED_ACCEPT)
        items = parse_feed(doc)
        status: FeedSourceStatus = "invalid" if items is None else "ready" if items else "empty"
        return FeedSourceResult(
            url, doc.url, status, doc.http_code, round((monotonic() - started) * 1000),
            items or (), "响应不是受支持的订阅格式" if items is None else "",
        )
    except FetchError as error:
        status = "timeout" if "超时" in str(error) else "offline"
        return FeedSourceResult(url, "", status, error.status_code, round((monotonic() - started) * 1000),
                                reason=str(error))


def poll_public_feeds(
    fetcher: PublicFetcher, urls: tuple[str, ...] | list[str], *, limit: int = 30,
    on_ready: Callable[[FeedSourceResult, tuple[FeedEntry, ...]], None] | None = None,
) -> FeedPoll:
    sources = list(dict.fromkeys(urls))[:MAX_RESEARCH_FEEDS]
    checked_at = iso_utc(datetime.now(UTC))
    if not sources:
        return FeedPoll("not_configured", checked_at=checked_at)

    entries: dict[str, FeedEntry] = {}
    limit = min(MAX_ITEMS, max(1, limit))
    reports: dict[int, FeedSourceResult] = {}
    quota, extra = divmod(limit, len(sources))

    def add(report: FeedSourceResult, items: Iterable[FeedEntry], maximum: int) -> None:
        picked = []
        for item in items:
            if len(entries) >= limit or len(picked) >= maximum:
                break
            key = article_identity(item.url)
            if key not in entries:
                entries[key] = item
                picked.append(item)
        if picked and on_ready is not None:
            on_ready(report, tuple(picked))

    # All selected sources start together. The aggregator does not wait on a wedged
    # resolver or socket once its wall clock budget expires.
    pool = ThreadPoolExecutor(max_workers=len(sources))
    futures = {pool.submit(read_public_feed, fetcher, url): index for index, url in enumerate(sources)}
    try:
        completed = as_completed(futures, timeout=FEED_WALL_TIMEOUT)
        while True:
            try:
                future = next(completed)
            except (TimeoutError, StopIteration):
                break
            index = futures[future]
            report = reports[index] = future.result()
            if on_ready is not None:
                add(report, report.items, max(1, quota + (index < extra)))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    ordered_reports = tuple(
        reports.get(index) or FeedSourceResult(url, "", "timeout", None, round(FEED_WALL_TIMEOUT * 1000),
                                              reason="单源采集超时")
        for index, url in enumerate(sources)
    )
    results = tuple(report for report in ordered_reports if report.status in {"ready", "empty"})
    # Fill unused reservations by alternating across sources, keeping the selected items deduplicated.
    for index in range(max((len(report.items) for report in results), default=0)):
        for report in results:
            add(report, report.items[index:index + 1], 1)
        if len(entries) >= limit:
            break
    status: FeedStatus = "ready"
    if not results:
        status = "offline"
    elif len(results) < len(sources):
        status = "degraded"
    elif not entries:
        status = "empty"
    ordered = tuple(sorted(entries.values(), key=lambda entry: entry.published_at, reverse=True))
    return FeedPoll(status, ordered, checked_at, len(results), len(sources), ordered_reports)

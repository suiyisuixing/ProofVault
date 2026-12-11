"""Read unauthenticated public RSS, Atom, and JSON Feed evidence."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.cn_sources.wechat_public import canonical_wechat_url
from app.fetching import FetchError, FetchedDocument, PublicFetcher, validate_fetch_target
from app.provenance_gate import ProvenanceError, iso_utc, normalize_text
from app.research_feed_config import MAX_RESEARCH_FEEDS

FeedStatus = Literal["not_configured", "offline", "empty", "degraded", "ready"]
FEED_ACCEPT = "application/rss+xml, application/atom+xml, application/feed+json, application/xml, text/xml, */*;q=0.5"
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 75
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


@dataclass(frozen=True)
class FeedPoll:
    status: FeedStatus
    items: tuple[FeedEntry, ...] = ()
    checked_at: str = ""
    succeeded: int = 0
    total: int = 0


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


def article_entry(url: object, title: object, summary: object, published: object,
                  document: FetchedDocument, *, publisher: str) -> FeedEntry | None:
    if not isinstance(url, str) or not isinstance(title, str) or not title.strip() or len(url) > 3000:
        return None
    try:
        parts = validate_fetch_target(urljoin(document.url, url.strip()))
    except (FetchError, ProvenanceError, ValueError):
        return None
    content = BeautifulSoup(summary[:64_000], "html.parser").get_text(" ", strip=True) if isinstance(summary, str) else ""
    return FeedEntry(
        urlunsplit(parts._replace(fragment="")),
        normalize_text(title)[:160],
        normalize_text(content)[:4_000],
        date_text(published),
        document,
        normalize_text(publisher)[:120],
    )


def parse_feed(document: FetchedDocument) -> tuple[FeedEntry, ...] | None:
    if len(document.body) > MAX_FEED_BYTES:
        return None
    try:
        text = document.body.decode(document.encoding or "utf-8-sig")
    except (UnicodeError, LookupError):
        return None
    rows = []
    publisher = ""
    if text.lstrip().startswith("{"):
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if not isinstance(payload, dict):
            return None
        publisher = payload.get("title") if isinstance(payload.get("title"), str) else ""
        entries = payload.get("items")
        if not isinstance(entries, list):
            return None
        rows = [
            (entry.get("url") or entry.get("external_url"), entry.get("title"),
             entry.get("content_text") or entry.get("summary") or entry.get("content_html"),
             entry.get("date_published") or entry.get("date_modified"))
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
                rows.append((link, xml_value(node, ATOM + "title"), xml_value(node, ATOM + "content", ATOM + "summary"),
                             xml_value(node, ATOM + "published", ATOM + "updated")))
        elif root.tag == "rss" and (channel := root.find("channel")) is not None:
            publisher = xml_value(channel, "title")
            for node in root.findall("./channel/item")[:MAX_ITEMS]:
                rows.append((xml_value(node, "link"), xml_value(node, "title"),
                             xml_value(node, "{http://purl.org/rss/1.0/modules/content/}encoded", "description"),
                             xml_value(node, "pubDate", "{http://purl.org/dc/elements/1.1/}date")))
        else:
            return None
    deduped: dict[str, FeedEntry] = {}
    for row in rows:
        if item := article_entry(*row, document, publisher=publisher):
            identity = article_identity(item.url)
            existing = deduped.get(identity)
            if existing is None or item.published_at > existing.published_at:
                deduped[identity] = item
    return tuple(sorted(deduped.values(), key=lambda item: item.published_at, reverse=True))


def poll_public_feeds(fetcher: PublicFetcher, urls: tuple[str, ...] | list[str], *,
                      limit: int = 30) -> FeedPoll:
    sources = list(dict.fromkeys(urls))[:MAX_RESEARCH_FEEDS]
    checked_at = iso_utc(datetime.now(UTC))
    if not sources:
        return FeedPoll("not_configured", checked_at=checked_at)

    def read_public_feed(url: str) -> tuple[FeedEntry, ...] | None:
        # Each source gets its own deadline, including sources queued behind slow sites.
        network = fetcher.fast_requests(connect=2.5, read=3.5).limited(5)
        try:
            return parse_feed(network.get(url, accept=FEED_ACCEPT))
        except FetchError:
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = [items for items in pool.map(read_public_feed, sources) if items is not None]
    # Start with recent entries from each source so a single high-volume feed cannot fill the list.
    entries: dict[str, FeedEntry] = {}
    limit = min(MAX_ITEMS, max(1, limit))
    for index in range(max(map(len, results), default=0)):
        for items in results:
            if index < len(items):
                entry = items[index]
                entries.setdefault(article_identity(entry.url), entry)
            if len(entries) >= limit:
                break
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
    return FeedPoll(status, ordered, checked_at, len(results), len(sources))

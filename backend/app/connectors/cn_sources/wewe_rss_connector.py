"""Read subscription evidence without performing any WeWe-RSS account operations."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Literal
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup

from app.fetching import FetchError, FetchedDocument, PublicFetcher, validate_fetch_target
from app.provenance_gate import ProvenanceError, iso_utc, normalize_text

FeedStatus = Literal["not_configured", "offline", "needs_auth", "ready"]
DEFAULT_BASE_URL = "http://127.0.0.1:4000"
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 75
ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class FeedEntry:
    url: str
    title: str
    summary: str
    published_at: str
    document: FetchedDocument


@dataclass(frozen=True)
class FeedPoll:
    status: FeedStatus
    items: tuple[FeedEntry, ...] = ()
    checked_at: str = ""


def loopback_origin(base_url: str) -> str:
    try:
        parts = urlsplit(base_url)
        port = parts.port
    except ValueError:
        return ""
    hosts = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}
    if (parts.scheme != "http" or parts.hostname not in hosts or parts.username is not None
        or parts.password is not None or parts.path.strip("/") or parts.query or parts.fragment):
        return ""
    return f"http://{hosts[parts.hostname]}:{port if port is not None else 80}"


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
                  document: FetchedDocument, *, official_account: bool) -> FeedEntry | None:
    if not isinstance(url, str) or not isinstance(title, str) or not title.strip() or len(url) > 3000:
        return None
    try:
        parts = validate_fetch_target(urljoin(document.url, url.strip()))
    except (FetchError, ProvenanceError, ValueError):
        return None
    if official_account and (parts.scheme != "https" or parts.hostname != "mp.weixin.qq.com"):
        return None
    content = BeautifulSoup(summary[:64_000], "html.parser").get_text(" ", strip=True) if isinstance(summary, str) else ""
    return FeedEntry(
        urlunsplit(parts._replace(fragment="")),
        normalize_text(title)[:160],
        normalize_text(content)[:4_000],
        date_text(published),
        document,
    )


def parse_feed(document: FetchedDocument, *, official_account: bool = False) -> tuple[FeedEntry, ...] | None:
    if len(document.body) > MAX_FEED_BYTES:
        return None
    try:
        text = document.body.decode(document.encoding or "utf-8-sig")
    except (UnicodeError, LookupError):
        return None
    rows = []
    if text.lstrip().startswith("{"):
        try:
            payload = json.loads(text)
        except (ValueError, RecursionError):
            return None
        entries = payload.get("items") if isinstance(payload, dict) else None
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
            for node in root.findall(ATOM + "entry")[:MAX_ITEMS]:
                link = next((link.get("href", "") for link in node.findall(ATOM + "link")
                             if link.get("rel", "alternate") == "alternate" and link.get("href")), "")
                rows.append((link, xml_value(node, ATOM + "title"), xml_value(node, ATOM + "content", ATOM + "summary"),
                             xml_value(node, ATOM + "published", ATOM + "updated")))
        elif root.tag == "rss" and root.find("channel") is not None:
            for node in root.findall("./channel/item")[:MAX_ITEMS]:
                rows.append((xml_value(node, "link"), xml_value(node, "title"),
                             xml_value(node, "{http://purl.org/rss/1.0/modules/content/}encoded", "description"),
                             xml_value(node, "pubDate", "{http://purl.org/dc/elements/1.1/}date")))
        else:
            return None
    deduped: dict[str, FeedEntry] = {}
    for row in rows:
        if item := article_entry(*row, document, official_account=official_account):
            existing = deduped.get(item.url)
            if existing is None or item.published_at > existing.published_at:
                deduped[item.url] = item
    return tuple(sorted(deduped.values(), key=lambda item: item.published_at, reverse=True))


def read_loopback_feed(origin: str, *, limit: int, transport: httpx.BaseTransport | None = None) -> FetchedDocument:
    url = f"{origin}/feeds/all.atom?limit={limit}"
    cutoff = monotonic() + 1.25
    with httpx.Client(transport=transport, trust_env=False, follow_redirects=False,
                      timeout=httpx.Timeout(0.6), headers={"Accept-Encoding": "identity"}) as client:
        with client.stream("GET", url) as response:
            encoding = response.headers.get("Content-Encoding", "identity").strip().casefold()
            if response.status_code != 200 or encoding != "identity":
                raise FetchError("WeWe-RSS feed unavailable", status_code=response.status_code)
            payload = bytearray()
            # A buffered iterator can wait for a full block while a relay trickles bytes.
            for chunk in response.iter_raw():
                payload.extend(chunk)
                if len(payload) > MAX_FEED_BYTES or monotonic() > cutoff:
                    raise FetchError("WeWe-RSS feed request exceeded its budget")
            return FetchedDocument(
                url, bytes(payload), response.headers.get("Content-Type", "").split(";", 1)[0],
                response.encoding, response.status_code, response.reason_phrase, iso_utc(datetime.now(UTC)),
            )


def poll_wewe(public_fetcher: PublicFetcher | None = None, *, base_url: str | None = None,
              external_urls: tuple[str, ...] | None = None, limit: int = 30,
              local_transport: httpx.BaseTransport | None = None) -> FeedPoll:
    configured = os.environ.get("WEWE_RSS_BASE_URL", DEFAULT_BASE_URL) if base_url is None else base_url
    limit = min(MAX_ITEMS, max(1, limit))
    entries: dict[str, FeedEntry] = {}
    status: FeedStatus = "not_configured"
    if origin := loopback_origin(configured.strip()):
        try:
            source = read_loopback_feed(origin, limit=limit, transport=local_transport)
            items = parse_feed(source, official_account=True)
        except (FetchError, httpx.HTTPError):
            items = None
        if items is None:
            status = "offline"
        else:
            status = "ready" if items else "needs_auth"
            entries.update({item.url: item for item in items})

    if public_fetcher is not None:
        urls = external_urls
        if urls is None:
            urls = tuple(url.strip() for url in os.environ.get("WEWE_RSS_FEED_URLS", "").split(",") if url.strip())
        fetcher = public_fetcher.limited(3).fast_requests(connect=1.5, read=2)

        def read_public_feed(url: str) -> tuple[FeedEntry, ...]:
            try:
                return parse_feed(fetcher.get(url)) or ()
            except FetchError:
                return ()

        if urls:
            with ThreadPoolExecutor(max_workers=4) as workers:
                for items in workers.map(read_public_feed, dict.fromkeys(urls[:8])):
                    for item in items:
                        entries.setdefault(item.url, item)
    ordered = sorted(entries.values(), key=lambda item: item.published_at, reverse=True)
    return FeedPoll(status, tuple(ordered[:limit]), iso_utc(datetime.now(UTC)))


def wewe_status() -> FeedStatus:
    return poll_wewe(limit=1).status

"""Read public articles through an explicitly enabled local exporter instance."""

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

import httpx

from app.connectors.cn_sources.wechat_public import article_url, canonical_wechat_url, parse_wechat_article
from app.fetching import FetchError, FetchedDocument
from app.provenance_gate import iso_utc, normalize_text

ExporterStatus = Literal["not_configured", "offline", "needs_auth", "ready", "degraded"]
URL_ENV = "PROOFVAULT_WECHAT_EXPORTER_URL"
AUTH_ENV = "PROOFVAULT_WECHAT_EXPORTER_AUTH_KEY"
ACCOUNTS_ENV = "PROOFVAULT_WECHAT_EXPORTER_ACCOUNTS"
DEFAULT_KEYWORDS = ("奇绩创坛", "挑战杯")
API = "/api/public/v1"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_HTML_BYTES = 8 * 1024 * 1024
MAX_ARTICLES = 8
POLL_SECONDS = 8.0


@dataclass(frozen=True)
class ExporterArticle:
    url: str
    title: str
    summary: str
    published_at: str
    document: FetchedDocument
    publisher: str
    source: Literal["private_exporter"] = "private_exporter"


@dataclass(frozen=True)
class ExporterPoll:
    status: ExporterStatus
    items: tuple[ExporterArticle, ...] = ()
    checked_at: str = ""


@dataclass(frozen=True)
class ArticleLink:
    url: str
    published_at: str


class ExporterUnavailable(Exception):
    def __init__(self, status: ExporterStatus = "offline"):
        self.status = status


def loopback_origin(url: str) -> str:
    if "\\" in url or any(char.isspace() or ord(char) < 32 for char in url):
        return ""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ""
    hosts = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}
    if (parts.scheme != "http" or parts.hostname not in hosts or "@" in parts.netloc or port == 0
            or parts.path not in ("", "/") or "?" in url or "#" in url):
        return ""
    return f"http://{hosts[parts.hostname]}:{port or 80}"


def configured_origin(base_url: str | None) -> str:
    return loopback_origin(base_url if base_url is not None else os.environ.get(URL_ENV, ""))


def configured_accounts(keywords: tuple[str, ...] | None) -> tuple[str, ...]:
    if keywords is None:
        configured = os.environ.get(ACCOUNTS_ENV)
        keywords = tuple(configured.split(",")) if configured is not None else DEFAULT_KEYWORDS
    return tuple(dict.fromkeys(name.strip() for name in keywords if 0 < len(name.strip()) <= 80))[:4]


def configured_key(auth_key: str | None) -> str:
    key = auth_key if auth_key is not None else os.environ.get(AUTH_ENV, "")
    return key if len(key) <= 1024 and all(32 < ord(char) < 127 for char in key) else ""


def local_client(origin: str, transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(
        base_url=origin, trust_env=False, follow_redirects=False, transport=transport,
        headers={"Accept-Encoding": "identity"},
    )


def read_response(client: httpx.Client, endpoint: str, params: dict[str, int | str], *, deadline: float,
                  auth_key: str = "", html: bool = False) -> tuple[bytes, str, str | None]:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ExporterUnavailable()
    headers = {"Accept": "text/html" if html else "application/json"}
    if auth_key and endpoint in ("account", "article"):
        headers["X-Auth-Key"] = auth_key
    try:
        with client.stream("GET", f"{API}/{endpoint}", params=params, headers=headers,
                           timeout=min(remaining, 2.0)) as response:
            if response.status_code in (401, 403):
                raise ExporterUnavailable("needs_auth")
            limit = MAX_HTML_BYTES if html else MAX_JSON_BYTES
            if (response.status_code != 200 or
                    response.headers.get("Content-Encoding", "identity").lower() != "identity"):
                raise ExporterUnavailable()
            body = bytearray()
            chunks = (response.content,) if response.is_stream_consumed else response.iter_raw()
            for chunk in chunks:
                body.extend(chunk)
                if len(body) > limit or monotonic() > deadline:
                    raise ExporterUnavailable()
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if html and content_type not in ("text/html", "application/xhtml+xml"):
                raise ExporterUnavailable()
            return bytes(body), content_type, response.encoding
    except httpx.HTTPError:
        raise ExporterUnavailable() from None


def read_rows(client: httpx.Client, endpoint: str, key: str, params: dict[str, int | str], *, deadline: float,
              auth_key: str) -> list[dict]:
    raw, _, _ = read_response(client, endpoint, params, deadline=deadline, auth_key=auth_key)
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise ExporterUnavailable() from None
    status = payload.get("base_resp") if isinstance(payload, dict) else None
    if not isinstance(status, dict):
        raise ExporterUnavailable()
    if status.get("ret") != 0:
        message = str(status.get("err_msg", "")).casefold()
        auth_error = any(term in message for term in ("认证信息无效", "未登录", "请登录", "unauthoriz", "invalid auth"))
        raise ExporterUnavailable("needs_auth" if auth_error else "offline")
    items = payload.get(key)
    if not isinstance(items, list):
        raise ExporterUnavailable()
    return [row for row in items[:40] if isinstance(row, dict)]


def search_accounts(client: httpx.Client, keyword: str, deadline: float, auth_key: str) -> list[dict]:
    return read_rows(client, "account", "list", {"keyword": keyword, "begin": 0, "size": 5},
                     deadline=deadline, auth_key=auth_key)


def exporter_status(*, base_url: str | None = None, keywords: tuple[str, ...] | None = None,
                    auth_key: str | None = None, transport: httpx.BaseTransport | None = None) -> ExporterStatus:
    origin = configured_origin(base_url)
    accounts = configured_accounts(keywords)
    if not origin or not accounts:
        return "not_configured"
    try:
        with local_client(origin, transport) as client:
            search_accounts(client, accounts[0], monotonic() + 1.0, configured_key(auth_key))
    except ExporterUnavailable as error:
        return error.status
    return "ready"


def published_at(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or value <= 0:
        return ""
    try:
        return iso_utc(datetime.fromtimestamp(value, UTC))
    except (OSError, ValueError, OverflowError):
        return ""


def collect_links(client: httpx.Client, keywords: tuple[str, ...], auth_key: str, limit: int,
                  deadline: float) -> tuple[ExporterStatus, list[ArticleLink]]:
    status: ExporterStatus = "offline"
    links: dict[str, ArticleLink] = {}
    for keyword in keywords:
        try:
            accounts = search_accounts(client, keyword, deadline, auth_key)
            account_id = next((row["fakeid"] for row in accounts
                               if row.get("nickname") == keyword and isinstance(row.get("fakeid"), str)
                               and 0 < len(row["fakeid"]) <= 256), None)
            if account_id is None:
                status = "ready"
                continue
            articles = read_rows(client, "article", "articles", {"fakeid": account_id, "begin": 0, "size": limit},
                                 deadline=deadline, auth_key=auth_key)
        except ExporterUnavailable as error:
            if error.status == "needs_auth" or monotonic() >= deadline:
                if status != "ready":
                    status = error.status
                break
            continue
        status = "ready"
        for row in articles:
            url = row.get("link")
            if row.get("is_deleted") or row.get("is_pay_subscribe") or not isinstance(url, str):
                continue
            if (url := article_url(url)) and (identity := canonical_wechat_url(url)) not in links:
                links[identity] = ArticleLink(url, published_at(row.get("create_time")))
    return status, sorted(links.values(), key=lambda row: row.published_at, reverse=True)[:limit]


def download_article(client: httpx.Client, link: ArticleLink, deadline: float) -> ExporterArticle | None:
    try:
        body, mime, encoding = read_response(client, "download", {"url": link.url, "format": "html"},
                                             deadline=deadline, html=True)
        document = FetchedDocument(link.url, body, mime, encoding, 200, "OK", iso_utc(datetime.now(UTC)))
        article = parse_wechat_article(document)
    except (ExporterUnavailable, FetchError):
        return None
    if article is None:
        return None
    return ExporterArticle(article.url, normalize_text(article.title)[:160], normalize_text(article.body)[:4_000],
                           link.published_at, article.document, normalize_text(article.account)[:160])


def poll_exporter(*, base_url: str | None = None, keywords: tuple[str, ...] | None = None,
                  auth_key: str | None = None, limit: int = MAX_ARTICLES,
                  transport: httpx.BaseTransport | None = None) -> ExporterPoll:
    origin = configured_origin(base_url)
    accounts = configured_accounts(keywords)
    if not origin or not accounts:
        return ExporterPoll("not_configured")
    limit = min(MAX_ARTICLES, max(1, limit))
    deadline = monotonic() + POLL_SECONDS
    items: dict[str, ExporterArticle] = {}
    with local_client(origin, transport) as client:
        status, links = collect_links(client, accounts, configured_key(auth_key), limit, deadline)
        for link in links:
            if monotonic() >= deadline:
                break
            if article := download_article(client, link, deadline):
                items.setdefault(article.url, article)
    if links and not items:
        status = "degraded"
    return ExporterPoll(status, tuple(items.values()), iso_utc(datetime.now(UTC)))

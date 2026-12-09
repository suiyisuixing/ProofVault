import base64
import re
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.common import Candidate, RequestPacer, query_url, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher

SEARCH_PACER = RequestPacer(0.2)
BING = "https://cn.bing.com/search"
DUCK = "https://html.duckduckgo.com/html/"
DOMESTIC_TEMPLATES = (
    "挑战杯 获奖 开源",
    "大学生创新大赛 金奖 作品",
    "计算机设计大赛 一等奖",
    "天池 冠军 方案",
    "site:gitee.com 开源",
    "site:bilibili.com 技术演示 开源",
    "filetype:pdf 获奖名单 作品",
)


def result_url(href: str, base: str) -> str:
    resolved = valid_link(href, base)
    if not resolved:
        return ""
    parts = urlsplit(resolved)
    query = parse_qs(parts.query)
    if parts.hostname.endswith("duckduckgo.com") and parts.path.startswith("/l/"):
        return valid_link(query.get("uddg", [""])[0])
    if parts.hostname.endswith("bing.com") and parts.path.startswith("/ck/"):
        encoded = query.get("u", [""])[0]
        if encoded.startswith("a1"):
            token = encoded[2:]
            try:
                return valid_link(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode())
            except (ValueError, UnicodeError):
                return ""
        return ""
    if parts.hostname.endswith(("bing.com", "duckduckgo.com")):
        return ""
    return resolved


def parse_results(document: FetchedDocument) -> list[Candidate]:
    body = document.body
    if b"<!DOCTYPE" in body.upper() and document.content_type in {"text/xml", "application/rss+xml"}:
        return []
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        root = None
    if root is not None and root.tag == "rss":
        return [
            Candidate(url, item.findtext("title", default=""))
            for item in root.findall("./channel/item")
            if (url := result_url(item.findtext("link", default=""), document.url))
        ]
    soup = BeautifulSoup(body, "html.parser", from_encoding=document.encoding)
    return [
        Candidate(url, anchor.get_text(" ", strip=True))
        for anchor in soup.select("li.b_algo h2 a[href], a.result__a[href], a.result-link[href]")
        if (url := result_url(str(anchor["href"]), document.url))
    ]


def search_public_web(fetcher: PublicFetcher, query: str, limit: int) -> list[Candidate]:
    results: dict[str, Candidate] = {}
    for url in (
        query_url(BING, q=query, format="rss"),
        query_url(BING, q=query),
        query_url(DUCK, q=query),
        query_url("https://lite.duckduckgo.com/lite/", q=query),
    ):
        SEARCH_PACER.wait()
        try:
            document = fetcher.get(url)
        except FetchError:
            continue
        for hit in parse_results(document):
            results.setdefault(hit.url, hit)
            if len(results) == limit:
                return list(results.values())
        if results:
            break
    return list(results.values())


def discover_domestic(fetcher: PublicFetcher, query: str, limit: int, *, radar: bool) -> list[Candidate]:
    bucket: dict[str, Candidate] = {}
    templates = DOMESTIC_TEMPLATES
    if radar:
        templates = ("site:gitee.com 开源 热门", *templates[:4], templates[-1])
    if query and not radar:
        templates = ("获奖 开源 项目", *templates)
    # Bound both the query fan-out and candidates per query.
    for suffix in templates:
        for hit in search_public_web(fetcher, f"{query} {suffix}".strip(), min(limit, 4)):
            host = urlsplit(hit.url).hostname or ""
            if host.endswith((".cn", "gitee.com", "bilibili.com")) or re.search(r"[\u3400-\u9fff]", hit.title):
                bucket.setdefault(hit.url, hit)
            if len(bucket) == limit:
                return list(bucket.values())
    return list(bucket.values())

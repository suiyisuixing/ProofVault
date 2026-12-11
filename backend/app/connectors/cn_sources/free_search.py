import base64
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.common import Candidate, RequestPacer, query_url, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.manual_ingest import region_for_url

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


def search_public_web(
    fetcher: PublicFetcher, query: str, limit: int, *, accept: Callable[[Candidate], bool] | None = None,
) -> list[Candidate]:
    bing = (query_url(BING, q=query, format="rss"), query_url(BING, q=query))
    urls = (
        *(reversed(bing) if accept else bing),
        query_url(DUCK, q=query), query_url("https://lite.duckduckgo.com/lite/", q=query),
    )
    fast = fetcher.fast_requests(connect=3.5, read=5.5)

    def search(url: str) -> list[Candidate]:
        try:
            SEARCH_PACER.wait(url, deadline=fast.deadline)
            return parse_results(fast.get(url))
        except FetchError:
            return []

    results: dict[str, Candidate] = {}
    with ThreadPoolExecutor(max_workers=4) as workers:
        batches = list(workers.map(search, urls))
    for siblings in zip_longest(*batches):
        for hit in siblings:
            if hit and (accept is None or accept(hit)):
                results.setdefault(hit.url, hit)
                if len(results) >= limit:
                    return list(results.values())
    return list(results.values())


def award_result(hit: Candidate) -> bool:
    return bool(re.search(r"获奖|奖项|金奖|银奖|铜奖|等奖|评审结果|竞赛结果|冠军", hit.title))


def discover_domestic(
    fetcher: PublicFetcher, query: str, limit: int, *, radar: bool, awards_only: bool = False,
) -> list[Candidate]:
    bucket: dict[str, Candidate] = {}
    templates = DOMESTIC_TEMPLATES
    if radar:
        templates = ("site:gitee.com 开源 热门", *templates[:4], templates[-1])
    if query and not radar:
        templates = ("获奖 开源 项目", *templates)
    if awards_only:
        templates = (
            "计算机设计大赛 获奖名单", "挑战杯 获奖作品", "中国国际大学生创新大赛 获奖名单",
            "天池 DataFountain 冠军 方案", "飞桨 昇腾 赛事 获奖 通报", "site:edu.cn 竞赛 获奖公告",
        )
    terms = [(f"{suffix} {query}" if radar and awards_only else f"{query} {suffix}").strip()
             for suffix in templates]
    accept = award_result if awards_only else None

    def query_engines(phrase: str) -> list[Candidate]:
        return search_public_web(fetcher, phrase, limit, accept=accept)

    with ThreadPoolExecutor(max_workers=4) as workers:
        batches = list(workers.map(query_engines, terms))
    for siblings in zip_longest(*batches):
        for hit in siblings:
            if hit and (region_for_url(hit.url) == "cn" or re.search(r"[\u3400-\u9fff]", hit.title)):
                bucket.setdefault(hit.url, hit)
                if len(bucket) >= limit:
                    return list(bucket.values())
    return list(bucket.values())

"""Capture public WeChat articles and discover them through Sogou's public search."""

import re
from dataclasses import dataclass
from html import unescape
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from app.connectors.cn_sources.crawl4ai_fetcher import (
    HTML_TYPES, render_public_page, renderer_available, should_render,
)
from app.connectors.common import query_url, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher

WECHAT = "https://mp.weixin.qq.com"
SOGOU = "https://weixin.sogou.com"
SHORT_ARTICLE = re.compile(r"/s/[A-Za-z0-9_-]{1,100}/?")
ARTICLE_VALUE = re.compile(r"[A-Za-z0-9_+/*=.-]{1,512}")
STABLE_KEYS = ("__biz", "mid", "idx")
SHARE_KEYS = ("src", "timestamp", "ver", "signature")
SOGOU_COOLDOWN = 30
SOGOU_BLOCK_COOLDOWN = 180
SOGOU_REDIRECT_LIMIT = 3
SEARCH_LOCK = Lock()
NEXT_SEARCH = 0.0
CHALLENGE_TEXT = (
    "环境异常", "访问受限", "安全验证", "安全校验", "请输入验证码", "请在微信客户端打开",
    "您的访问过于频繁", "请先登录", "内容已被删除", "此内容因违规无法查看", "access denied", "captcha",
)
REDIRECT_LITERAL = re.compile(r"""(?:location(?:\.href)?\s*=|location\.replace\()\s*(['"])(https://mp\.weixin\.qq\.com/s[^'"\s]*)\1""")
REDIRECT_PART = re.compile(r"""(?m)^\s*url\s*\+=\s*(['"])([^'"\r\n]*)\1\s*;?""")


@dataclass(frozen=True)
class WeChatArticle:
    document: FetchedDocument
    title: str
    account: str
    body: str
    url: str
    rendered: bool = False


def article_url(url: str, *, identity: bool = False) -> str:
    if not valid_link(url):
        return ""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in ("mp.weixin.qq.com", "mp.weixin.qq.com:443"):
        return ""
    if SHORT_ARTICLE.fullmatch(parts.path):
        return WECHAT + parts.path.rstrip("/")
    if parts.path != "/s":
        return ""
    try:
        pairs = parse_qsl(parts.query, max_num_fields=45)
    except ValueError:
        return ""
    approved = set(STABLE_KEYS + SHARE_KEYS + ("sn",))
    values: dict[str, str] = {}
    for key, value in pairs:
        if key not in approved:
            continue
        if key in values or not ARTICLE_VALUE.fullmatch(value):
            return ""
        values[key] = value
    if values.get("__biz") and values.get("mid", "").isdigit() and values.get("idx", "").isdigit():
        fields = STABLE_KEYS if identity else STABLE_KEYS + ("sn",)
    elif values.get("src", "").isdigit() and values.get("timestamp", "").isdigit() and values.get("signature"):
        fields = SHARE_KEYS
    else:
        return ""
    return WECHAT + "/s?" + urlencode([(key, values[key]) for key in fields if key in values])


def canonical_wechat_url(url: str) -> str:
    """Keep case-sensitive short slugs and only the identifiers of stable long-form URLs."""
    return article_url(url, identity=True)


def challenge_page(soup: BeautifulSoup, *, excerpt: bool = False) -> bool:
    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    if any(marker in title for marker in CHALLENGE_TEXT):
        return True
    if soup.select_one("form[action*='antispider'], input[name*='captcha'], #seccodeInput, #js_verify"):
        return True
    if not excerpt:
        return False
    body = soup.body or soup
    text = body.get_text(" ", strip=True)[:260].casefold()
    return any(marker in text for marker in CHALLENGE_TEXT)


def parse_wechat_article(document: FetchedDocument, *, rendered: bool = False) -> WeChatArticle | None:
    if document.http_code != 200 or document.content_type not in HTML_TYPES or not article_url(document.url):
        raise FetchError("未取得微信公众号公开文章页", status_code=document.http_code)
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    title = soup.select_one("#activity-name")
    account = soup.select_one("#js_name")
    body = soup.select_one("#js_content")
    title_text = title.get_text(" ", strip=True) if title else ""
    account_text = account.get_text(" ", strip=True) if account else ""
    body_text = body.get_text(" ", strip=True) if body else ""
    has_article = bool(title_text and account_text and body_text)
    if title_text.casefold() in CHALLENGE_TEXT or (not has_article and challenge_page(soup, excerpt=True)):
        raise FetchError("微信公众号原文需要验证、登录或已下架", status_code=document.http_code)
    if not has_article:
        return None
    if canonical := soup.select_one("meta[property='og:url'][content], link[rel='canonical'][href]"):
        identity = canonical_wechat_url(str(canonical.get("content") or canonical.get("href") or ""))
    else:
        identity = ""
    return WeChatArticle(document, title_text, account_text, body_text,
                         identity or canonical_wechat_url(document.url), rendered)


def fetch_wechat_article(fetcher: PublicFetcher, url: str, *, render: bool = True) -> WeChatArticle:
    request_url = article_url(url)
    if not request_url:
        raise FetchError("请输入有效的微信公众号公开文章链接")
    document = fetcher.scoped(lambda target: bool(article_url(target))).get(
        request_url, accept="text/html,application/xhtml+xml",
    )
    article = parse_wechat_article(document)
    remaining = min(12, fetcher.deadline - monotonic())
    if not article and render and remaining >= 1 and should_render(document) and renderer_available():
        article = parse_wechat_article(
            render_public_page(document.url, initial=document, timeout=remaining, fetcher=fetcher).document,
            rendered=True,
        )
    if not article:
        raise FetchError("微信公众号原文缺少标题、公众号名称或正文", status_code=document.http_code)
    return article


def sogou_url(url: str, *paths: str) -> bool:
    if not valid_link(url):
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc.lower() in ("weixin.sogou.com", "weixin.sogou.com:443") and parts.path in paths


def parse_sogou_redirect(soup: BeautifulSoup) -> str:
    for script in soup.select("script:not([src])"):
        code = script.string or ""
        if found := REDIRECT_LITERAL.search(code):
            return article_url(unescape(found.group(2)))
        if "location" in code and (parts := REDIRECT_PART.findall(code)):
            return article_url(unescape("".join(part for _, part in parts)))
    return ""


def discover_wechat_articles(fetcher: PublicFetcher, query: str, *, limit: int = 5) -> list[str]:
    global NEXT_SEARCH
    query = " ".join(query.split())[:120]
    limit = min(5, max(0, limit))
    if not query or not limit:
        return []
    with SEARCH_LOCK:
        if monotonic() < NEXT_SEARCH:
            return []
        NEXT_SEARCH = monotonic() + SOGOU_COOLDOWN
    search = query_url(SOGOU + "/weixin", type=2, ie="utf8", query=query)
    network = fetcher.limited(6).fast_requests(connect=2, read=3)
    try:
        document = network.scoped(lambda url: sogou_url(url, "/weixin")).get(search)
        if document.content_type not in HTML_TYPES:
            return []
        soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
        if challenge_page(soup, excerpt=not bool(soup.select_one(".news-list"))):
            raise FetchError("搜狗微信需要访问验证", status_code=429)
        urls: dict[str, str] = {}
        indirect = 0
        redirects = network.scoped(lambda url: sogou_url(url, "/link") or bool(article_url(url)))
        for link in soup.select(".news-list h3 a[href], .news-box h3 a[href]")[:12]:
            href = urljoin(document.url, str(link["href"]))
            target = article_url(href)
            if not target and indirect < SOGOU_REDIRECT_LIMIT and sogou_url(href, "/link"):
                indirect += 1
                try:
                    resolved = redirects.get(href)
                except FetchError:
                    with SEARCH_LOCK:
                        NEXT_SEARCH = monotonic() + SOGOU_BLOCK_COOLDOWN
                    break
                target = article_url(resolved.url)
                if not target and resolved.content_type in HTML_TYPES:
                    page = BeautifulSoup(resolved.body, "html.parser", from_encoding=resolved.encoding)
                    if challenge_page(page, excerpt=True):
                        with SEARCH_LOCK:
                            NEXT_SEARCH = monotonic() + SOGOU_BLOCK_COOLDOWN
                        break
                    target = parse_sogou_redirect(page)
            if target:
                urls.setdefault(canonical_wechat_url(target), target)
            if len(urls) >= limit:
                break
        return list(urls.values())
    except FetchError:
        with SEARCH_LOCK:
            NEXT_SEARCH = monotonic() + SOGOU_BLOCK_COOLDOWN
        return []

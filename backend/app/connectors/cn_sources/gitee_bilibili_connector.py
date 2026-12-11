from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.connectors.cn_sources.content_extractor import clean_web_article, project_links
from app.connectors.common import Article, Candidate, capture, query_url, raw_metrics, read_json, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text, repo_identity


# Public repository search used by the Gitee search page at so.gitee.com.
GITEE_SEARCH = "https://so.gitee.com/v1/search/widget/wong1slagnlmzwvsu5ya"


def explore_gitee(fetcher: PublicFetcher, limit: int) -> list[Candidate]:
    doc = fetcher.get("https://gitee.com/explore")
    if urlsplit(doc.url).hostname != "gitee.com":
        return []
    soup = BeautifulSoup(doc.body, "html.parser", from_encoding=doc.encoding)
    items: dict[str, Candidate] = {}
    for anchor in soup.select('a.project[href], .project-item a[href], a[href].project-name, h3 a[href]'):
        url = valid_link(str(anchor["href"]), doc.url)
        ref = repo_identity(url) if url else None
        if ref and ref[0] == "gitee.com":
            if ref[1] not in {"explore", "projects", "oschina", "search"}:
                items.setdefault(url, Candidate(url, anchor.get_text(" ", strip=True)))
        if len(items) >= limit:
            break
    return list(items.values())


def discover_gitee(fetcher: PublicFetcher, limit: int, *, query: str = "") -> list[Candidate]:
    if not query:
        try:
            if featured := explore_gitee(fetcher, limit):
                return featured
        except FetchError:
            pass
    url = query_url(GITEE_SEARCH, q=query or "开源", size=limit)
    doc, data = read_json(fetcher, url)
    if urlsplit(doc.url).hostname != "so.gitee.com" or not isinstance(data, dict):
        return []
    hits = data.get("hits")
    if not isinstance(hits, dict) or not isinstance(hits.get("hits"), list):
        return []
    items: dict[str, Candidate] = {}
    for result in hits["hits"]:
        fields = result.get("fields") if isinstance(result, dict) else None
        urls = fields.get("url") if isinstance(fields, dict) else None
        if not isinstance(urls, list) or not urls or not isinstance(urls[0], str):
            continue
        link = valid_link(urls[0])
        identity = repo_identity(link) if link else None
        if identity and identity[0] == "gitee.com":
            items.setdefault(link, Candidate(link, "/".join(identity[1:])))
        if len(items) >= limit:
            break
    return list(items.values())


def is_bilibili_video(url: str) -> bool:
    info = urlsplit(url)
    return info.hostname in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"} and info.path.startswith("/video/")


def bilibili_article(document: FetchedDocument) -> Article:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    title_tag = soup.select_one('meta[property="og:title"], meta[itemprop="name"]')
    desc_tag = soup.select_one('meta[itemprop="description"], meta[property="og:description"], meta[name="description"]')
    title = normalize_text(str(title_tag.get("content", ""))) if title_tag else ""
    desc = normalize_text(str(desc_tag.get("content", ""))) if desc_tag else ""
    if not title or len(desc) < 10:
        article = clean_web_article(document)
        article.video_url = document.url
        return article
    proof = capture(document, title, title + "\n" + desc, quote=desc, metrics=raw_metrics(desc))
    return Article(title[:160], desc[:220], [proof], project_links(document, desc), video_url=document.url)

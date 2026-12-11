import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TypeAlias
from urllib.parse import urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.cn_sources.free_search import BING, DUCK, result_url
from app.connectors.cn_sources.gitee_bilibili_connector import GITEE_SEARCH
from app.connectors.common import query_url, read_json, valid_link
from app.connectors.global_sources.devpost_community_connector import (
    ARXIV_API, DEVPOST_SEARCH, HN_API, is_devpost_project,
)
from app.connectors.papers import arxiv_papers, calendar_date
from app.fetching import PublicFetcher
from app.manual_ingest import region_for_url
from app.provenance_gate import repo_identity
from app.schemas import ConcreteSection, ContentSection, Region
from app.search.models import SearchItem
from app.search.papers import (
    PaperHit, arxiv_identifier, field_list, field_object, field_text, huggingface_rows, openalex_rows,
)


Channel: TypeAlias = Callable[[PublicFetcher, str, int], list[SearchItem]]
AWARD_MARKER = re.compile(r"获奖|获奖名单|奖项|金奖|银奖|铜奖|等奖|评审结果|竞赛结果|冠军")
RESEARCH_MARKER = re.compile(r"论文|学术|期刊|预印本|会议论文|arxiv|research", re.IGNORECASE)
PROJECT_MARKER = re.compile(r"开源|代码|仓库|项目|部署|模型|开发|实现|工具|github|gitee", re.IGNORECASE)
CN_OPEN_SOURCE = ("oschina.net", "juejin.cn", "gitee.com", "bilibili.com", "csdn.net", "cnblogs.com")


def text_markup(value: object) -> str:
    text = field_text(value)
    return BeautifulSoup(text, "html.parser").get_text(" ", strip=True) if "<" in text else text


def count_label(value: object, label: str) -> str:
    return f"{label} {value:,}" if type(value) is int and value >= 0 else ""


def result_item(
    *, url: object, title: object, source: str, section: ConcreteSection, region: Region,
    snippet: object = "", links: tuple[str, ...] = (), highlights: tuple[str, ...] = (),
    published_at: object = "",
) -> SearchItem | None:
    url = valid_link(field_text(url))
    title = text_markup(title)
    if not url or not title:
        return None
    related = list(dict.fromkeys(link for value in links if (link := valid_link(value)) and link != url))[:8]
    return SearchItem(
        id="live-" + sha256(url.encode()).hexdigest()[:24], section=section, region=region,
        source_name=source, title=title[:300], url=url,
        snippet=text_markup(snippet)[:650], extra_urls=related,
        highlights=list(dict.fromkeys(value for value in highlights if value))[:8],
        published_at=calendar_date(field_text(published_at)),
    )


def paper_item(paper: PaperHit, source: str) -> SearchItem | None:
    return result_item(
        url=paper.url, title=paper.title, source=source, section="papers", region=paper.region,
        snippet=paper.summary, links=(paper.pdf_url, paper.code_url, *paper.related_urls),
        highlights=(paper.venue, f"arXiv {paper.arxiv_id}" if paper.arxiv_id else "",
                    count_label(paper.citations, "Citations")),
        published_at=paper.published_at,
    )


def openalex(fetcher: PublicFetcher, query: str, limit: int, *, region: Region) -> list[SearchItem]:
    _, papers = openalex_rows(fetcher, query, limit, region=region)
    return [item for paper in papers if (item := paper_item(paper, "OpenAlex 学术库"))]


def huggingface(fetcher: PublicFetcher, query: str, limit: int) -> list[SearchItem]:
    _, papers = huggingface_rows(fetcher, query, limit)
    return [item for paper in papers if (item := paper_item(paper, "Hugging Face Papers"))]


def arxiv(fetcher: PublicFetcher, query: str, limit: int) -> list[SearchItem]:
    # arXiv's Atom endpoint accepts one boolean query. This avoids sending a
    # separate simultaneous request for each language to the same rate-limited API.
    clauses = []
    for variant in query.split("\n"):
        tokens = re.findall(r"[\w+-]+", variant)[:8]
        if tokens:
            clauses.append("(" + " AND ".join(f'all:"{token}"' for token in tokens) + ")")
    if not clauses:
        return []
    url = query_url(ARXIV_API, search_query=" OR ".join(clauses), max_results=limit)
    results = []
    for paper in arxiv_papers(fetcher, url, limit):
        info = paper.info
        item = result_item(
            url=info.abs_url, title=paper.title, source="arXiv", section="papers", region="global",
            snippet=paper.summary, links=(info.pdf_url, info.code_url),
            highlights=(f"arXiv {info.arxiv_id}{info.version}", info.venue), published_at=info.published_at,
        )
        if item:
            results.append(item)
    return results


def github(
    fetcher: PublicFetcher, query: str, limit: int, *, token: str, recent: bool = False,
) -> list[SearchItem]:
    if recent:
        since = (datetime.now(UTC).date() - timedelta(days=30)).isoformat()
        query += f" pushed:>={since}"
    endpoint = "https://api.github.com/search/repositories"
    document, payload = read_json(fetcher, query_url(endpoint, q=query, sort="updated" if recent else "stars",
                                                      per_page=limit), token=token)
    if urlsplit(document.url).hostname != "api.github.com":
        return []
    hits = []
    for row in field_list(field_object(payload).get("items"))[:limit]:
        if not isinstance(row, dict) or row.get("private") or row.get("visibility") in {"internal", "private"}:
            continue
        url = valid_link(field_text(row.get("html_url")))
        identity = repo_identity(url) if url else None
        if not identity or identity[0] != "github.com":
            continue
        pushed = calendar_date(field_text(row.get("pushed_at")))
        item = result_item(
            url=url, title=row.get("full_name"), source="GitHub", section="github", region="global",
            snippet=row.get("description"), published_at=row.get("created_at"),
            highlights=(count_label(row.get("stargazers_count"), "Stars"), field_text(row.get("language")),
                        field_text(field_object(row.get("license")).get("spdx_id")),
                        f"最近推送 {pushed}" if pushed else ""),
        )
        if item:
            hits.append(item)
    return hits


def gitee(fetcher: PublicFetcher, query: str, limit: int) -> list[SearchItem]:
    document, payload = read_json(fetcher, query_url(GITEE_SEARCH, q=query, size=limit))
    if urlsplit(document.url).hostname != "so.gitee.com":
        return []
    results = []
    for row in field_list(field_object(field_object(payload).get("hits")).get("hits"))[:limit]:
        fields = field_object(field_object(row).get("fields"))

        def first(key: str) -> object:
            values = field_list(fields.get(key))
            return values[0] if values else ""

        url = valid_link(field_text(first("url")))
        identity = repo_identity(url) if url else None
        if not identity or identity[0] != "gitee.com":
            continue
        pushed = calendar_date(field_text(first("last_push_at")))
        item = result_item(
            url=url, title=first("title") or "/".join(identity[1:]), source="Gitee", section="github",
            region="cn", snippet=first("description"),
            highlights=(count_label(first("count.star"), "Stars"), f"最近推送 {pushed}" if pushed else ""),
        )
        if item:
            results.append(item)
    return results


def hacker_news(fetcher: PublicFetcher, query: str, limit: int) -> list[SearchItem]:
    document, payload = read_json(fetcher, query_url(HN_API, query=query, tags="story", hitsPerPage=limit))
    if urlsplit(document.url).hostname != "hn.algolia.com":
        return []
    results = []
    for row in field_list(field_object(payload).get("hits"))[:limit]:
        if not isinstance(row, dict):
            continue
        title = field_text(row.get("title"))
        identifier = field_text(row.get("objectID"))
        discussion = f"https://news.ycombinator.com/item?id={identifier}" if identifier.isdecimal() else ""
        url = valid_link(field_text(row.get("url"))) or discussion
        section = document_section(url, title, "github")
        item = result_item(
            url=url, title=title, source="Hacker News", section=section, region="global",
            snippet=row.get("story_text"), links=(discussion,),
            highlights=(count_label(row.get("points"), "HN points"),), published_at=row.get("created_at"),
        )
        if item:
            results.append(item)
    return results


def devpost(fetcher: PublicFetcher, query: str, limit: int, *, winners_only: bool) -> list[SearchItem]:
    document, payload = read_json(fetcher, query_url(DEVPOST_SEARCH, query=query, per_page=limit))
    if urlsplit(document.url).hostname not in {"devpost.com", "www.devpost.com"}:
        return []
    results = []
    for row in field_list(field_object(payload).get("software"))[:limit]:
        if not isinstance(row, dict) or (winners_only and row.get("winner") is not True):
            continue
        url = valid_link(field_text(row.get("url")), document.url)
        if not url or not is_devpost_project(url):
            continue
        item = result_item(
            url=url, title=row.get("name"), source="Devpost", section="awards",
            region="global", snippet=row.get("tagline"),
            highlights=("Winner",) if row.get("winner") is True else (), published_at=row.get("published_at"),
        )
        if item:
            results.append(item)
    return results


def huggingface_spaces(fetcher: PublicFetcher, query: str, limit: int) -> list[SearchItem]:
    document, payload = read_json(fetcher, query_url("https://huggingface.co/api/spaces", search=query,
                                                      sort="likes", limit=limit))
    if urlsplit(document.url).hostname != "huggingface.co":
        return []
    results = []
    for row in field_list(payload)[:limit]:
        if not isinstance(row, dict) or row.get("private"):
            continue
        name = field_text(row.get("id"))
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
            continue
        item = result_item(
            url=f"https://huggingface.co/spaces/{name}", title=name, source="Hugging Face Spaces",
            section="github", region="global", highlights=(count_label(row.get("likes"), "Likes"),),
            published_at=row.get("createdAt"),
        )
        if item:
            results.append(item)
    return results


def is_domestic(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return region_for_url(url) == "cn" or any(host == site or host.endswith("." + site) for site in CN_OPEN_SOURCE)


def document_section(url: str, description: str, fallback: ConcreteSection) -> ConcreteSection:
    if AWARD_MARKER.search(description) or is_devpost_project(url):
        return "awards"
    if arxiv_identifier(url) or RESEARCH_MARKER.search(description):
        return "papers"
    if repo_identity(url) or PROJECT_MARKER.search(description):
        return "github"
    return fallback


def indexed_rows(fetcher: PublicFetcher, query: str, *, engine: str) -> list[tuple[str, str, str]]:
    endpoint, params = (BING, {"q": query, "format": "rss"}) if engine == "bing" else (DUCK, {"q": query})
    document = fetcher.get(query_url(endpoint, **params))
    host = urlsplit(document.url).hostname or ""
    allowed = "bing.com" if engine == "bing" else "duckduckgo.com"
    if not (host == allowed or host.endswith("." + allowed)):
        return []
    body = document.body
    if not re.search(br"<!DOCTYPE\s+(?!html\b)", body[:1024], re.IGNORECASE):
        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError:
            root = None
        if root is not None and root.tag == "rss":
            return [(item.findtext("link", ""), item.findtext("title", ""), item.findtext("description", ""))
                    for item in root.findall("./channel/item")]
    soup = BeautifulSoup(body, "html.parser", from_encoding=document.encoding)
    results = []
    for anchor in soup.select("li.b_algo h2 a[href], a.result__a[href], a.result-link[href]"):
        block = anchor.find_parent("li", class_="b_algo") or anchor.find_parent(class_="result")
        summary = block.select_one(".b_caption p, .result__snippet") if block else None
        results.append((result_url(str(anchor["href"]), document.url), anchor.get_text(" ", strip=True),
                        summary.get_text(" ", strip=True) if summary else ""))
    return results


def indexed_web(
    fetcher: PublicFetcher, query: str, limit: int, *, engine: str,
    section: ContentSection, region: Region, site: str = "",
) -> list[SearchItem]:
    suffix = {"all": "", "papers": "论文", "awards": "竞赛 获奖", "github": "开源 项目"}[section] if region == "cn" else ""
    terms = " ".join(part for part in (query, suffix, f"site:{site}" if site else "") if part)
    results = []
    for raw_url, title, summary in indexed_rows(fetcher, terms, engine=engine):
        url = valid_link(raw_url)
        if not url or (region == "cn" and not is_domestic(url)) or (region == "global" and is_domestic(url)):
            continue
        host = urlsplit(url).hostname or ""
        if site and not (host == site or host.endswith("." + site)):
            continue
        description = f"{title} {text_markup(summary)}"
        if section == "awards" and region == "cn" and not AWARD_MARKER.search(description):
            continue
        fallback = "github" if section == "all" else section
        actual = "awards" if site == "kaggle.com" else document_section(url, description, fallback)
        if section != "all" and actual != section:
            continue
        item = result_item(
            url=url, title=title, source="Bing CN" if engine == "bing" else "DuckDuckGo",
            section=actual, region=region, snippet=summary,
        )
        if item:
            results.append(item)
        if len(results) >= limit:
            break
    return results

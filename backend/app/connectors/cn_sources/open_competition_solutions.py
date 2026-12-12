"""Collect public implementations from competition venues and organizer pages."""

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html import unescape
from pathlib import PurePosixPath
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup

from app.analytics.diligence_repository import CODE_SUFFIXES, IGNORED_PATHS, repo_endpoints
from app.analytics.noise_filter import RESOURCE
from app.connectors.cn_sources.crawl4ai_fetcher import HTML_TYPES, should_render
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import ProvenanceError, normalize_text, repo_identity


@dataclass(frozen=True)
class OpenCompetitionPage:
    url: str
    venue: str


OPEN_COMPETITION_PAGES = (
    OpenCompetitionPage("https://modelscope.cn/competition", "魔搭社区"),
    OpenCompetitionPage("https://hackathon.xiao-x-bao.com.cn/showcase", "魔搭社区"),
    OpenCompetitionPage("https://tianchi.aliyun.com/forum/post/1063278", "阿里云天池"),
    OpenCompetitionPage("https://tianchi.aliyun.com/forum/post/1065773", "阿里云天池"),
    OpenCompetitionPage("https://aistudio.baidu.com/competition/", "飞桨"),
    OpenCompetitionPage(
        "https://raw.githubusercontent.com/PaddlePaddle/PaddleVideo/develop/docs/zh-CN/competition.md",
        "飞桨",
    ),
)

VENUE_HOSTS = {
    "魔搭社区": frozenset({"modelscope.cn", "www.modelscope.cn", "hackathon.xiao-x-bao.com.cn"}),
    "阿里云天池": frozenset({"tianchi.aliyun.com"}),
    "飞桨": frozenset({"aistudio.baidu.com", "raw.githubusercontent.com"}),
}
SOURCE_TEXT_LIMIT = 700
SOLUTION_SUFFIXES = CODE_SUFFIXES | {".ipynb", ".r"}
IGNORED_DIRECTORIES = IGNORED_PATHS | {".github", "assets", "docs"}
REPO_IN_TEXT = re.compile(r"https://(?:www\.)?(?:github\.com|gitee\.com)/[\w./-]+", re.I | re.ASCII)
RANK = re.compile(r"(?:复赛|决赛|初赛)第[一二三四五六七八九十\d]+|第[一二三四五六七八九十\d]+名|冠军(?:方案|模型)|亚军(?:方案|模型)|季军(?:方案|模型)|一等奖|二等奖|三等奖")
MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((https://[^\s)]+)\)")
GROUP_REPO = re.compile(r"(?:源码|代码库|代码仓库|参赛代码|开源实现|冠军模型|冠军方案|亚军方案|季军方案|github|gitee)", re.I)


@dataclass(frozen=True)
class OpenCompetitionSolution:
    title: str
    event: str
    repository_url: str
    quote: str
    source: FetchedDocument
    repository: FetchedDocument
    rank: str = ""
    implementation: FetchedDocument | None = None
    solution_url: str = ""
    venue: str = ""
    license: str = ""


@dataclass(frozen=True)
class _Candidate:
    title: str
    event: str
    link: str
    quote: str
    source: FetchedDocument
    page: OpenCompetitionPage
    rank: str = ""


def _allowed_page(page: OpenCompetitionPage, url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in VENUE_HOSTS.get(page.venue, ()):
        return False
    origin = urlsplit(page.url)
    if origin.hostname == parts.hostname:
        return parts.path.rstrip("/") == origin.path.rstrip("/") or (
            origin.hostname == "modelscope.cn" and origin.path == "/competition" and parts.path.rstrip("/") == "/events"
        )
    return (origin.hostname, parts.hostname) in {
        ("modelscope.cn", "www.modelscope.cn"), ("www.modelscope.cn", "modelscope.cn")
    } and parts.path.rstrip("/") == origin.path.rstrip("/")


def _repository_link(url: str) -> tuple[str, str, str, str] | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in {"github.com", "www.github.com", "gitee.com", "www.gitee.com"}:
        return None
    path = parts.path.strip("/").split("/")
    if len(path) < 2:
        return None
    root = "https://" + parts.netloc.lower().removeprefix("www.") + "/" + "/".join(path[:2])
    identity = repo_identity(root)
    if not identity or RESOURCE.search(identity[2]):
        return None
    return (*identity, root.removesuffix(".git"))


def _html_candidates(document: FetchedDocument, page: OpenCompetitionPage) -> list[_Candidate]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    for node in soup.select("script, style, header, footer, nav"):
        node.decompose()
    if page.venue == "魔搭社区":
        if urlsplit(document.url).hostname != "hackathon.xiao-x-bao.com.cn":
            return []
        event = "2026 小X宝开源医疗社区黑客松"
        candidates = []
        for project in soup.find_all("article"):
            heading = project.find(["h2", "h3", "h4"])
            if heading is None:
                continue
            title = normalize_text(heading.get_text(" ", strip=True))
            excerpt = normalize_text(project.get_text(" ", strip=True))[:SOURCE_TEXT_LIMIT]
            for link in project.find_all("a", href=True):
                href = urljoin(document.url, str(link["href"]))
                if not _repository_link(href):
                    continue
                candidates.append(_Candidate(title, event, href, excerpt, document, page))
        return candidates
    if page.venue != "阿里云天池":
        return []
    heading = soup.find("h1") or soup.title
    if heading is None:
        return []
    title = normalize_text(unescape(unescape(heading.get_text(" ", strip=True)))).split("_天池技术圈", 1)[0]
    if not title or not re.search(r"比赛|大赛|挑战赛|方案|复赛|决赛", title):
        return []
    article = soup.select_one(".forum-detail-body, .contentEditorHtmlOutput, main") or soup.find("article") or soup.body
    if article is None:
        return []
    candidates = []
    for link in article.find_all("a", href=True):
        href = urljoin(document.url, str(link["href"]))
        label = normalize_text(link.get_text(" ", strip=True))
        local = normalize_text(link.parent.get_text(" ", strip=True))
        if _repository_link(href) and GROUP_REPO.search(label + " " + local[:200]):
            candidates.append((bool(GROUP_REPO.search(label)), href, local))
    if not candidates:
        # Some editor revisions render repository addresses as text without anchors.
        for line in article.stripped_strings:
            if GROUP_REPO.search(line):
                candidates.extend((False, match.group(), normalize_text(line))
                                  for match in REPO_IN_TEXT.finditer(line)
                                  if _repository_link(match.group()))
    marker = RANK.search(title)
    return [_Candidate(title, "阿里云天池", href, (title + " · " + local)[:SOURCE_TEXT_LIMIT], document, page,
                       marker.group() if marker else "")
            for _, href, local in sorted(candidates, key=lambda row: not row[0])]


def _markdown_candidates(document: FetchedDocument, page: OpenCompetitionPage) -> list[_Candidate]:
    event = ""
    candidates = []
    for line in document.body.decode(document.encoding or "utf-8", errors="replace").splitlines():
        if line.startswith("## "):
            event = re.sub(r"^\d+[.、]\s*", "", line[3:].strip())
        for match in MARKDOWN_LINK.finditer(line):
            title, href = match.groups()
            marker = RANK.search(title)
            if event and marker and _repository_link(href):
                candidates.append(_Candidate(title + " · " + event, event, href, line.strip()[:SOURCE_TEXT_LIMIT],
                                             document, page, marker.group()))
    return candidates


def _source_candidates(fetcher: PublicFetcher, page: OpenCompetitionPage,
                       render: Callable[[FetchedDocument], FetchedDocument] | None,
                       on_document: Callable[[FetchedDocument], None] | None) -> list[_Candidate]:
    try:
        document = fetcher.fast_requests(connect=4.5, read=5.5).limited(7).scoped(
            lambda url: _allowed_page(page, url)
        ).get(page.url)
        if on_document:
            on_document(document)
        if document.content_type in HTML_TYPES:
            if render and page.venue != "飞桨" and should_render(document):
                try:
                    rendered = render(document)
                    if _allowed_page(page, rendered.url) and rendered.http_code == 200:
                        document = rendered
                        if on_document:
                            on_document(document)
                except FetchError:
                    pass
            return _html_candidates(document, page)
        if document.content_type in {"text/plain", "text/markdown"} and page.venue == "飞桨":
            return _markdown_candidates(document, page)
    except (FetchError, ProvenanceError):
        pass
    return []


def _read_json(fetcher: PublicFetcher, url: str) -> tuple[FetchedDocument, object]:
    expected = urlsplit(url)
    document = fetcher.scoped(lambda target: (
        (parts := urlsplit(target)).scheme == "https" and parts.netloc == expected.netloc
        and parts.path == expected.path
    )).get(url, api=True)
    try:
        return document, json.loads(document.body)
    except (ValueError, UnicodeError):
        raise FetchError("赛事方案仓库响应不可解析") from None


def _implementation_found(payload: object) -> bool:
    if isinstance(payload, dict):
        payload = payload.get("tree")
    if not isinstance(payload, list):
        return False
    for row in payload:
        if (not isinstance(row, dict) or row.get("type", "blob") != "blob"
                or row.get("status") == "removed" or row.get("mode") == "120000"):
            continue
        name = row.get("path") or row.get("filename")
        if not isinstance(name, str):
            continue
        path = PurePosixPath(name.casefold())
        if (path.suffix not in SOLUTION_SUFFIXES or IGNORED_DIRECTORIES.intersection(path.parts)
                or path.name == "__init__.py" or path.name.endswith(".min.js")):
            continue
        size, changes = row.get("size"), row.get("changes")
        if (type(size) is int and size >= 300) or (type(changes) is int and changes >= 5):
            return True
    return False


def _verify(fetcher: PublicFetcher, candidate: _Candidate) -> OpenCompetitionSolution | None:
    link = _repository_link(candidate.link)
    if link is None:
        return None
    host, owner, repo, root = link
    _, base = repo_endpoints((host, owner, repo))
    deadline = fetcher.fast_requests(connect=4.5, read=5).limited(10)
    try:
        repository, metadata = _read_json(deadline, base)
        if not isinstance(metadata, dict) or metadata.get("private") is not False:
            return None
        if str(metadata.get("full_name", "")).casefold() != f"{owner}/{repo}".casefold() or metadata.get("size") == 0:
            return None
        branch = metadata.get("default_branch")
        if not isinstance(branch, str) or not branch:
            return None
        reference = urlsplit(candidate.link).path.strip("/").split("/")[2:]
        if len(reference) == 2 and reference[0] == "pull" and reference[1].isdigit() and host == "github.com":
            implementation, files = _read_json(deadline, base + f"/pulls/{reference[1]}/files?per_page=100")
        else:
            if len(reference) == 2 and reference[0] == "tree":
                branch = reference[1]
            implementation, files = _read_json(deadline, base + f"/git/trees/{quote(branch, safe='')}?recursive=1")
        if not _implementation_found(files):
            return None
    except (FetchError, ProvenanceError):
        return None
    license = metadata.get("license")
    spdx = (license.get("spdx_id") or license.get("name") or "") if isinstance(license, dict) else ""
    return OpenCompetitionSolution(
        candidate.title, candidate.event, root, candidate.quote, candidate.source, repository,
        candidate.rank, implementation, candidate.link, candidate.page.venue, spdx,
    )


def discover_open_competition_solutions(
    fetcher: PublicFetcher,
    *,
    limit: int = 5,
    render: Callable[[FetchedDocument], FetchedDocument] | None = None,
    on_document: Callable[[FetchedDocument], None] | None = None,
    pages: tuple[OpenCompetitionPage, ...] = OPEN_COMPETITION_PAGES,
) -> list[OpenCompetitionSolution]:
    """Return public code with localizable venue evidence, without confirming awards."""
    if limit <= 0:
        return []
    with ThreadPoolExecutor(max_workers=5) as pool:
        groups = list(pool.map(lambda page: _source_candidates(fetcher, page, render, on_document), pages))
        # Rotate pages so an organizer showcase cannot exhaust the entire sample cap.
        ordered = [group[index] for index in range(max(map(len, groups), default=0))
                   for group in groups if index < len(group)]
        unique = {}
        for candidate in ordered:
            link = _repository_link(candidate.link)
            if link is not None:
                unique.setdefault(link[-1].casefold(), candidate)
        results = list(pool.map(lambda row: _verify(fetcher, row), list(unique.values())[: min(limit * 2, 12)]))
    return [solution for solution in results if solution is not None][:limit]

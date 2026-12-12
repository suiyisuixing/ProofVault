import hashlib
import json
import re
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.config import Settings
from app.connectors.cn_sources.portal import check_portal_home
from app.fetching import FetchError, FetchedDocument, PublicFetcher, open_fetcher
from app.provenance_gate import (
    ProvenanceError,
    SnapshotStore,
    normalize_text,
    parse_timestamp,
    repo_identity,
    validate_source_url,
)
from app.schemas import GithubTelemetry, IntelligenceRecord, ManualProject, Region, RepositoryCandidate, SourceEvidence

if TYPE_CHECKING:
    from app.audit.recording import RunRecorder

COMPETITION_LINK = re.compile(
    r"获奖名单|获奖公示|比赛结果|赛事公示|competition results|award results|list of winners",
    re.I,
)

BLOCKED_PAGE_TITLES = {
    "client challenge", "just a moment...", "just a moment…", "attention required! | cloudflare",
    "access denied", "404 not found", "page not found", "安全验证", "访问受限", "页面不存在",
}


@dataclass
class PageText:
    title: str
    description: str
    text: str
    associations: list[str] = field(default_factory=list)
    has_citation: bool = False
    repositories: list[RepositoryCandidate] = field(default_factory=list)


def region_for_url(url: str) -> Region:
    host = (urlsplit(url).hostname or "").rstrip(".")
    if host in {"gitee.com", "bilibili.com"} or host.endswith((".cn", ".中国", ".xn--fiqs8s", ".gitee.com", ".bilibili.com")):
        return "cn"
    return "global"


def html_source_text(main) -> str:
    # Keep inline text together while preserving headings, paragraphs and table rows.
    for element in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "tr", "br", "pre", "blockquote"]):
        element.insert_before("\n")
        element.insert_after("\n")
    return "\n".join(clean for line in main.get_text(" ").splitlines() if (clean := normalize_text(line)))


REPOSITORY_ROLES = (
    ("dependency", re.compile(r"第三方|依赖库|依赖项|依赖于|基于|dependency|dependencies|built on|uses\s+library", re.I)),
    ("comparison", re.compile(r"对照|基线|比较|baseline|benchmark implementation|comparison", re.I)),
    ("reference", re.compile(r"引用|参考|reference|example implementation|inspired by", re.I)),
    ("project", re.compile(r"项目(?:的|官方)?(?:代码|源码|仓库)|官方(?:代码|源码|仓库)|本项目|official\s+(?:repository|repo|source)|(?:our|project(?:'s)?)\s+(?:code|source|repository|repo)", re.I)),
)


def repository_link(document: FetchedDocument, link, url: str, index: int) -> RepositoryCandidate:
    container = link.find_parent(["p", "li", "tr", "blockquote", "dd"])
    text = normalize_text((container or link).get_text(" ", strip=True))
    link_text = normalize_text(link.get_text(" ", strip=True))
    role = next((label for label, pattern in REPOSITORY_ROLES if pattern.search(link_text)), "unknown")
    if role == "unknown" and container and len(container.find_all("a", href=True)) == 1:
        role = next((label for label, pattern in REPOSITORY_ROLES if pattern.search(text)), "unknown")
    return RepositoryCandidate(
        url=url, role=role, status="insufficient" if role in {"project", "unknown"} else "not_checked",
        reason="需取得仓库端对项目来源的公开反向链接" if role in {"project", "unknown"}
        else "该链接指向依赖、参考资料或对照实现", source_url=document.url,
        quote=text[:600], anchor=f"链接 {index}", checked_at=document.fetched_at,
    )


def extract_html(document: FetchedDocument) -> PageText:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if normalize_text(title).casefold() in BLOCKED_PAGE_TITLES:
        raise FetchError("来源返回访问验证或错误页，缺少可核验正文")
    description_tag = soup.select_one('meta[name="description"], meta[property="og:description"]')
    description = description_tag.get("content", "") if description_tag else ""
    citation = soup.select_one('meta[name="citation_title" i][content], meta[name="dc.title" i][content]')
    has_citation = citation is not None and bool(str(citation["content"]).strip())
    for element in soup.select("head, script, style, template, noscript, nav, header, footer, [hidden]"):
        if not element.decomposed:
            element.decompose()
    main = (
        soup.select_one("article.markdown-body")
        or soup.select_one("main article")
        or soup.select_one("main, article")
        or soup.body
        or soup
    )
    if (heading := main.select_one("h1")) is not None:
        title = heading.get_text(" ", strip=True) or title
    text = html_source_text(main)
    award_link = ""
    repositories = []
    already_repo = repo_identity(document.url) is not None
    for index, element in enumerate(main.select("a[href]"), 1):
        href = str(element["href"]).strip()
        if not href or href.startswith("#"):
            continue
        try:
            link = urljoin(document.url, href)
            validate_source_url(link)
        except ValueError:
            continue
        if not already_repo and repo_identity(link) is not None:
            repositories.append(repository_link(document, element, link, index))
        if not award_link and COMPETITION_LINK.search(element.get_text(" ", strip=True)):
            award_link = link
    return PageText(title, str(description), text, [award_link] if award_link else [], has_citation, repositories)


def extract_pdf(document: FetchedDocument) -> PageText:
    try:
        reader = PdfReader(BytesIO(document.body))
        if reader.is_encrypted:
            raise FetchError("来源 PDF 已加密")
        fragment = parse_qs(urlsplit(document.url).fragment, keep_blank_values=True)
        pages = reader.pages[:50]
        if "page" in fragment:
            selected = int(fragment["page"][0])
            if not 1 <= selected <= len(reader.pages):
                raise FetchError("来源 PDF 的页码锚点超出范围")
            pages = [reader.pages[selected - 1]]
        text = "\n".join(page.extract_text() for page in pages)
        title = reader.metadata.title if reader.metadata else ""
        return PageText(title or "", "", text)
    except FetchError:
        raise
    except (PyPdfError, ValueError, KeyError, IndexError, OSError, RecursionError):
        raise FetchError("无法提取来源 PDF 的可读文本") from None


def extract_page(document: FetchedDocument) -> PageText:
    if document.content_type == "application/pdf" or document.body.startswith(b"%PDF-"):
        page = extract_pdf(document)
    elif document.content_type in {"text/html", "application/xhtml+xml"}:
        page = extract_html(document)
    elif document.content_type.startswith("text/") or document.content_type == "application/json":
        try:
            text = document.body.decode(document.encoding or "utf-8", errors="replace")
        except LookupError:
            raise FetchError("来源响应字符编码无效") from None
        page = PageText("", "", text)
    else:
        raise FetchError("来源响应中没有可处理的网页、PDF 或文本")
    page.description = normalize_text(page.description.replace("\x00", ""))
    page.text = "\n".join(clean for line in page.text.replace("\x00", "").splitlines() if (clean := normalize_text(line)))
    best_text = max(page.description, page.text, key=len)
    if len(best_text) < 10 or not any(char.isalnum() for char in best_text):
        raise FetchError("来源缺少至少 10 字符的可引用原文")
    fallback = unquote(PurePosixPath(urlsplit(document.url).path).stem)
    page.title = normalize_text(page.title) or normalize_text(fallback) or best_text[:100]
    return page


def make_evidence(document: FetchedDocument, title: str, quote: str, *, api: bool = False) -> SourceEvidence:
    return SourceEvidence(
        title=title,
        domain=urlsplit(document.url).hostname or "",
        url=document.url,
        http_code=document.http_code,
        status=f"{document.http_code} {document.reason} · " + ("API 已对账" if api else "本地快照已存"),
        fetched_at=document.fetched_at,
        quote=normalize_text(quote)[:600].rstrip(),
        snapshot_path=SnapshotStore.path_for(document.url),
    )


def read_repository(
    identity: tuple[str, str, str],
    fetcher: PublicFetcher,
    settings: Settings,
    sources: list[SourceEvidence],
    captures: dict[str, str],
    *, project_source: str = "",
) -> GithubTelemetry | None:
    host, owner, name = identity
    api_base = "https://api.github.com/repos" if host == "github.com" else "https://gitee.com/api/v5/repos"
    api_url = f"{api_base}/{owner}/{name}"
    api_host = urlsplit(api_base).hostname
    token = settings.github_token.get_secret_value() if host == "github.com" else ""

    def api_document(url: str) -> tuple[FetchedDocument, object]:
        document = fetcher.get(url, github_token=token, api=True)
        if urlsplit(document.url).hostname != api_host or urlsplit(document.url).scheme != "https":
            raise FetchError("仓库 API 来源不匹配")
        return document, json.loads(document.body)

    try:
        document, data = api_document(api_url)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("private"):
        return None
    repo_url = data.get("html_url")
    if not isinstance(repo_url, str):
        return None
    try:
        parts = validate_source_url(repo_url)
        canonical = repo_identity(repo_url)
    except ProvenanceError:
        return None
    if (
        parts.hostname not in {"github.com", "gitee.com"}
        or canonical is None
        or tuple(part.casefold() for part in identity) != tuple(part.casefold() for part in canonical)
    ):
        return None

    if project_source and not source_backlink(data.get("homepage"), project_source):
        return GithubTelemetry()

    def count(key: str) -> int:
        value = data.get(key)
        return value if type(value) is int and 0 <= value < 2**63 else 0

    license_info = data.get("license")
    if isinstance(license_info, dict):
        license_info = license_info.get("spdx_id")
    language = data.get("language")
    keys = ("full_name", "html_url", "stargazers_count", "forks_count", "open_issues_count", "description")
    metadata = {key: data[key] for key in keys if key in data}
    if project_source:
        metadata["homepage"] = data["homepage"]
    if isinstance(license_info, str):
        metadata["license"] = license_info
    if isinstance(language, str) and language:
        metadata["language"] = language
    raw_text = json.dumps(metadata, ensure_ascii=False, indent=2)
    repo_name = "/".join(canonical[1:])
    if document.url not in captures:
        sources.append(make_evidence(document, f"{repo_name} 仓库 API 元数据", raw_text, api=True))
        captures[document.url] = raw_text

    commit_iso = ""
    try:
        commits_document, commits = api_document(f"{api_url}/commits?per_page=1")
        first = commits[0]
        commit_iso = first["commit"]["committer"]["date"]
        if not isinstance(commit_iso, str):
            raise ValueError
        parse_timestamp(commit_iso)
    except (ValueError, OverflowError, KeyError, TypeError, IndexError, RecursionError):
        commit_iso = ""
    if commit_iso and commits_document.url not in captures:
        commit_text = json.dumps(
            {"sha": first.get("sha"), "commit": {"committer": {"date": commit_iso}}},
            ensure_ascii=False,
        )
        sources.append(make_evidence(
            commits_document, f"{repo_name} 最近提交 API", commit_text, api=True
        ))
        captures[commits_document.url] = commit_text
    return GithubTelemetry(
        has_repo=True,
        repo=repo_name,
        url=repo_url.removesuffix(".git"),
        stars=count("stargazers_count"),
        forks=count("forks_count"),
        issues=count("open_issues_count"),
        license=license_info if isinstance(license_info, str) else "",
        stack=[language] if isinstance(language, str) and language else [],
        last_commit_iso=commit_iso,
        vitality_note="尚未核验最近提交时间",
    )


def source_backlink(value, project_source: str) -> bool:
    if not isinstance(value, str):
        return False
    try:
        got, expected = (validate_source_url(url) for url in (value, project_source))
    except ValueError:
        return False

    def page(parts):
        return (parts.scheme, parts.hostname.removeprefix("www."), parts.port or 443,
                parts.path.rstrip("/"), parts.query)

    return page(got) == page(expected)


def checked_candidates(page: PageText) -> list[RepositoryCandidate]:
    candidates = {}
    ranked = {"dependency": 0, "comparison": 0, "reference": 0, "project": 1, "unknown": 2}
    for candidate in sorted(page.repositories, key=lambda link: (ranked[link.role], link.url.casefold(), link.quote)):
        identity = repo_identity(candidate.url)
        if identity:
            candidates.setdefault(tuple(part.casefold() for part in identity), candidate)
    return list(candidates.values())


def build_manual_record(
    payload: ManualProject,
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
    *, recorder: "RunRecorder | None" = None,
) -> tuple[IntelligenceRecord, dict[str, str]]:
    sources: list[SourceEvidence] = []
    captures: dict[str, str] = {}
    with open_fetcher(settings, transport) as fetcher:
        extractor = recorder.fetcher(fetcher, "extract") if recorder else fetcher
        telemetry_fetcher = recorder.fetcher(fetcher, "github_telemetry") if recorder else fetcher

        def add_page(url: str) -> tuple[FetchedDocument, PageText]:
            if recorder:
                recorder.found([url])
            document = extractor.get(url)
            try:
                page = extract_page(document)
                check_portal_home(document.url, page.title, page.text, page.associations)
            except FetchError as error:
                if recorder:
                    recorder.reject("extract", url, str(error))
                raise
            if document.url not in captures:
                quote = page.description if len(page.description) >= 10 else page.text
                sources.append(make_evidence(document, page.title, quote))
                captures[document.url] = "\n\n".join(part for part in (page.description, page.text) if part)
            return document, page

        submitted_url = payload.url.strip()
        github = None
        try:
            primary, page = add_page(submitted_url)
            primary_url = primary.url
        except FetchError:
            parts = validate_source_url(submitted_url)
            identity = repo_identity(submitted_url)
            if identity is None or parts.hostname.removeprefix("www.") != identity[0]:
                raise
            github = read_repository(identity, telemetry_fetcher, settings, sources, captures)
            if github is None:
                raise
            primary_url = github.url
            raw_metadata = captures[sources[0].url]
            description = json.loads(raw_metadata).get("description")
            description = normalize_text(description) if isinstance(description, str) else ""
            page = PageText(github.repo, description, description or sources[0].quote)
        candidates = checked_candidates(page)
        seen = {submitted_url, primary_url, *captures}
        for idx, url in enumerate(payload.extra_urls):
            if url.strip() in seen:
                continue
            try:
                document, _ = add_page(url.strip())
            except FetchError as error:
                raise FetchError(f"extraUrls[{idx}] 核验失败（{error}）") from None
            seen.update((url.strip(), document.url))
            if repo_identity(document.url) and not any(repo_identity(link.url) == repo_identity(document.url) for link in candidates):
                candidates.append(RepositoryCandidate(
                    url=document.url, role="unknown", status="not_checked", source_url=primary_url,
                    reason="用户补充的仓库线索，需独立核验归属", origin="user",
                    checked_at=document.fetched_at,
                ))
        search_urls = [link.url for link in candidates if link.role in {"project", "unknown"}]
        for url in [*page.associations, *search_urls[:5]]:
            if url not in seen:
                try:
                    document, _ = add_page(url)
                except FetchError:
                    continue
                seen.update((url, document.url))

        if (identity := repo_identity(primary_url)) and repo_identity(submitted_url) == identity:
            github = github or read_repository(identity, telemetry_fetcher, settings, sources, captures)
            if github:
                candidates.insert(0, RepositoryCandidate(
                    url=github.url, role="project", status="matched", reason="输入直接指向该公开仓库",
                    source_url=sources[0].url, quote=github.repo, checked_at=sources[0].fetched_at,
                    evidence_urls=[source.url for source in sources if repo_identity(source.url) == identity],
                ))
        else:
            proven = []
            for index, candidate in enumerate(candidates):
                if candidate.role != "project":
                    continue
                identity = repo_identity(candidate.url)
                metadata = read_repository(identity, telemetry_fetcher, settings, sources, captures,
                                           project_source=primary_url) if identity else None
                if metadata is None:
                    candidates[index] = candidate.model_copy(update={
                        "status": "fetch_failed", "reason": "仓库接口未取得可用的公开元数据",
                    })
                elif metadata.has_repo:
                    candidates[index] = candidate.model_copy(update={
                        "status": "matched", "reason": "项目原文标明官方仓库，公开仓库主页反向指向该项目原文",
                        "evidence_urls": [source.url for source in sources if repo_identity(source.url) == identity],
                    })
                    proven.append(metadata)
            if len(proven) == 1:
                github = proven[0]
        github = github or GithubTelemetry()

    region = region_for_url(primary_url) if payload.region == "auto" else payload.region
    name = page.title[:160]
    if github.has_repo and repo_identity(primary_url) is not None:
        name = github.repo
    summary = page.description if len(page.description) >= 80 else page.text or page.description
    key = hashlib.sha256(primary_url.encode("utf-8")).hexdigest()[:24]
    paper_url = urlsplit(primary_url)
    section = None
    if payload.section == "papers" and (
        page.has_citation or paper_url.hostname in {"arxiv.org", "export.arxiv.org", "openalex.org", "api.openalex.org", "doi.org"}
        or (paper_url.hostname == "huggingface.co" and paper_url.path.startswith("/papers/"))
    ):
        section = "papers"
    return IntelligenceRecord(
        id=f"manual-{key}",
        section=section,
        region=region,
        topic=normalize_text(payload.topic) or "未分类",
        name=name,
        subtitle=page.description[:120],
        summary=normalize_text(summary)[:220],
        github=github,
        repository_candidates=candidates,
        sources=sources,
    ), captures

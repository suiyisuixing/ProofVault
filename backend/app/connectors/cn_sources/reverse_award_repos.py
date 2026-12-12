"""Find public solution repositories that disclose a domestic competition result.

Repository statements are leads. The organizer record, team attribution and award date
still have to be verified by the existing research workflow.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
import re
from urllib.parse import quote, urlsplit

from app.analytics.diligence_repository import CODE_SUFFIXES, IGNORED_PATHS, decoded_file, license_id, repo_endpoints
from app.analytics.noise_filter import category_for
from app.connectors.cn_sources.gitee_bilibili_connector import GITEE_SEARCH
from app.connectors.common import query_url, read_json, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import iso_utc, normalize_text, repo_identity
from app.research.signals import timestamp


GITHUB_SEARCH = "https://api.github.com/search/repositories"
GITEE_API_SEARCH = "https://gitee.com/api/v5/search/repositories"
SEARCH_TERMS = (
    ("AdventureX", "prize"),
    ("天池", "冠军"),
    ("魔搭", "获奖"),
    ("ModelScope", "competition"),
    ("DataFountain", "一等奖"),
    ("挑战杯", "金奖"),
    ("计算机设计大赛", "获奖"),
    ("国创赛", "金奖"),
)
EVENTS = {
    "AdventureX": re.compile(r"(?<![A-Za-z0-9_])adventure[- ]?x(?![A-Za-z])", re.I),
    "天池": re.compile(r"天池|(?<![A-Za-z])tianchi(?![A-Za-z])|Alibaba Cloud Data\s*\+\s*AI (?:Global )?Competition", re.I),
    "魔搭 ModelScope": re.compile(
        r"(?:魔搭(?:社区)?|\bmodelscope\b).{0,25}(?:竞赛|挑战赛|大赛|黑客松|赛道|competition|hackathon|contest)"
        r"|(?:竞赛|挑战赛|黑客松|competition|hackathon).{0,18}(?:魔搭(?:社区)?|\bmodelscope\b)", re.I,
    ),
    "DataFountain": re.compile(r"\bdata\s*fountain\b|数据竞赛平台DataFountain", re.I),
    "挑战杯": re.compile("挑战杯"),
    "中国大学生计算机设计大赛": re.compile("计算机设计大赛"),
    "中国国际大学生创新大赛": re.compile("国创赛|中国国际大学生创新大赛"),
    "飞桨": re.compile(r"(?:飞桨|PaddlePaddle).{0,25}(?:比赛|挑战赛|竞赛|大赛|赛道|competition|contest)", re.I),
}
AWARD = re.compile(
    r"特等奖|[一二三1-3]等奖|金奖|银奖|铜奖|冠军|亚军|季军|第\s*[一二三1-3]\s*名"
    r"|\b(?:grand\s+prize|(?:first|second|third)\s+(?:prize|place)|[123](?:st|nd|rd)\s+place"
    r"|(?:gold|silver|bronze)\s+medal|top\s*1)\b", re.I,
)
RESOURCE_TITLES = re.compile(r"竞赛.{0,4}(?:合集|汇总)|方案.{0,4}(?:合集|汇总)|比赛开源汇总"
                             r"|competition[-_ ]baseline|(?:^|[/_ -])top[-_ ]?solutions(?:$|[/_ -])", re.I)
OFFICIAL_HOSTS = {
    "adventure-x.cn", "adventure-x.org", "tianchi.aliyun.com", "modelscope.cn", "datafountain.cn",
    "aistudio.baidu.com", "blcu.edu.cn", "moe.gov.cn", "tiaozhanbei.net",
}
URL = re.compile(r"https?://[^\s<>()\[\]\"']+")
CODE_BLOCK = re.compile(r"(?ms)^ {0,3}(?:```|~~~).*?^ {0,3}(?:```|~~~)[^\n]*")
README_LENGTH = 100_000
SEARCH_RESULTS = 8
MAX_INSPECTIONS = 10


@dataclass(frozen=True)
class ReverseAwardRepo:
    url: str
    title: str
    event: str
    award: str
    quote: str
    documents: tuple[FetchedDocument, ...]
    official_urls: tuple[str, ...]
    disclosure_document: FetchedDocument
    latest_commit_at: str = ""
    code_files: int = 0
    license_spdx: str = ""


@dataclass(frozen=True)
class ReverseAwardDiscovery:
    candidates: tuple[ReverseAwardRepo, ...]
    diagnostics: dict[str, dict[str, int]]


def disclosure(text: str) -> tuple[str, str, str] | None:
    """Recognize an explicit placing close to the event in human-visible text."""
    src = text[:README_LENGTH]
    visible = CODE_BLOCK.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), src)
    excerpts = re.finditer(r"(?s)\S(?:.*?)(?=\n[ \t]*\n|\Z)", visible)
    for excerpt in excerpts:
        original = src[excerpt.start():excerpt.end()]
        block = URL.sub(lambda m: " " * (m.end() - m.start()), excerpt.group())
        matches = [(event, match) for event, pattern in EVENTS.items() for match in pattern.finditer(block)]
        for placement in AWARD.finditer(block):
            nearby = [(abs(match.start() - placement.start()), event, match) for event, match in matches
                      if abs(match.start() - placement.start()) <= 145]
            if not nearby:
                continue
            _, event, marker = min(nearby, key=lambda candidate: candidate[0])
            start = max(0, min(marker.start(), placement.start()) - 36)
            stop = min(len(block), max(marker.end(), placement.end()) + 46)
            context = original[start:stop]
            if re.search(r"奖金池|奖池|\bprize pool\b|奖项设置|竞赛规则|参赛须知", context, re.I):
                continue
            return event, normalize_text(placement.group()), normalize_text(context)
    return None


def repository_url(value: str, platform: str | None = None) -> str:
    identity = repo_identity(value) if valid_link(value) else None
    if not identity or (platform and identity[0] != platform):
        return ""
    return "https://" + identity[0] + "/" + "/".join(identity[1:])


def allowed_organizer_links(text: str) -> tuple[str, ...]:
    links = {}
    for match in URL.finditer(text[:README_LENGTH]):
        value = valid_link(match.group().rstrip(".,。，；"))
        if not value:
            continue
        host = (urlsplit(value).hostname or "").casefold()
        if any(host == known or host.endswith("." + known) for known in OFFICIAL_HOSTS):
            links[value] = None
    return tuple(links)[:8]


def source_count(payload: object) -> int:
    rows = payload.get("tree") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return 0
    code: list[int] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("type") != "blob" or row.get("mode") == "120000":
            continue
        name, size = row.get("path"), row.get("size")
        if not isinstance(name, str) or type(size) is not int or size < 80:
            continue
        path = PurePosixPath(name.casefold())
        if (path.suffix in CODE_SUFFIXES and not IGNORED_PATHS.intersection(path.parts)
                and not path.name.endswith(".min.js") and path.name != "__init__.py"):
            code.append(size)
    return len(code) if len(code) >= 3 and sum(code) >= 1_024 else 0


def scoped_json(fetcher: PublicFetcher, url: str, *, token: str = "") -> tuple[FetchedDocument, object]:
    source = urlsplit(url)

    def same_api(target: str) -> bool:
        other = urlsplit(target)
        return other.scheme == "https" and other.netloc == source.netloc and other.path == source.path

    return read_json(fetcher.scoped(same_api), url, token=token)


def optional_latest_commit(fetcher: PublicFetcher, base: str, token: str) -> tuple[str, FetchedDocument | None]:
    try:
        document, rows = scoped_json(fetcher, query_url(base + "/commits", per_page=1), token=token)
    except FetchError:
        return "", None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return "", None
    commit = rows[0].get("commit")
    committer = commit.get("committer") if isinstance(commit, dict) else None
    date = committer.get("date") if isinstance(committer, dict) else None
    observed = timestamp(document.fetched_at)
    last = timestamp(date) if isinstance(date, str) else None
    return (iso_utc(last), document) if last and observed and last <= observed else ("", None)


def inspect_award_repository(
    fetcher: PublicFetcher, url: str, *, github_token: str = "",
) -> ReverseAwardRepo | None:
    """Check one public repository without treating self-declared awards as confirmed."""
    url = repository_url(url)
    identity = repo_identity(url) if url else None
    if not identity:
        return None
    _, _, name = identity
    if category_for(title=name, urls=(url,)) == "resource_list" or RESOURCE_TITLES.search(name):
        return None

    _, base = repo_endpoints(identity)
    token = github_token if identity[0] == "github.com" else ""
    try:
        metadata, payload = scoped_json(fetcher, base, token=token)
        if (not isinstance(payload, dict) or payload.get("private") is not False or payload.get("fork") is True
                or payload.get("mirror_url") or payload.get("temp_clone_token") or payload.get("visibility") in {"internal", "private"}
                or repository_url(str(payload.get("html_url", ""))).casefold() != url.casefold()):
            return None
        description = str(payload.get("description") or "")
        if (category_for(title=f"{name} {description[:160]}", urls=(url,)) == "resource_list"
                or RESOURCE_TITLES.search(description[:160])):
            return None
        branch = payload.get("default_branch")
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_./-]{1,160}", branch):
            return None

        readme_doc, readme_data = scoped_json(fetcher, query_url(base + "/readme", ref=branch), token=token)
        body = decoded_file(readme_data)
        if not body:
            return None
        readme = body.decode("utf-8", errors="replace")
        repo_disclosure = disclosure(readme)
        award = repo_disclosure or disclosure(description)
        if not award:
            return None
        event, placing, snippet = award
        tree_doc, tree = scoped_json(
            fetcher, query_url(base + "/git/trees/" + quote(branch, safe=""), recursive=1), token=token,
        )
        if not (files := source_count(tree)):
            return None
    except FetchError:
        return None

    readme_link = str(readme_data.get("html_url", "")) if isinstance(readme_data, dict) else ""
    if not readme_link.casefold().startswith(url.casefold() + "/blob/") or not valid_link(readme_link):
        readme_link = readme_doc.url
    frozen_readme = replace(readme_doc, url=readme_link, body=body, content_type="text/plain", encoding="utf-8")
    latest, commit_doc = optional_latest_commit(fetcher, base, token)
    docs = (metadata, frozen_readme, tree_doc, commit_doc) if commit_doc else (metadata, frozen_readme, tree_doc)
    return ReverseAwardRepo(url, name, event, placing, snippet, docs, allowed_organizer_links(readme),
                            frozen_readme if repo_disclosure else metadata, latest, files,
                            license_id(payload.get("license")))


def read_search_rows(payload: object, provider: str) -> list[tuple[str, str]]:
    if provider == "github":
        rows = payload.get("items", []) if isinstance(payload, dict) else []
        platform = "github.com"
    elif isinstance(payload, dict):
        hits = payload.get("hits")
        rows = hits.get("hits", []) if isinstance(hits, dict) else []
        platform = "gitee.com"
    else:
        rows, platform = payload, "gitee.com"
    results = []
    if not isinstance(rows, list):
        return results
    for row in rows[:SEARCH_RESULTS]:
        if not isinstance(row, dict) or row.get("private") or row.get("fork"):
            continue
        fields = row.get("fields")
        if isinstance(fields, dict):
            urls, descriptions = fields.get("url", []), fields.get("description", [])
            link = urls[0] if isinstance(urls, list) and urls else ""
            description = descriptions[0] if isinstance(descriptions, list) and descriptions else ""
        else:
            link, description = row.get("html_url", ""), row.get("description", "")
        if isinstance(link, str) and (url := repository_url(link, platform)):
            results.append((url, str(description or "")))
    return results


def discover_award_repositories(
    fetcher: PublicFetcher, *, github_token: str = "", limit: int = 5,
) -> ReverseAwardDiscovery:
    """Try bounded search results from both providers, then check public evidence."""
    if limit <= 0:
        return ReverseAwardDiscovery((), {})
    limit = min(limit, 8)
    searcher = fetcher.fast_requests(connect=2.5, read=4).limited(13)
    freshness = (datetime.now(UTC).date() - timedelta(days=800)).isoformat()
    diagnostics = {provider: {"requests": 0, "succeeded": 0, "limited": 0, "matches": 0}
                   for provider in ("github", "gitee")}

    def collect(provider: str) -> list[tuple[str, str]]:
        stats = diagnostics[provider]
        candidates = []
        gitee_endpoint = GITEE_API_SEARCH
        for event, merit in SEARCH_TERMS:
            if provider == "github":
                query = f'"{event}" "{merit}" in:description,readme fork:false is:public pushed:>={freshness}'
                url = query_url(GITHUB_SEARCH, q=query, per_page=SEARCH_RESULTS)
            else:
                query = f"{event} {merit}"
                if gitee_endpoint == GITEE_API_SEARCH:
                    try:
                        stats["requests"] += 1
                        _, data = scoped_json(searcher.limited(2), query_url(gitee_endpoint, q=query, per_page=SEARCH_RESULTS))
                    except FetchError:
                        # The normal Gitee search UI remains usable when the legacy endpoint is unavailable.
                        gitee_endpoint = GITEE_SEARCH
                    else:
                        stats["succeeded"] += 1
                        hits = read_search_rows(data, provider)
                        stats["matches"] += len(hits)
                        candidates.extend(hits)
                        continue
                url = query_url(gitee_endpoint, q=query, size=SEARCH_RESULTS)
            try:
                stats["requests"] += 1
                _, data = scoped_json(searcher, url, token=github_token if provider == "github" else "")
            except FetchError as error:
                if error.status_code in (403, 429):
                    stats["limited"] += 1
                    break
                continue
            stats["succeeded"] += 1
            hits = read_search_rows(data, provider)
            stats["matches"] += len(hits)
            candidates.extend(hits)
        return candidates

    with ThreadPoolExecutor(max_workers=2) as pool:
        hits = list(pool.map(collect, diagnostics))
    found: dict[str, tuple[str, str]] = {}
    for source in hits:
        for url, summary in source:
            if not RESOURCE_TITLES.search(urlsplit(url).path) and not RESOURCE_TITLES.search(summary[:160]):
                found.setdefault(url.casefold(), (url, summary))
    ordered = sorted(found.values(), key=lambda item: disclosure(item[1]) is None)[:MAX_INSPECTIONS]
    verifier = fetcher.fast_requests(connect=3, read=5).limited(18)
    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = pool.map(lambda hit: inspect_award_repository(verifier, hit[0], github_token=github_token), ordered)
        candidates = tuple(result for result in checked if result is not None)[:limit]
    return ReverseAwardDiscovery(candidates, diagnostics)

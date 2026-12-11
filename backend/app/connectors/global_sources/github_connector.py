import base64
import json
import re
import tomllib
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.config import Settings
from app.connectors.common import Candidate, Capture, capture, query_url, raw_metrics, read_json, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.manual_ingest import extract_page, read_repository
from app.provenance_gate import normalize_text, parse_timestamp, repo_identity
from app.schemas import GithubTelemetry

GITHUB_API = "https://api.github.com"
MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod")
TAG_NAMES = {
    "fastapi": "FastAPI", "django": "Django", "flask": "Flask", "torch": "PyTorch",
    "transformers": "Transformers", "langchain": "LangChain", "pydantic": "Pydantic",
    "express": "Express", "react": "React", "vue": "Vue", "next": "Next.js",
    "axios": "Axios", "vite": "Vite", "serde": "Serde", "tokio": "Tokio",
    "axum": "Axum", "gin": "Gin", "cobra": "Cobra", "echo": "Echo",
}
STAR_PLACEHOLDER = "近 30 天增速待累计公开观测"


@dataclass
class RepoDetails:
    telemetry: GithubTelemetry
    evidence: list[Capture]
    summary: str = ""


def github_site_urls(document: FetchedDocument, *, trending: bool, limit: int) -> list[Candidate]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    selector = "article h2 a[href]" if trending else "h3 a[href], a.v-align-middle[href], [data-testid='results-list'] a[href]"
    repos: dict[str, Candidate] = {}
    for tag in soup.select(selector):
        url = valid_link(str(tag["href"]), document.url)
        if url and (ref := repo_identity(url)) and ref[0] == "github.com":
            repos.setdefault(url, Candidate(url, "/".join(ref[1:])))
        if len(repos) == limit:
            break
    return list(repos.values())


def github_search(fetcher: PublicFetcher, query: str, limit: int, token: str, *, sort: str) -> list[Candidate]:
    url = query_url(f"{GITHUB_API}/search/repositories", q=query, sort=sort, per_page=limit)
    response = api_object(fetcher, url, token)
    if response is None:
        return []
    document, data = response
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    candidates = []
    for row in rows[:limit]:
        if not isinstance(row, dict) or row.get("private") or row.get("visibility") not in (None, "public"):
            continue
        url = valid_link(row["html_url"]) if isinstance(row.get("html_url"), str) else ""
        ref = repo_identity(url) if url else None
        if ref is None or ref[0] != "github.com" or not url.startswith("https://github.com/"):
            continue
        name = "/".join(ref[1:])
        if isinstance(row.get("full_name"), str) and row["full_name"].casefold() != name.casefold():
            continue
        metadata = {key: row[key] for key in (
            "full_name", "html_url", "stargazers_count", "forks_count", "open_issues_count",
            "license", "language", "description", "pushed_at", "topics",
        ) if key in row}
        if isinstance(metadata.get("license"), dict):
            metadata["license"] = metadata["license"].get("spdx_id")
        proof = capture(document, f"{name} · GitHub Search 仓库元数据",
                        json.dumps(metadata, ensure_ascii=False), api=True)
        candidates.append(Candidate(url, name, proof, repo_metadata=metadata))
    return candidates


def discover_github(
    fetcher: PublicFetcher, query: str, limit: int, token: str, *, radar: bool, expanded: bool = False,
) -> list[Candidate]:
    trending = "https://github.com/trending?since=daily"
    search = f"{query} stars:>20".strip()

    def page(url: str, is_trending: bool) -> list[Candidate]:
        try:
            hits = github_site_urls(fetcher.get(url), trending=is_trending, limit=limit)
        except FetchError:
            return []
        if is_trending and query:
            terms = [term.casefold() for term in re.findall(r"[\w-]{2,}", query)]
            hits = [hit for hit in hits if any(term in hit.title.casefold() for term in terms)]
        return hits

    if expanded:
        active_since = (datetime.now(UTC).date() - timedelta(days=30)).isoformat()
        recent = f"{search} pushed:>={active_since}"
        with ThreadPoolExecutor(max_workers=4) as workers:
            searches = [
                workers.submit(github_search, fetcher, search, limit, token, sort="stars"),
                workers.submit(github_search, fetcher, recent, limit, token, sort="updated"),
                workers.submit(page, trending, True),
                workers.submit(page, "https://github.com/trending?since=weekly", True),
            ]
            sources = [work.result() for work in searches]
        api_repos = {item.url.casefold(): item for group in sources[:2] for item in group}
        candidates = {}
        for row in zip_longest(*sources):
            for hit in row:
                if hit:
                    key = hit.url.casefold()
                    candidates.setdefault(key, api_repos.get(key, hit))
        if candidates:
            return list(candidates.values())[:limit]
    else:
        if radar and not query and (hits := page(trending, True)):
            return hits
        if hits := github_search(fetcher, search, limit, token, sort="updated" if radar else "stars"):
            return hits
    site = query_url("https://github.com/search", q=search, type="repositories")
    return page(site, False) or page(trending, True)


def api_object(fetcher: PublicFetcher, url: str, token: str) -> tuple[FetchedDocument, object] | None:
    try:
        document, data = read_json(fetcher, url, token=token)
        expected = urlsplit(url)
        final = urlsplit(document.url)
        if final.scheme == "https" and final.hostname == expected.hostname and final.port in {None, 443}:
            return document, data
    except FetchError:
        pass
    return None


def file_content(fetcher: PublicFetcher, url: str, token: str) -> tuple[FetchedDocument, str] | None:
    response = api_object(fetcher, url, token)
    if response is None:
        return None
    document, data = response
    if not isinstance(data, dict) or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
        return None
    try:
        text = base64.b64decode("".join(data["content"].split()), validate=True).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    if len(normalize_text(text)) >= 10:
        return document, text
    return None


def dependency_tags(filename: str, content: str) -> list[str]:
    try:
        if filename == "package.json":
            data = json.loads(content)
            names = [*data.get("dependencies", {}), *data.get("devDependencies", {})]
        elif filename == "Cargo.toml":
            names = list(tomllib.loads(content).get("dependencies", {}))
        elif filename == "pyproject.toml":
            data = tomllib.loads(content)
            names = list(data.get("project", {}).get("dependencies", []))
            names.extend(data.get("tool", {}).get("poetry", {}).get("dependencies", {}))
        else:
            names = [path.rsplit("/", 1)[-1] for path in re.findall(r"([\w.]+(?:/[\w.-]+)+)\s+v\d", content)]
    except (AttributeError, ValueError, TypeError, RecursionError):
        return []
    normalized = [re.split(r"[^A-Za-z0-9_-]", str(name), maxsplit=1)[0].lower() for name in names]
    return list(dict.fromkeys(TAG_NAMES[name] for name in normalized if name in TAG_NAMES))


def site_repo_details(document: FetchedDocument, identity: tuple[str, str, str]) -> RepoDetails | None:
    final = repo_identity(document.url)
    if final is None or tuple(part.casefold() for part in final) != tuple(part.casefold() for part in identity):
        return None
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    repo = "/".join(final[1:])
    marker = soup.select_one(
        'meta[name="octolytics-dimension-repository_nwo"], meta[name="octolytics-dimension-repository_id"], '
        'article.markdown-body, #repo-content-pjax-container, #project-left-side-contaner'
    )
    if marker is None:
        return None
    try:
        page = extract_page(document)
    except FetchError:
        return None
    fragments = [page.description, page.text]
    fields: dict[str, int] = {}
    for key, ending in (("stars", "/stargazers"), ("forks", "/forks"), ("issues", "/issues")):
        link = soup.select_one(f'a[href$="{ending}"]')
        if link:
            raw = " ".join(filter(None, (str(link.get("title", "")), str(link.get("aria-label", "")), link.get_text(" ", strip=True))))
            number = re.search(r"(?<![\w.])\d[\d,]*(?![\d.km])", raw, re.I)
            if number:
                value = int(number[0].replace(",", ""))
                if value < 2**63:
                    fragments.append(f"{key}: {raw}")
                    fields[key] = value
    last_commit_iso = ""
    timestamp = soup.select_one('#latest-commit relative-time[datetime], [data-testid="latest-commit"] relative-time[datetime]')
    if timestamp:
        value = str(timestamp["datetime"])
        try:
            parse_timestamp(value)
            last_commit_iso = value
            fragments.append(value)
        except (ValueError, OverflowError):
            pass
    text = "\n".join(filter(None, fragments))
    evidence = capture(document, repo, text, quote=page.description or page.text, metrics=raw_metrics(page.text))
    return RepoDetails(
        GithubTelemetry(has_repo=True, repo=repo, url=document.url, last_commit_iso=last_commit_iso,
                        stars_delta=STAR_PLACEHOLDER, **fields),
        [evidence],
        (page.description or page.text)[:220],
    )


class RepositoryPageCache:
    """Reuse a recent verified public repository page across collection runs."""

    def __init__(self, ttl: float = 900, max_entries: int = 48):
        self.entries: OrderedDict[str, tuple[float, FetchedDocument]] = OrderedDict()
        self.pending: dict[str, Future[FetchedDocument]] = {}
        self.ttl = ttl
        self.max_entries = max_entries
        self.lock = Lock()

    def read(self, fetcher: PublicFetcher, url: str) -> FetchedDocument:
        with self.lock:
            cached = self.entries.get(url)
            if cached and cached[0] > monotonic():
                self.entries.move_to_end(url)
                return cached[1]
            self.entries.pop(url, None)
            existing = self.pending.get(url)
            pending: Future[FetchedDocument] = existing if existing else Future()
            self.pending[url] = pending
        if existing:
            return existing.result()
        try:
            document = fetcher.get(url)
            if repo_identity(document.url) == repo_identity(url) and len(document.body) <= 2 * 1024 * 1024:
                with self.lock:
                    self.entries[url] = monotonic() + self.ttl, document
                    self.entries.move_to_end(url)
                    while len(self.entries) > self.max_entries:
                        self.entries.popitem(last=False)
            pending.set_result(document)
            return document
        except BaseException as error:
            pending.set_exception(error)
            raise
        finally:
            with self.lock:
                self.pending.pop(url, None)


def search_repo_details(candidate: Candidate, document: FetchedDocument) -> RepoDetails | None:
    row = candidate.repo_metadata
    identity = repo_identity(candidate.url)
    if row is None or identity is None or repo_identity(document.url) != identity:
        return None
    counts = [row.get(key) for key in ("stargazers_count", "forks_count", "open_issues_count")]
    if not all(type(value) is int and 0 <= value < 2**63 for value in counts):
        return None
    # pushed_at describes repository activity, not the last default-branch commit.
    site = site_repo_details(document, identity)
    if site is None:
        try:
            page = extract_page(document)
            text = "\n\n".join(part for part in (page.description, page.text) if part)
            site = RepoDetails(GithubTelemetry(), [capture(document, candidate.title, text)], page.description or page.text)
        except FetchError:
            return None
    if candidate.support is None:
        return None
    license_name = row.get("license")
    language = row.get("language")
    telemetry = GithubTelemetry(
        has_repo=True, repo=candidate.title, url=candidate.url, stars=counts[0], forks=counts[1], issues=counts[2],
        license=license_name if isinstance(license_name, str) and license_name != "NOASSERTION" else "",
        stack=[language] if isinstance(language, str) and language else [],
        last_commit_iso=site.telemetry.last_commit_iso, stars_delta=STAR_PLACEHOLDER,
        vitality_note="尚未核验最近提交时间",
    )
    description = row.get("description")
    return RepoDetails(telemetry, [*site.evidence, candidate.support],
                       description if isinstance(description, str) and description else site.summary)


def enrich_repo(
    fetcher: PublicFetcher, settings: Settings, url: str, *,
    site_document: FetchedDocument | None = None, deep: bool = True,
) -> RepoDetails | None:
    identity = repo_identity(url)
    if identity is None:
        return None
    provider, owner, name = identity
    token = settings.github_token.get_secret_value() if provider == "github.com" else ""
    api = f"{GITHUB_API}/repos" if provider == "github.com" else "https://gitee.com/api/v5/repos"
    api_url = f"{api}/{owner}/{name}"
    sources, captures = [], {}
    telemetry = read_repository(identity, fetcher, settings, sources, captures)
    if telemetry is None:
        try:
            page = site_document or fetcher.get(url)
            return site_repo_details(page, identity)
        except FetchError:
            return None

    evidence = [Capture(source, captures[source.url]) for source in sources]
    stack = list(telemetry.stack)
    readme = file_content(fetcher, f"{api_url}/readme", token)
    summary = ""
    if readme:
        document, text = readme
        evidence.append(capture(document, f"{telemetry.repo} README", text, api=True, metrics=raw_metrics(text)))
        summary = normalize_text(text)[:220]
    elif site_document:
        try:
            page = extract_page(site_document)
            text = page.text or page.description
            evidence.append(capture(site_document, f"{telemetry.repo} 仓库正文", text, metrics=raw_metrics(text)))
            summary = text[:220]
        except FetchError:
            pass

    if provider == "github.com" and deep:
        languages = api_object(fetcher, f"{api_url}/languages", token)
        if languages and isinstance(languages[1], dict):
            document, data = languages
            valid = {
                name: total for name, total in data.items()
                if isinstance(name, str) and type(total) is int and 0 < total < 2**63
            }
            total_bytes = sum(valid.values())
            if total_bytes:
                ranked = sorted(valid, key=valid.get, reverse=True)[:8]
                stack = [f"{key} {100 * valid[key] / total_bytes:.1f}%" for key in ranked]
                payload = json.dumps(valid, ensure_ascii=False)
                if len(payload) >= 10:
                    evidence.append(capture(document, f"{telemetry.repo} 语言字节数", payload, api=True))

        root = api_object(fetcher, f"{api_url}/contents", token)
        if root and isinstance(root[1], list):
            files = {row.get("name") for row in root[1] if isinstance(row, dict) and isinstance(row.get("name"), str)}
            for filename in MANIFESTS:
                if filename not in files:
                    continue
                supported = file_content(fetcher, f"{api_url}/contents/{filename}", token)
                if supported:
                    document, content = supported
                    stack.extend([filename, *dependency_tags(filename, content)])
                    evidence.append(capture(document, f"{telemetry.repo} {filename}", content, api=True))
    updated = telemetry.model_copy(update={"stack": list(dict.fromkeys(stack)), "stars_delta": STAR_PLACEHOLDER})
    return RepoDetails(updated, evidence, summary)

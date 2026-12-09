import base64
import json
import re
import tomllib
from dataclasses import dataclass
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


def discover_github(fetcher: PublicFetcher, query: str, limit: int, token: str, *, radar: bool) -> list[Candidate]:
    trending = "https://github.com/trending?since=daily"
    if radar:
        try:
            if hits := github_site_urls(fetcher.get(trending), trending=True, limit=limit):
                return hits
        except FetchError:
            pass
    search = f"{query} stars:>20".strip()
    url = query_url(f"{GITHUB_API}/search/repositories", q=search, sort="updated" if radar else "stars", per_page=limit)
    try:
        document, data = read_json(fetcher, url, token=token)
        if urlsplit(document.url).hostname != "api.github.com":
            raise FetchError("GitHub 搜索 API 来源不匹配")
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return [
                Candidate(link, str(row.get("full_name", "")))
                for row in data["items"][:limit]
                if isinstance(row, dict) and not row.get("private")
                and isinstance(row.get("html_url"), str)
                and (link := valid_link(row["html_url"]))
                and (ref := repo_identity(link)) and ref[0] == "github.com"
            ]
    except FetchError:
        pass
    site = query_url("https://github.com/search", q=search, type="repositories")
    for url, is_trending in ((site, False), (trending, True)):
        if radar and is_trending:
            continue
        try:
            hits = github_site_urls(fetcher.get(url), trending=is_trending, limit=limit)
        except FetchError:
            continue
        if is_trending and query and not radar:
            terms = [term.casefold() for term in re.findall(r"[\w-]{2,}", query)]
            hits = [hit for hit in hits if any(term in hit.title.casefold() for term in terms)]
        if hits:
            return hits
    return []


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


def enrich_repo(
    fetcher: PublicFetcher, settings: Settings, url: str, *, site_document: FetchedDocument | None = None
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

    if provider == "github.com":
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

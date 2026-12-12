"""Recognize explicit public code links without inferring project ownership."""

import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.provenance_gate import repo_identity

WEB_HOSTS = {"github.com", "gitee.com"}
SITE_PAGES = {
    "apps", "collections", "enterprise", "events", "explore", "features", "gists",
    "login", "marketplace", "notifications", "organizations", "orgs", "search",
    "security", "settings", "sponsors", "topics", "trending", "users",
}
CODE_PAGES = {"blob", "commit", "releases", "tree"}
LITERAL_URL = re.compile(
    r"(?<![\w.@/:-])(?:(?:https?:)?//)?(?:www\.)?(?:github|gitee)\.com/"
    r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./%-]+)?",
    re.IGNORECASE,
)


def repository_link(value: str) -> str:
    value = value.strip().rstrip(".,;").removeprefix("//")
    if not value.startswith(("http://", "https://")):
        value = "https://" + value
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().removeprefix("www.")
        segments = parts.path.strip("/").split("/")
        if (host not in WEB_HOSTS or parts.username is not None or parts.password is not None
                or parts.port not in {None, 80, 443} or len(segments) < 2
                or segments[0].lower() in SITE_PAGES
                or (len(segments) > 2 and segments[2] not in CODE_PAGES)):
            return ""
        identity = repo_identity(f"https://{host}/" + "/".join(segments[:2]))
    except ValueError:
        return ""
    return f"https://{identity[0]}/{identity[1]}/{identity[2]}" if identity else ""


def extract_repository_links(content: str) -> tuple[str, ...]:
    soup = BeautifulSoup(content[:160_000], "html.parser")
    area = soup.select_one("#js_content, [itemprop=articleBody], article, main") or soup
    for element in area.select("script, style, nav, footer, template"):
        element.decompose()
    candidates = [str(link["href"]) for link in area.find_all("a", href=True, limit=150)]
    candidates.extend(match.group() for match in LITERAL_URL.finditer(area.get_text(" ", strip=True)))
    links: dict[str, str] = {}
    for candidate in candidates:
        if url := repository_link(candidate):
            links.setdefault(url.casefold(), url)
            if len(links) == 8:
                break
    return tuple(links.values())

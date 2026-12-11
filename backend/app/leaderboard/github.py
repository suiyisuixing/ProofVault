import json
import re
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup

from app.connectors.common import query_url, valid_link
from app.connectors.global_sources.github_connector import GITHUB_API, api_object
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.leaderboard.models import WINDOW_DAYS, BoardQuery, LeaderboardItem
from app.provenance_gate import parse_timestamp, repo_identity

PERIOD_TEXT = {"daily": "today", "weekly": "this week", "monthly": "this month"}


def repo_name(url: str) -> str:
    try:
        identity = repo_identity(url)
    except ValueError:
        return ""
    return "/".join(identity[1:]) if identity and identity[0] == "github.com" else ""


def github_count(value) -> int | None:
    if type(value) is int and 0 <= value < 2**63:
        return value
    if isinstance(value, str) and re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", value.strip(), re.ASCII):
        digits = value.strip().replace(",", "")
        if len(digits) <= 19 and int(digits) < 2**63:
            return int(digits)
    return None


def activity(value: object, now: datetime) -> str:
    if isinstance(value, str):
        try:
            days = (now - parse_timestamp(value)).days
            return "24 小时内" if days == 0 else f"{days} 天前" if days > 0 else ""
        except (ValueError, OverflowError):
            pass
    return ""


def text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def api_item(data: object, source: str, now: datetime) -> LeaderboardItem | None:
    if not isinstance(data, dict) or data.get("private") or data.get("visibility") not in (None, "public"):
        return None
    url = valid_link(data.get("html_url", "")) if isinstance(data.get("html_url"), str) else ""
    repo = repo_name(url)
    if not repo or not url.startswith("https://github.com/"):
        return None
    if data.get("full_name") and text(data["full_name"]).casefold() != repo.casefold():
        return None
    stars = data.get("stargazers_count")
    forks = data.get("forks_count")
    if type(stars) is not int or type(forks) is not int or github_count(stars) is None or github_count(forks) is None:
        return None
    license_data = data.get("license")
    license_name = text(license_data.get("spdx_id") if isinstance(license_data, dict) else license_data)
    return LeaderboardItem(
        repo=repo, name=repo.split("/", 1)[1], url=url, description=text(data.get("description")),
        language=text(data.get("language")), license=license_name if license_name != "NOASSERTION" else "",
        stars=stars, forks=forks, last_activity=activity(data.get("pushed_at"), now), source_url=source,
    )


def search(fetcher: PublicFetcher, query: BoardQuery, token: str, now: datetime):
    language = f' language:"{query.language}"' if query.language else ""
    url = query_url(f"{GITHUB_API}/search/repositories", q="is:public stars:>=0" + language,
                    sort="stars", order="desc", per_page=50)
    result = api_object(fetcher, url, token)
    if not result:
        return None
    document, data = result
    source_rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(source_rows, list):
        return None
    verified = [(row, item) for row in source_rows if (item := api_item(row, document.url, now))]
    complete_empty = not source_rows and data.get("total_count") == 0 and data.get("incomplete_results") is False
    if not verified and not complete_empty:
        return None
    # Store the public portion of Search. Credentials can expose non-public entries on other API calls.
    evidence = json.dumps({"items": [row for row, _ in verified]}, ensure_ascii=False)
    return document, [item for _, item in verified], evidence


def trending(fetcher: PublicFetcher, query: BoardQuery) -> tuple[FetchedDocument, list[LeaderboardItem], str] | None:
    language = "/" + quote(query.language.casefold().replace(" ", "-"), safe="") if query.language else ""
    url = query_url("https://github.com/trending" + language, since=query.window)
    try:
        document = fetcher.get(url)
    except FetchError:
        return None
    final = urlsplit(document.url)
    if final.scheme != "https" or final.hostname != "github.com" or not final.path.startswith("/trending"):
        return None
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    items = []
    rows = []
    for article in soup.select("article.Box-row"):
        anchor = article.select_one("h2 a[href]")
        star_link = article.select_one('a[href$="/stargazers"]')
        fork_link = article.select_one('a[href$="/forks"]')
        if not (anchor and star_link and fork_link):
            continue
        repo_url = urljoin("https://github.com", str(anchor["href"]))
        repo = repo_name(repo_url)
        if not repo or not repo_url.startswith("https://github.com/"):
            continue
        stars, forks = (github_count(node.get_text(" ", strip=True)) for node in (star_link, fork_link))
        if stars is None or forks is None:
            continue
        period = article.select_one("span.float-sm-right")
        period_text = period.get_text(" ", strip=True) if period else ""
        match = re.fullmatch(rf"([\d,]+)\s+stars?\s+{PERIOD_TEXT[query.window]}", period_text, re.I)
        growth = github_count(match[1]) if match else None
        if query.board == "star_growth" and growth is None:
            continue
        if query.board == "total_stars":
            growth = None
        lang = article.select_one('[itemprop="programmingLanguage"]')
        description = article.select_one("p")
        items.append(LeaderboardItem(
            repo=repo, name=repo.split("/", 1)[1], url=repo_url, stars=stars, forks=forks,
            language=lang.get_text(" ", strip=True) if lang else "",
            description=description.get_text(" ", strip=True) if description else "",
            growth_stars=growth if growth is not None else 0,
            growth_label=f"{growth:+,} stars ({WINDOW_DAYS[query.window]}d · GitHub Trending)" if growth is not None else "",
            source_url=document.url,
        ))
        rows.append(article.get_text(" ", strip=True))
    return (document, items, "\n\n".join(rows)) if items else None

import json
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from app.connectors.cn_sources.content_extractor import clean_web_article, project_links
from app.connectors.common import Article, Candidate, RequestPacer, capture, query_url, read_json, valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text, repo_identity
from app.schemas import AwardInfo

DEVPOST_SEARCH = "https://devpost.com/software/search"
HN_API = "https://hn.algolia.com/api/v1/search"
ARXIV_API = "https://export.arxiv.org/api/query"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
ARXIV_PACER = RequestPacer(3.0)
WINNER = re.compile(r"\bwinner(?:s)?\b|\b(?:grand\s+|first\s+|second\s+|third\s+)?prize\b|\b\d(?:st|nd|rd)\s+place\b", re.I)
PRIZE_BADGE = "#app-prizes, .app-prizes, .software-prizes, .prize-winner, .winner-badge"


def is_devpost_project(url: str) -> bool:
    parts = urlsplit(url)
    match = re.fullmatch(r"/software/([\w-]+)/?", parts.path)
    return bool(parts.hostname in {"devpost.com", "www.devpost.com"} and match
                and match[1] not in {"search", "new", "register"})


def devpost_api_hits(document: FetchedDocument, *, winners_only: bool, limit: int) -> list[Candidate]:
    try:
        data = json.loads(document.body)
    except (ValueError, RecursionError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get("software"), list):
        return []
    rows: dict[str, dict] = {}
    for row in data["software"]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        url = valid_link(row["url"], document.url)
        if not url or not is_devpost_project(url) or (winners_only and row.get("winner") is not True):
            continue
        rows.setdefault(url, {
            key: row[key] for key in ("name", "url", "tagline", "winner") if key in row
        })
        if len(rows) == limit:
            break
    hits = []
    for url, row in rows.items():
        title = row.get("name")
        title = title if isinstance(title, str) and title else urlsplit(url).path.rsplit("/", 1)[-1]
        proof = capture(document, title, json.dumps(row, ensure_ascii=False), api=True)
        hits.append(Candidate(url, title, proof, winner=row.get("winner") is True))
    return hits


def devpost_gallery_hits(document: FetchedDocument, *, winners_only: bool, limit: int) -> list[Candidate]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    items: dict[str, Candidate] = {}
    for link in soup.select('a[href*="/software/"]'):
        url = valid_link(str(link["href"]), document.url)
        if not url or not is_devpost_project(url) or url in items:
            continue
        card = link.find_parent(["article", "li"]) or link.find_parent(class_="software-entry") or link
        marker = card.select_one(".winner, .winner-badge, .winner-label, .prize-winner, [data-winner='true']")
        text = card.get_text(" ", strip=True)
        winner = bool(marker or WINNER.search(text))
        if winners_only and not winner:
            continue
        headline = link.select_one("h3, .software-entry-name")
        title = (headline or link).get_text(" ", strip=True)
        proof = None
        if winner and len(text) >= 10:
            proof = capture(document, title, text)
        items[url] = Candidate(url, title[:160], proof, winner=winner)
        if len(items) == limit:
            break
    return list(items.values())


def discover_devpost(fetcher: PublicFetcher, query: str, limit: int, *, winners_only: bool) -> list[Candidate]:
    urls = (
        query_url(DEVPOST_SEARCH, query=query, per_page=max(24, min(limit * 2, 60))),
        query_url("https://devpost.com/software", query=query),
    )
    for url in urls:
        try:
            document = fetcher.get(url)
        except FetchError:
            continue
        if urlsplit(document.url).hostname not in {"devpost.com", "www.devpost.com"}:
            continue
        if document.content_type == "application/json":
            hits = devpost_api_hits(document, winners_only=winners_only, limit=limit)
        else:
            hits = devpost_gallery_hits(document, winners_only=winners_only, limit=limit)
        if hits:
            return hits
    return []


def devpost_event_url(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host.endswith(".devpost.com") and host.count(".") == 2 and host.split(".")[0] not in {
        "info", "help", "secure", "blog", "www", "assets", "login",
    }


def devpost_event_links(soup: BeautifulSoup, base: str) -> list[tuple[str, str]]:
    selected = soup.select(".software-list-content > p a, .hackathon a, a.hackathon-link, #app-hackathon a, .hackathon-tile a")
    if not selected:
        selected = [a for a in soup.select('a[href*=".devpost.com"]')
                    if urlsplit(str(a["href"])).path in {"", "/"}]
    return list(dict.fromkeys(
        (title, url) for a in selected
        if (title := normalize_text(a.get_text(" ", strip=True)))
        and (url := valid_link(str(a.get("href", "")), base)) and devpost_event_url(url)
    ))


def devpost_article(document: FetchedDocument) -> Article:
    article = clean_web_article(document)
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    events = devpost_event_links(soup, document.url)
    event_text = events[0][0] if events else ""
    if heading := soup.select_one("h1#app-title"):
        name = heading.get_text(" ", strip=True)
        if name:
            article.name = name[:160]
    tier = ""
    prize_text = ""
    for marker in soup.select(".software-list-content li > .winner"):
        group = marker.find_parent(class_="software-list-content")
        if group and group.select_one("p a"):
            event_text = normalize_text(group.select_one("p a").get_text(" ", strip=True))
        prize_text = normalize_text(marker.parent.get_text(" ", strip=True))
        tier = normalize_text(prize_text[len(marker.get_text(" ", strip=True)):]) or "Winner"
        tier = tier[:180]
        if tier != "Winner":
            break
    if not tier and (badge := soup.select_one(PRIZE_BADGE + ", .winner")):
        candidate = normalize_text(badge.get_text(" ", strip=True))
        if WINNER.search(candidate):
            prize_text = tier = candidate[:180]
    if tier:
        award_text = "\n".join((article.name, event_text, prize_text))
        current = article.evidence[0]
        text = current.text + "\n\n" + award_text
        article.evidence[0] = capture(
            document, current.source.title, text, quote=award_text if len(normalize_text(award_text)) >= 10 else current.source.quote, metrics=current.metrics
        )
    if tier or event_text:
        article.award = AwardInfo(short_event=event_text, event=event_text, tier=tier)
    article.links = list(dict.fromkeys([*article.links, *project_links(document, article.summary)]))
    return article


def discover_hn(fetcher: PublicFetcher, query: str, limit: int, *, show_hn: bool = False) -> list[Candidate]:
    url = query_url(HN_API, query=query, tags="show_hn" if show_hn else "story", hitsPerPage=limit)
    document, data = read_json(fetcher, url)
    if urlsplit(document.url).hostname != "hn.algolia.com" or not isinstance(data, dict):
        return []
    hits = data.get("hits")
    if not isinstance(hits, list):
        return []
    prepared = [
        {key: row[key] for key in ("title", "url", "objectID", "points", "num_comments") if key in row}
        for row in hits[:limit] if isinstance(row, dict) and isinstance(row.get("title"), str) and row["title"]
    ]
    results = []
    for row in prepared:
        discussion = str(row.get("objectID", ""))
        candidate = valid_link(row["url"]) if isinstance(row.get("url"), str) else ""
        if not candidate and discussion.isdecimal():
            candidate = f"https://news.ycombinator.com/item?id={discussion}"
        if not candidate or (show_hn and not repo_identity(candidate)):
            continue
        metrics = tuple(
            (label, str(row[key])) for key, label in (("points", "Hacker News 点数"), ("num_comments", "Hacker News 评论数"))
            if key in row and type(row[key]) is int and row[key] >= 0
        )
        proof = capture(document, row["title"], json.dumps(row, ensure_ascii=False), api=True, metrics=metrics)
        results.append(Candidate(candidate, row["title"], proof))
    return results


def discover_hf_sources(fetcher: PublicFetcher, query: str, limit: int, *, kind: str) -> list[Candidate]:
    url = query_url(f"https://huggingface.co/api/{kind}", search=query, sort="likes", direction=-1,
                    limit=min(limit, 15), full="true", cardData="true")
    document, payload = read_json(fetcher, url)
    if urlsplit(document.url).hostname != "huggingface.co" or not isinstance(payload, list):
        return []
    candidates = {}
    for row in payload:
        if not isinstance(row, dict) or row.get("private"):
            continue
        metadata = row.get("cardData")
        metadata = metadata if isinstance(metadata, dict) else {}
        for pointer in (row.get("githubRepo"), metadata.get("githubRepo"), metadata.get("github"),
                        metadata.get("repository"), metadata.get("source_code")):
            repo_url = valid_link(pointer) if isinstance(pointer, str) else ""
            identity = repo_identity(repo_url) if repo_url else None
            if not identity:
                continue
            evidence = capture(document, f"Hugging Face {kind} · 关联代码仓",
                               json.dumps({"repository": repo_url, "id": row.get("id"),
                                           "likes": row.get("likes")}, ensure_ascii=False), api=True)
            candidates.setdefault(repo_url, Candidate(repo_url, identity[-1], evidence))
    return list(candidates.values())


def discover_arxiv(fetcher: PublicFetcher, query: str, limit: int) -> list[Candidate]:
    if not query.strip():
        return []
    search = normalize_text(query.replace('"', " "))[:150]
    url = query_url(ARXIV_API, search_query=f'all:"{search}"', start=0, max_results=limit)
    ARXIV_PACER.wait(url, deadline=fetcher.deadline)
    document = fetcher.get(url, accept="application/atom+xml")
    if urlsplit(document.url).hostname != "export.arxiv.org" or b"<!DOCTYPE" in document.body.upper():
        return []
    try:
        root = ElementTree.fromstring(document.body)
    except ElementTree.ParseError:
        return []
    prepared: list[tuple[str, str, str]] = []
    for entry in root.findall("a:entry", ATOM)[:limit]:
        name = normalize_text(entry.findtext("a:title", default="", namespaces=ATOM))
        summary = normalize_text(entry.findtext("a:summary", default="", namespaces=ATOM))
        identifier = entry.findtext("a:id", default="", namespaces=ATOM)
        link = valid_link(identifier)
        if not link or not name or len(summary) < 10 or urlsplit(link).hostname not in {"arxiv.org", "www.arxiv.org"}:
            continue
        prepared.append((link, name, summary))
    return [
        Candidate(link, name, capture(document, name, "\n".join((link, name, summary)), quote=summary, api=True))
        for link, name, summary in prepared
    ]

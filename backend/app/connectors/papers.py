import json
import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit
from xml.etree import ElementTree

from app.connectors.common import Capture, capture, query_url, raw_metrics
from app.connectors.global_sources import devpost_community_connector as arxiv
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text
from app.schemas import IntelligenceRecord, MetricItem, PaperInfo

HF_DAILY = "https://huggingface.co/api/daily_papers"
ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
CATEGORIES = "cat:cs.AI OR cat:cs.CL OR cat:cs.LG OR cat:cs.SE OR cat:cs.CV"
ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v([1-9]\d{0,5}))?", re.I)
CODE = re.compile(r"https?://github\.com/[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", re.I)


def version_number(version: str) -> int:
    return int(version[1:]) if re.fullmatch(r"v[1-9]\d{0,5}", version) else 0


def arxiv_identity(value: str) -> tuple[str, str] | None:
    parts = urlsplit(value)
    if parts.netloc:
        if parts.hostname not in {"arxiv.org", "www.arxiv.org"} or not parts.path.startswith("/abs/"):
            return None
        value = parts.path.removeprefix("/abs/")
    if match := ARXIV_ID.fullmatch(value):
        suffix = f"v{match[1]}" if match[1] else ""
        return value.lower().removesuffix(suffix), suffix
    return None


def calendar_date(value: str) -> str:
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ""


def code_url(value: str) -> str:
    match = CODE.search(value)
    return match[0].rstrip(".,").removesuffix(".git") if match else ""


@dataclass
class Paper:
    title: str
    summary: str
    info: PaperInfo
    evidence: list[Capture]

    def record(self, topic: str) -> tuple[IntelligenceRecord, dict[str, str]]:
        metrics = [MetricItem(label=label, value=value, ref_idx=0) for label, value in raw_metrics(self.summary)]
        return IntelligenceRecord(
            id="arxiv-" + self.info.arxiv_id.replace("/", "-"), region="global", topic=topic, section="papers",
            name=self.title, summary=self.summary, paper=self.info, metrics=metrics,
            sources=[entry.source for entry in self.evidence],
        ), {entry.source.url: entry.text for entry in self.evidence}


def make_paper(
    document: FetchedDocument, identifier: str, title: str, summary: str, *, authors: list[str],
    venue: str, published: str, updated: str = "", comment: str = "", github: str = "",
) -> Paper | None:
    try:
        id_pair = arxiv_identity(identifier)
    except ValueError:
        return None
    title, summary, comment = map(normalize_text, (title, summary, comment))
    if not id_pair or not title or len(summary) < 10:
        return None
    arxiv_id, version = id_pair
    revision = version_number(version)
    earlier = f"v{revision - 1}" if revision >= 2 else ""
    linked_code = code_url("\n".join((github, comment, summary)))
    paper = PaperInfo(
        arxiv_id=arxiv_id, version=version, previous_version=earlier, is_updated=bool(earlier),
        authors=authors[:100], venue=venue, published_at=calendar_date(published), updated_at=calendar_date(updated),
        revision_note=comment,
        abs_url=f"https://arxiv.org/abs/{arxiv_id}{version}", pdf_url=f"https://arxiv.org/pdf/{arxiv_id}{version}",
        code_url=linked_code,
    )
    text = "\n".join(part for part in (identifier, title, summary, comment, github, published, updated, *authors) if part)
    return Paper(title, summary, paper, [capture(document, title, text, quote=summary, api=True)])


def arxiv_papers(fetcher: PublicFetcher, url: str, limit: int) -> list[Paper]:
    arxiv.ARXIV_PACER.wait()
    document = fetcher.get(url, accept="application/atom+xml")
    # arXiv Atom is UTF-8. Reject DTDs before parsing even if the server returns another XML media type.
    xml = document.body.decode("utf-8-sig")
    if urlsplit(document.url).hostname != "export.arxiv.org" or "<!DOCTYPE" in xml.upper():
        return []
    root = ElementTree.fromstring(xml)
    papers = []
    for entry in root.findall("a:entry", ATOM)[:limit]:
        def value(field: str) -> str:
            return entry.findtext(field, "", ATOM)

        category = entry.find("arxiv:primary_category", ATOM)
        venue = "arXiv " + category.get("term", "") if category is not None else "arXiv"
        authors = [item.text.strip() for item in entry.findall("a:author/a:name", ATOM) if item.text]
        if paper := make_paper(document, value("a:id"), value("a:title"), value("a:summary"),
                               authors=authors, venue=venue.strip(), published=value("a:published"),
                               updated=value("a:updated"), comment=value("arxiv:comment")):
            papers.append(paper)
    return papers


def huggingface_papers(fetcher: PublicFetcher, query: str, limit: int) -> list[Paper]:
    document = fetcher.get(HF_DAILY, api=True)
    if urlsplit(document.url).hostname != "huggingface.co":
        return []
    entries = json.loads(document.body)
    if not isinstance(entries, list):
        return []
    keywords = re.findall(r"[\w-]{2,}", query.casefold())
    papers = []
    for entry in entries:
        item = entry.get("paper") if isinstance(entry, dict) else None
        if not isinstance(item, dict):
            continue
        def text(field: str) -> str:
            candidate = item.get(field, entry.get(field))
            return candidate if isinstance(candidate, str) else ""

        title, summary = text("title"), text("summary")
        if keywords and not any(word in f"{title} {summary}".casefold() for word in keywords):
            continue
        rows = item.get("authors")
        authors = [author["name"] for author in rows if isinstance(author, dict) and isinstance(author.get("name"), str)
                   ] if isinstance(rows, list) else []
        if paper := make_paper(document, text("id"), title, summary, authors=authors, venue="Hugging Face Daily Papers",
                               published=text("publishedAt"), github=text("githubRepo")):
            papers.append(paper)
        if len(papers) >= limit:
            break
    return papers


def discover_papers(fetcher: PublicFetcher, query: str, limit: int) -> list[Paper]:
    term = normalize_text(query.replace('"', " "))[:150]
    url = query_url(arxiv.ARXIV_API, search_query=f'all:"{term}"' if term else CATEGORIES,
                    sortBy="lastUpdatedDate", sortOrder="descending", start=0, max_results=limit)
    try:
        primary = arxiv_papers(fetcher, url, limit)
    except (FetchError, ValueError, ElementTree.ParseError):
        primary = []
    try:
        featured = huggingface_papers(fetcher, term, limit)
    except (FetchError, ValueError, RecursionError):
        featured = []
    known = {}
    for entry in primary:
        existing = known.get(entry.info.arxiv_id)
        if existing is None or version_number(entry.info.version) > version_number(existing.info.version):
            known[entry.info.arxiv_id] = entry
    primary = list(known.values())
    unresolved = list(dict.fromkeys(entry.info.arxiv_id for entry in featured
                                    if entry.info.arxiv_id not in known and not entry.info.version))[:limit]
    resolved = {}
    if unresolved:
        lookup = query_url(arxiv.ARXIV_API, id_list=",".join(unresolved), max_results=len(unresolved))
        try:
            resolved = {entry.info.arxiv_id: entry for entry in arxiv_papers(fetcher, lookup, len(unresolved))
                        if entry.info.arxiv_id in unresolved and entry.info.version}
        except (FetchError, ValueError, ElementTree.ParseError):
            pass
    remaining = []
    featured_ids = set()
    for entry in featured:
        if entry.info.arxiv_id in featured_ids:
            continue
        featured_ids.add(entry.info.arxiv_id)
        observed = known.get(entry.info.arxiv_id) or resolved.get(entry.info.arxiv_id)
        if observed:
            observed.evidence.extend(entry.evidence)
            if not observed.info.code_url:
                observed.info.code_url = entry.info.code_url
        if entry.info.arxiv_id not in known:
            remaining.append(observed or entry)
    # A curated listing without a version suffix is evidence for the paper, not for a specific version.
    papers = []
    for index in range(max(len(primary), len(remaining))):
        papers.extend(primary[index:index + 1] + remaining[index:index + 1])
    return papers[:limit]

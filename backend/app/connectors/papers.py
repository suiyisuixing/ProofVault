import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import zip_longest
from urllib.parse import urlsplit
from xml.etree import ElementTree

from app.connectors.common import Capture, capture, query_url, raw_metrics
from app.connectors.global_sources import devpost_community_connector as arxiv
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text
from app.schemas import IntelligenceRecord, MetricItem, PaperInfo, Region
from app.search.papers import huggingface_rows, openalex_rows
from app.search.queries import expand_queries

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
    region: Region = "global"
    work_id: str = ""
    citations: int | None = None

    @property
    def record_id(self) -> str:
        return self.work_id or "arxiv-" + self.info.arxiv_id.replace("/", "-")

    def record(self, topic: str) -> tuple[IntelligenceRecord, dict[str, str]]:
        metrics = [MetricItem(label=label, value=value, ref_idx=0) for label, value in raw_metrics(self.summary)]
        if self.citations is not None:
            metrics.append(MetricItem(label="OpenAlex 引用数", value=str(self.citations), ref_idx=0))
        return IntelligenceRecord(
            id=self.record_id, region=self.region, topic=topic, section="papers",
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
    arxiv.ARXIV_PACER.wait(url, deadline=fetcher.deadline)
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


def openalex_papers(fetcher: PublicFetcher, query: str, limit: int, region: Region) -> list[Paper]:
    document, hits = openalex_rows(fetcher, query, limit, region=region, recent=not query)
    papers = []
    for hit in hits:
        if hit.region != region:
            continue
        entry = {key: hit.raw[key] for key in (
            "id", "doi", "title", "publication_date", "cited_by_count",
        ) if key in hit.raw}
        if region == "cn":
            institutions = [
                institution for author in hit.raw.get("authorships") or [] if isinstance(author, dict)
                for institution in author.get("institutions") or [] if isinstance(institution, dict)
                and institution.get("country_code") == "CN"
            ]
            if institutions:
                entry["institutions"] = institutions
        text = "\n".join(part for part in (hit.summary, hit.url, hit.pdf_url,
                                           json.dumps(entry, ensure_ascii=False)) if part)
        proof = capture(document, hit.title, text, api=True)
        identifier, version = arxiv_identity(hit.arxiv_id) or ("", "")
        if not identifier:
            openalex_id = str(hit.raw.get("id", "")).rsplit("/", 1)[-1]
            work_key = (openalex_id if re.fullmatch(r"W\d+", openalex_id)
                        else hashlib.sha256(hit.url.encode()).hexdigest()[:24])
            work_id = "openalex-" + work_key
        else:
            work_id = ""
        info = PaperInfo(
            arxiv_id=identifier, version=version, authors=list(hit.authors), venue=hit.venue or "OpenAlex",
            published_at=calendar_date(hit.published_at), abs_url=hit.url, pdf_url=hit.pdf_url,
        )
        papers.append(Paper(hit.title, hit.summary or hit.title, info, [proof], region, work_id, hit.citations))
    return papers


def huggingface_search_papers(fetcher: PublicFetcher, query: str, limit: int) -> list[Paper]:
    document, hits = huggingface_rows(fetcher, query, limit)
    return [entry for hit in hits if (entry := make_paper(
        document, hit.arxiv_id, hit.title, hit.summary, authors=list(hit.authors),
        venue=hit.venue, published=hit.published_at, updated=hit.updated_at, github=hit.code_url,
    ))]


def discover_papers(fetcher: PublicFetcher, query: str, limit: int, region: Region = "global") -> list[Paper]:
    term = normalize_text(query.replace('"', " "))[:150]
    terms = expand_queries(term, region)
    work = []
    if region == "global":
        for source_query in reversed(terms):
            url = query_url(arxiv.ARXIV_API, search_query=f'all:"{source_query}"' if source_query else CATEGORIES,
                            sortBy="lastUpdatedDate", sortOrder="descending", start=0, max_results=limit)
            work.append(partial(arxiv_papers, fetcher, url, limit))
        if term:
            work.extend(partial(huggingface_search_papers, fetcher, source_query, limit)
                        for source_query in reversed(terms))
        work.append(partial(huggingface_papers, fetcher, term, limit))
    work.extend(partial(openalex_papers, fetcher, source_query, limit, region)
                for source_query in reversed(terms))

    def collect(task) -> list[Paper]:
        try:
            return task()
        except (FetchError, ValueError, ElementTree.ParseError, RecursionError):
            return []

    with ThreadPoolExecutor(max_workers=6) as workers:
        groups = list(workers.map(collect, work))
    known: dict[str, Paper] = {}
    ordered = [entry for row in zip_longest(*groups) for entry in row if entry is not None]
    for entry in ordered:
        prior = known.setdefault(entry.record_id, entry)
        if prior is entry:
            continue
        if version_number(entry.info.version) > version_number(prior.info.version):
            prior, entry = entry, prior
            known[prior.record_id] = prior
        # Keep version-specific source text first and one capture per URL.
        urls = {capture.source.url for capture in prior.evidence}
        prior.evidence.extend(capture for capture in entry.evidence if capture.source.url not in urls)
        if not prior.info.code_url:
            prior.info.code_url = entry.info.code_url
    unresolved = [entry.info.arxiv_id for entry in known.values() if entry.info.arxiv_id
                  and not entry.info.version and "Hugging Face" in entry.info.venue][:limit]
    if unresolved and region == "global":
        lookup = query_url(arxiv.ARXIV_API, id_list=",".join(unresolved), max_results=len(unresolved))
        for entry in collect(partial(arxiv_papers, fetcher, lookup, len(unresolved))):
            previous = known.get(entry.record_id)
            if previous and entry.info.arxiv_id in unresolved and entry.info.version:
                entry.evidence.extend(previous.evidence)
                entry.info.code_url = entry.info.code_url or previous.info.code_url
                known[entry.record_id] = entry
    return list(known.values())[:limit]

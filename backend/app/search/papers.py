import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from app.connectors.common import query_url, read_json, valid_link
from app.fetching import FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text
from app.schemas import Region


OPENALEX_WORKS = "https://api.openalex.org/works"
HF_PAPER_SEARCH = "https://huggingface.co/api/papers/search"
OPENALEX_FIELDS = ",".join((
    "id", "doi", "title", "publication_date", "cited_by_count", "authorships",
    "abstract_inverted_index", "best_oa_location", "primary_location",
))
ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v[1-9]\d{0,5})?", re.I)
ARXIV_DOI = "https://doi.org/10.48550/arXiv."


@dataclass(frozen=True)
class PaperHit:
    title: str
    summary: str
    url: str
    pdf_url: str = ""
    code_url: str = ""
    published_at: str = ""
    arxiv_id: str = ""
    authors: tuple[str, ...] = ()
    venue: str = ""
    citations: int | None = None
    updated_at: str = ""
    related_urls: tuple[str, ...] = ()
    region: Region = "global"
    raw: dict = field(default_factory=dict)


def field_text(value: object) -> str:
    return normalize_text(value) if isinstance(value, str) else ""


def field_list(value: object) -> list:
    return value if isinstance(value, list) else []


def field_object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def abstract_from_index(value: object) -> str:
    words: dict[int, str] = {}
    for word, positions in field_object(value).items():
        for index in field_list(positions):
            if type(index) is int and 0 <= index < 2000:
                words[index] = word
    return " ".join(words[position] for position in sorted(words))


def arxiv_identifier(url: object) -> str:
    text = field_text(url)
    if text.casefold().startswith(ARXIV_DOI.casefold()):
        text = text[len(ARXIV_DOI):]
    elif link := valid_link(text):
        parts = urlsplit(link)
        if parts.hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            return ""
        text = parts.path.removeprefix("/abs/").removeprefix("/pdf/").removesuffix(".pdf")
    return text if ARXIV_ID.fullmatch(text) else ""


def openalex_url(query: str, limit: int, *, region: Literal["cn", "global"] = "global", recent: bool = False) -> str:
    params: dict[str, str | int] = {
        "search": query or "artificial intelligence",
        "per_page": limit,
        "select": OPENALEX_FIELDS,
    }
    if recent:
        params["sort"] = "publication_date:desc"
    if region == "cn":
        params["filter"] = "institutions.country_code:CN"
    return query_url(OPENALEX_WORKS, **params)


def openalex_rows(
    fetcher: PublicFetcher, query: str, limit: int, *, region: Literal["cn", "global"] = "global",
    recent: bool = False,
) -> tuple[FetchedDocument, list[PaperHit]]:
    document, payload = read_json(fetcher, openalex_url(query, limit, region=region, recent=recent))
    if urlsplit(document.url).hostname != "api.openalex.org":
        return document, []
    result = []
    for row in field_list(field_object(payload).get("results"))[:limit]:
        if not isinstance(row, dict):
            continue
        primary = field_object(row.get("primary_location"))
        oa_location = field_object(row.get("best_oa_location"))
        landing = valid_link(field_text(primary.get("landing_page_url")))
        doi = valid_link(field_text(row.get("doi")))
        work_url = valid_link(field_text(row.get("id")))
        url = landing or doi or valid_link(field_text(oa_location.get("landing_page_url"))) or work_url
        title = field_text(row.get("title"))
        if not url or not title:
            continue

        pdf = valid_link(field_text(oa_location.get("pdf_url")))
        authorships = [item for item in field_list(row.get("authorships")) if isinstance(item, dict)]
        authors = tuple(name for item in authorships[:100]
                        if (name := field_text(field_object(item.get("author")).get("display_name"))))
        domestic_affiliation = any(
            "CN" in field_list(item.get("countries"))
            or any(field_object(institution).get("country_code") == "CN"
                   for institution in field_list(item.get("institutions")))
            for item in authorships
        )
        citations = row.get("cited_by_count")
        result.append(PaperHit(
            title=title, summary=abstract_from_index(row.get("abstract_inverted_index")), url=url,
            pdf_url=pdf, published_at=field_text(row.get("publication_date")),
            arxiv_id=arxiv_identifier(landing) or arxiv_identifier(doi) or arxiv_identifier(pdf),
            authors=authors, venue=field_text(field_object(primary.get("source")).get("display_name")),
            citations=citations if type(citations) is int and citations >= 0 else None,
            related_urls=tuple(link for link in (doi, work_url) if link and link != url),
            region="cn" if region == "cn" or domestic_affiliation else "global", raw=row,
        ))
    return document, result


def huggingface_rows(fetcher: PublicFetcher, query: str, limit: int) -> tuple[FetchedDocument, list[PaperHit]]:
    url = query_url(HF_PAPER_SEARCH, q=query, limit=limit)
    document, payload = read_json(fetcher, url)
    if urlsplit(document.url).hostname != "huggingface.co":
        return document, []
    hits = []
    for entry in field_list(payload)[:limit]:
        if not isinstance(entry, dict):
            continue
        row = field_object(entry.get("paper")) or entry
        identifier = arxiv_identifier(row.get("id"))
        title = field_text(row.get("title")) or field_text(entry.get("title"))
        if not identifier or not title:
            continue
        authors = tuple(name for item in field_list(row.get("authors"))[:100]
                        if (name := field_text(field_object(item).get("name"))))
        source_url = f"https://huggingface.co/papers/{identifier}"
        hits.append(PaperHit(
            title=title, summary=field_text(row.get("summary")) or field_text(entry.get("summary")),
            url=f"https://arxiv.org/abs/{identifier}", pdf_url=f"https://arxiv.org/pdf/{identifier}",
            code_url=valid_link(field_text(row.get("githubRepo"))),
            published_at=field_text(row.get("publishedAt")) or field_text(entry.get("publishedAt")),
            arxiv_id=identifier, authors=authors, venue="Hugging Face Papers",
            related_urls=(source_url,), raw=row,
        ))
    return document, hits

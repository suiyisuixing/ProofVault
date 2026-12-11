import re
from dataclasses import replace
from io import BytesIO
from urllib.parse import parse_qs, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.award_evidence import CN_PRIZE, UNCONFIRMED, award_columns
from app.connectors.common import Article, capture, raw_metrics, valid_link
from app.connectors.cn_sources.official_awards import FULL_CHALLENGE_NAME
from app.connectors.cn_sources.portal import check_portal_home
from app.fetching import FetchError, FetchedDocument
from app.manual_ingest import extract_page
from app.provenance_gate import normalize_text, repo_identity
from app.schemas import AwardInfo

AWARD_LABEL = re.compile(r"全国特等奖|全国一等奖|全国二等奖|特等奖|一等奖|二等奖|三等奖|金奖|银奖|铜奖|冠军")
EVENT_NAME = re.compile(
    FULL_CHALLENGE_NAME.pattern +
    r"|挑战杯|中国国际大学生创新大赛|中国大学生计算机设计大赛|全国大学生计算机设计大赛|"
    r"大学生创新大赛|大学生计算机设计大赛|计算机设计大赛|阿里云天池|天池|DataFountain", re.I,
)
NAME_FIELD = re.compile(r"(?:作品|项目)名称\s*[:：]\s*([^|。；;\t]{2,100})")
YEAR = re.compile(r"(?<!\d)(20\d{2})(?:\s*年|\b)")
LINK_IN_TEXT = re.compile(r'https?://(?:www\.)?(?:github\.com|gitee\.com)/[\w.-]+/[\w.-]+', re.I)
MAX_PDF_PAGES = 120


def project_links(document: FetchedDocument, *texts: str) -> list[str]:
    links: dict[str, None] = {}
    if document.content_type in {"text/html", "application/xhtml+xml"}:
        soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
        main = soup.select_one("#app-details-left, .video-desc, article, main") or soup
        for element in main.select("a[href]"):
            link = valid_link(str(element["href"]), document.url)
            if link and repo_identity(link) and link != document.url:
                links[link] = None
    for body in texts:
        for match in LINK_IN_TEXT.finditer(body):
            link = valid_link(match[0].rstrip(".,"))
            if link and repo_identity(link) and link != document.url:
                links[link] = None
    return list(links)[:3]


def clean_web_article(document: FetchedDocument) -> Article:
    page = extract_page(document)
    text = "\n\n".join(part for part in (page.description, page.text) if part)
    clean = normalize_text(text)
    description = page.description if len(page.description) >= 10 else page.text
    metrics = raw_metrics(text)
    result = capture(document, page.title[:160], text, quote=description, metrics=metrics)
    repo = document.url if repo_identity(document.url) else ""
    links = list(dict.fromkeys([*page.associations, *project_links(document, page.description, page.text)]))
    check_portal_home(document.url, page.title, text, links)
    award = AwardInfo()
    if (tier := AWARD_LABEL.search(page.title)) and tier[0] in clean and (event := EVENT_NAME.search(clean)):
        year = YEAR.search(page.title)
        award = AwardInfo(short_event=event[0], event=event[0], tier=tier[0], year=year[1] if year else "")
    return Article(page.title[:160], (page.description or page.text)[:220], [result], links, award, repo_url=repo)


def terms_for(query: str) -> list[str]:
    return [
        term.casefold() for term in re.findall(r"[\w-]+", query, re.UNICODE)
        if len(term) >= 2 and term.casefold() not in {"the", "and", "github", "gitee", "http", "https"}
    ]


def split_columns(line: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s{2,}|[|\t]+", line.strip()) if part.strip()]


def row_name(line: str, cells: list[str], name_column: int | None, query: str) -> str:
    if explicit := NAME_FIELD.search(line):
        return re.split(r"\s*(?:获奖等级|奖项|奖级|特等奖|一等奖|二等奖|三等奖|金奖|银奖|铜奖|冠军)",
                        explicit[1], maxsplit=1)[0].strip(" ：:，")
    if name_column is not None and name_column < len(cells):
        return cells[name_column]
    for cell in cells:
        if cell.startswith(("《", "“")) and cell.endswith(("》", "”")):
            return cell.strip("《》“”")
    if query and not re.search(r"[/：:]", query) and query.casefold() in line.casefold():
        return query
    return ""


def extract_notice(document: FetchedDocument, query: str, limit: int = 5) -> list[Article]:
    try:
        reader = PdfReader(BytesIO(document.body))
        if reader.is_encrypted:
            raise FetchError("来源 PDF 已加密")
        parts = urlsplit(document.url)
        supplied = parse_qs(parts.fragment, keep_blank_values=True).get("page")
        if supplied:
            selected = int(supplied[0])
            if not 1 <= selected <= len(reader.pages):
                raise FetchError("来源 PDF 的页码锚点超出范围")
            indices = range(selected - 1, selected)
        else:
            indices = range(min(len(reader.pages), MAX_PDF_PAGES))
        title = reader.metadata.title if reader.metadata else ""
        title = normalize_text(str(title or "赛事公示原文"))
        title_event = EVENT_NAME.search(title)
        name_column: int | None = None
        results: list[Article] = []
        terms = terms_for(query)
        for idx in indices:
            page_text = reader.pages[idx].extract_text(extraction_mode="layout")
            page_event = title_event or EVENT_NAME.search(page_text)
            page_year = YEAR.search(title) or YEAR.search(page_text[:1200])
            for raw in page_text.splitlines():
                line = normalize_text(raw)
                cells = split_columns(raw)
                header = next((i for i, cell in enumerate(cells) if cell in {"作品名称", "项目名称", "参赛作品", "作品名"}), None)
                if header is not None:
                    name_column = header
                    continue
                tier = AWARD_LABEL.search(line)
                if tier is None or len(line) < 10:
                    continue
                name = row_name(line, cells, name_column, query)
                if not name or name.casefold() in {"作品名称", "项目名称"}:
                    continue
                if terms and not any(term in line.casefold() for term in terms):
                    continue
                if any(old.name == name for old in results):
                    continue
                anchored = urlunsplit(parts._replace(fragment=f"page={idx + 1}"))
                anchored_doc = replace(document, url=anchored)
                record = capture(anchored_doc, f"{title}（第 {idx + 1} 页）", page_text,
                                 quote=line, metrics=raw_metrics(line))
                event = page_event[0] if page_event else ""
                award = AwardInfo(short_event=event, event=event, tier=tier[0], year=page_year[1] if page_year else "")
                results.append(Article(name[:160], line[:220], [record], project_links(document, line), award))
                if len(results) >= limit:
                    return results
        return results
    except FetchError:
        raise
    except (PyPdfError, ValueError, KeyError, IndexError, OSError, RecursionError):
        raise FetchError("无法定位来源 PDF 的可引用原文") from None


def html_award_rows(document: FetchedDocument, query: str, limit: int = 5) -> list[Article]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    title = normalize_text(soup.title.get_text(" ", strip=True)) if soup.title else ""
    if not re.search(r"获奖|奖项|授奖|评审结果", title) or UNCONFIRMED.search(title):
        return []
    if re.search(r"拟获奖|拟授奖|拟评为", soup.get_text(" ", strip=True)):
        return []
    event = EVENT_NAME.search(title)
    year = YEAR.search(title)
    terms = terms_for(query)
    articles = []
    for table in soup.find_all("table"):
        columns = None
        header: list[str] = []
        for tr in table.select("tr"):
            if tr.find_parent("table") is not table:
                continue
            cells = tr.find_all(["th", "td"], recursive=False)
            row = [normalize_text(cell.get_text(" ", strip=True)) for cell in cells]
            if indices := award_columns(row):
                columns, header = indices, row
                continue
            if not columns or len(row) != len(header):
                continue
            if any(cell.get("colspan", "1") != "1" or cell.get("rowspan", "1") != "1"
                   for cell in cells[:max(columns) + 1]):
                continue
            name, prize = (row[index] for index in columns)
            if not 2 <= len(name) <= 160 or not re.fullmatch(CN_PRIZE, prize):
                continue
            line = "\t".join(row)
            if len(normalize_text(line)) < 10:
                continue
            if terms and not any(term in line.casefold() for term in terms):
                continue
            proof = capture(document, title, "\n".join((title, "\t".join(header), line)), quote=line)
            award = AwardInfo(event=event[0] if event else "", short_event=event[0] if event else "",
                              year=year[1] if year else "", tier=prize)
            articles.append(Article(name, "", [proof], award=award))
            if len(articles) == limit:
                return articles
    return articles


def extract_articles(document: FetchedDocument, query: str = "", *, direct: bool = False) -> list[Article]:
    if document.content_type == "application/pdf" or document.body.startswith(b"%PDF-"):
        rows = extract_notice(document, query)
        if not rows and direct and not query:
            return [clean_web_article(document)]
        return rows
    if document.content_type in {"text/html", "application/xhtml+xml"} and b"<table" in document.body.lower():
        if rows := html_award_rows(document, query):
            return rows
    return [clean_web_article(document)]

"""Discover and decode project-level awards in public organizer announcements."""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from itertools import zip_longest
import re
from typing import Literal
from unicodedata import category, normalize
from urllib.parse import parse_qs, urlsplit, urlunsplit
from zipfile import BadZipFile

from bs4 import BeautifulSoup
from pypdf.errors import PyPdfError

from app.award_evidence import CN_PRIZE, official_award_columns, official_prize
from app.connectors.cn_sources.official_tables import (
    TableLine,
    excel_lines,
    html_lines,
    pdf_lines,
    source_format,
    word_lines,
)
from app.connectors.common import valid_link
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text

DEFAULT_OFFICIAL_URLS = (
    "https://www.moe.gov.cn/srcsite/A08/s7056/202602/t20260227_1429516.html",
    "https://jsjds.blcu.edu.cn/info/1041/2914.htm",
    "https://www.tiaozhanbei.net/tzb/results",
    "https://www.tiaozhanbei.net/article/15813/",
    "https://tianchi.aliyun.com/competition/entrance/531830/rankingList",
    "https://tianchi.aliyun.com/university/student_competition",
    "https://www.datafountain.cn/competitions",
    "https://aistudio.baidu.com/competition",
    "https://challenge.xfyun.cn/",
    "https://www.tiaozhanbei.net/article/15816/",
    "https://www.tiaozhanbei.net/article/15818/",
    "https://www.moe.gov.cn/jyb_xxgk/xxgk/neirong/fenlei/sxml_gdjy/gdjy_scjy/cxcyjy_hjmd/",
    "https://jsjds.blcu.edu.cn/wjss.htm",
    "https://cy.ncss.cn/information/2c9583329714f692019ae360e8ee01aa",
    "https://jwc.hznu.edu.cn/c/2025-09-28/3113518.shtml",
    "https://rsj.gz.gov.cn/ywzt/jycy/gxbys/gaqnjycy/content/post_10330061.html",
)
KNOWN_ORGANIZERS = (
    "tiaozhanbei.net", "tianchi.aliyun.com", "datafountain.cn",
    "aistudio.baidu.com", "challenge.xfyun.cn", "jsjds.org", "cy.ncss.cn",
)
DYNAMIC_ORGANIZERS = ("tianchi.aliyun.com", "datafountain.cn", "aistudio.baidu.com", "challenge.xfyun.cn")
ORGANIZER_EVENTS = (
    ("tiaozhanbei.net", "挑战杯"),
    ("tianchi.aliyun.com", "阿里云天池"),
    ("datafountain.cn", "DataFountain"),
    ("aistudio.baidu.com", "飞桨 AI Studio"),
    ("challenge.xfyun.cn", "科大讯飞 AI 开发者大赛"),
    ("jsjds.blcu.edu.cn", "中国大学生计算机设计大赛"),
)
RESULT_TITLE = re.compile(r"获奖(?:名单|公告|公示|作品|结果|项目|通报|情况)|授奖(?:名单|结果|公示|公告)|(?:评审|评选|竞赛|大赛|决赛)结果|公布.{0,35}获奖")
PRELIMINARY = re.compile(r"拟(?:获奖|授奖|授予|表彰|评为)|初(?:评|审)|评审结果公示|预公示|征求意见|提名|入围")
DEFINITIVE = re.compile(r"正式|最终|公布|通报|授奖决定|表彰决定")
ATTACHMENT_TEXT = re.compile(r"名单|获奖|公示|附件|结果|下载")
ATTACHMENT_SUFFIX = re.compile(r"\.(?:xlsx|docx|pdf)(?:$|[?#])", re.I)
REGISTRY_CMS_ATTACHMENT = re.compile(r"/(?:virtual_attach_file\.vsb|system/_content/download\.jsp)(?:$|[?])")
EVENT_NAME = re.compile(
    r"中国国际大学生创新大赛|中国(?:国际)?[“”\"]?互联网\+[“”\"]?大学生创新创业大赛"
    r"|中国大学生计算机设计大赛|全国大学生计算机设计大赛|挑战杯|创青春|阿里云天池|DataFountain"
    r"|AI 原生编程挑战赛|飞桨|科大讯飞 AI 开发者大赛|粤港澳大湾区大学生创业大赛",
    re.I,
)
FULL_CHALLENGE_NAME = re.compile(
    r"[“「『\"]?挑战杯[”」』\"]?\s*(?:全国大学生课外学术科技作品竞赛|中国大学生创业计划竞赛|全国大学生创业计划竞赛)"
)
EDITION = re.compile(r"(?<!\d)20\d{2}(?!\d)|第\s*[0-9零一二三四五六七八九十百]{1,8}\s*届")
TRACK = re.compile(r"[“\"]([^”\"]{2,36})[”\"]\s*赛道|((?:高教主|职教|产业|萌芽|主体|人工智能\+)赛道)")
LABELED_DATE = re.compile(
    r"(?:发布日期|发布时间|发布者\s*[:：]?\s*时间|日期|时间)\s*[:：]?\s*"
    r"(20\d{2})\s*[年./-]\s*(\d{1,2})\s*[月./-]\s*(\d{1,2})\s*日?"
)
ROLE_COLUMNS = {
    "institution": (("学校", "学校名称", "高校", "院校", "所属院校", "参赛学校", "单位", "所属单位", "高校名称"),),
    "people": (("负责人", "项目负责人", "团队负责人", "队长", "第一作者"),
               ("成员", "团队成员", "参赛队员", "参赛成员", "参赛学生", "作者", "完成人")),
}
PRIZE_HEADING = re.compile(rf"(?:(?:拟授|拟获|拟评为)\s*)?(?P<tier>{CN_PRIZE})(?:\s*[（(][^）)]{{1,30}}[）)])?")
MAX_NOTICES_PER_SOURCE = 3
MAX_ATTACHMENTS_PER_NOTICE = 6
SOFT_PARSE_ERRORS = (
    FetchError, PyPdfError, BadZipFile, OSError, ValueError, KeyError, SyntaxError,
    AttributeError, IndexError, TypeError, ImportError,
)


@dataclass(frozen=True)
class OfficialAwardEntry:
    event: str
    edition: str
    track: str
    project: str
    tier: str
    institution: str
    people: tuple[str, ...]
    status: Literal["provisional", "final"]
    notice: FetchedDocument
    document: FetchedDocument
    anchor: str
    title: str
    quote: str
    evidence_text: str
    published_at: str = ""
    award_date: str = ""
    full_event_name: str = ""

    @property
    def anchored_url(self) -> str:
        return urlunsplit(urlsplit(self.document.url)._replace(fragment=self.anchor))


@dataclass(frozen=True)
class OfficialDiagnostic:
    url: str
    stage: Literal["discover", "fetch", "parse"]
    reason: str
    count: int = 0


@dataclass
class OfficialDiscovery:
    entries: list[OfficialAwardEntry] = field(default_factory=list)
    diagnostics: list[OfficialDiagnostic] = field(default_factory=list)


def host_under(url: str, domains: tuple[str, ...]) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return any(host == name or host.endswith("." + name) for name in domains)


def official_host(url: str) -> bool:
    return host_under(url, ("gov.cn", "edu.cn", *KNOWN_ORGANIZERS))


def soup_for(document: FetchedDocument) -> BeautifulSoup:
    return BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)


def notice_title(document: FetchedDocument) -> str:
    if document.content_type not in {"text/html", "application/xhtml+xml"}:
        return ""
    soup = soup_for(document)
    titles = (soup.title, *soup.select("h1, h2, h3, .tit, .title"))
    values = [normalize_text(item.get_text(" ", strip=True)) for item in titles if item]
    return next((value for value in values if RESULT_TITLE.search(value)), values[0] if values else "")


def award_status(value: str) -> Literal["provisional", "final"] | None:
    if PRELIMINARY.search(value) or ("公示" in value and not DEFINITIVE.search(value)):
        return "provisional"
    return "final" if RESULT_TITLE.search(value) else None


def metadata(text: str, notice: FetchedDocument) -> tuple[str, str, str]:
    event_match = EVENT_NAME.search(text)
    event = event_match[0] if event_match else next(
        (name for domain, name in ORGANIZER_EVENTS if host_under(notice.url, (domain,))), ""
    )
    edition_match, track_match = EDITION.search(text), TRACK.search(text)
    return event, edition_match[0] if edition_match else "", (
        track_match[1] or track_match[2] if track_match else ""
    )


def notice_date(notice: FetchedDocument) -> str:
    if notice.content_type not in {"text/html", "application/xhtml+xml"}:
        return ""
    soup = soup_for(notice)
    tag = soup.find("meta", attrs={"name": re.compile(r"^(?:publishdate|published_time|pubdate|publish_time)$", re.I)})
    value = str(tag.get("content", "")) if tag else ""
    match = LABELED_DATE.search("发布时间:" + value) if value else LABELED_DATE.search(soup.get_text(" ", strip=True)[:18_000])
    if match:
        try:
            return date(*(int(part) for part in match.groups())).isoformat()
        except ValueError:
            pass
    return ""


def table_segment(line: TableLine) -> str:
    if line.anchor.startswith(("sheet=", "table=")):
        return line.anchor.split("&", 1)[0]
    return ""


def fill_role(cells: tuple[str, ...], headers: tuple[str, ...], aliases: tuple[str, ...]) -> str:
    index = next((i for i, header in enumerate(headers) if header.replace(" ", "") in aliases), None)
    return cells[index] if index is not None and index < len(cells) else ""


def award_row_date(cells: tuple[str, ...], headers: tuple[str, ...]) -> str:
    value = fill_role(cells, headers, ("获奖日期", "授奖日期", "获奖时间", "颁奖日期"))
    if match := re.fullmatch(r"\s*(20\d{2})\s*[-年./]\s*(\d{1,2})\s*[-月./]\s*(\d{1,2})\s*日?\s*", value):
        try:
            return date(*(int(part) for part in match.groups())).isoformat()
        except ValueError:
            pass
    return ""


def award_project_key(project: str) -> str:
    """Normalize display variants of a complete award-table project name."""
    return "".join(
        character for character in normalize("NFKC", project).casefold()
        if not character.isspace() and not category(character).startswith("P")
    )


def make_entry(
    line: TableLine, headers: tuple[str, ...], columns: tuple[int, int | None], heading: str, title: str,
    document: FetchedDocument, notice: FetchedDocument, published: str,
) -> OfficialAwardEntry | None:
    scope = " ".join((line.scope, title, heading))
    event, edition, track = metadata(scope, notice)
    if award_status(line.scope) == "provisional" and award_status(title) != "provisional":
        title = line.scope
    status = award_status(title) or award_status(scope)
    if not (event and status and line.anchor) or len(line.cells) != len(headers):
        return None
    project_idx, prize_idx = columns
    project = line.cells[project_idx]
    original_prize = line.cells[prize_idx] if prize_idx is not None else heading
    tier = official_prize(original_prize)
    if not (2 <= len(project) <= 160 and tier) or RESULT_TITLE.fullmatch(project):
        return None
    if PRELIMINARY.search(original_prize) or original_prize.startswith(("拟授", "拟获", "拟评")):
        status = "provisional"
    # Only the printed row and its original table headings enter the text capture.
    quote = "\t".join(line.cells)
    evidence = "\n".join((title, heading or "-", "\t".join(headers), quote))
    if len(normalize_text(quote)) < 10:
        return None
    institution = fill_role(line.cells, headers, ROLE_COLUMNS["institution"][0])
    people = tuple(dict.fromkeys(
        member.strip() for aliases in ROLE_COLUMNS["people"]
        for member in re.split(r"[、，,；;]", fill_role(line.cells, headers, aliases)) if member.strip()
    ))
    return OfficialAwardEntry(event, edition, track, project, tier, institution, people, status,
                              notice, document, line.anchor, title, quote, evidence, published,
                              award_row_date(line.cells, headers) if status == "final" else "",
                              name_match[0] if (name_match := FULL_CHALLENGE_NAME.search(scope)) else event)


def parse_award_document(
    document: FetchedDocument, *, notice: FetchedDocument | None = None, limit: int = 60,
    project_query: str = "",
) -> list[OfficialAwardEntry]:
    """Decode result rows only from a trusted, identified public result document."""
    requested_project = award_project_key(project_query)
    if limit <= 0 or (project_query and not requested_project):
        return []
    notice = notice or document
    if not official_host(notice.url) or not official_host(document.url):
        return []
    kind = source_format(document)
    title = notice_title(notice)
    if kind == "pdf":
        lines = pdf_lines(document)
    elif kind == "xlsx":
        lines = excel_lines(document)
    elif kind == "docx":
        lines = word_lines(document)
    else:
        lines = html_lines(document)
    published = notice_date(notice)
    headers: tuple[str, ...] = ()
    columns = None
    segment, heading = "", ""
    entries = []
    seen = set()
    for line in lines:
        current = table_segment(line)
        if current and current != segment:
            if segment.startswith("sheet="):
                heading = ""
            segment, headers = current, ()
            columns = None
        nonempty = list(dict.fromkeys(cell for cell in line.cells if cell))
        if len(nonempty) == 1:
            label = nonempty[0]
            if EVENT_NAME.search(label) and RESULT_TITLE.search(label) and len(label) <= 180:
                if not title or (notice is not document and award_status(title) != "provisional"):
                    title = label
            elif PRIZE_HEADING.fullmatch(label):
                heading = label
            elif line.scope and PRIZE_HEADING.fullmatch(line.scope):
                heading = line.scope
            continue
        if detected_columns := official_award_columns(line.cells):
            headers = line.cells
            columns = detected_columns
            if PRIZE_HEADING.fullmatch(line.scope):
                heading = line.scope
            continue
        if not columns or len(line.cells) != len(headers):
            continue
        if requested_project and award_project_key(line.cells[columns[0]]) != requested_project:
            continue
        try:
            entry = make_entry(line, headers, columns, heading, title or line.scope, document, notice, published)
        except (IndexError, ValueError):
            continue
        if entry:
            key = (entry.event, entry.edition, entry.track, entry.project, entry.institution, entry.tier, entry.status)
            if key not in seen:
                seen.add(key)
                entries.append(entry)
        if len(entries) >= limit:
            break
    lines.close()
    return entries


def award_links(document: FetchedDocument) -> tuple[list[str], list[str]]:
    soup = soup_for(document)
    attachments_in_dom, notices_in_dom = {}, {}
    is_result_page = RESULT_TITLE.search(notice_title(document))
    for shell in soup.select("nav, footer, header, .moe-ogi-navlist"):
        shell.decompose()
    content = soup.select_one("dl#list") if host_under(document.url, ("moe.gov.cn",)) else None
    for item in (content or soup).select("a[href]"):
        link = valid_link(str(item["href"]), document.url)
        if not link or not official_host(link) or link == document.url:
            continue
        seen_title = normalize_text(item.get_text(" ", strip=True) or str(item.get("title") or ""))
        nearby = normalize_text(item.parent.get_text(" ", strip=True))[:140] if item.parent else ""
        parts = urlsplit(link)
        ncss_attachment = parts.hostname == "cy.ncss.cn" and parts.path == "/picture" and any(
            ATTACHMENT_SUFFIX.search(filename) for filename in parse_qs(parts.query).get("name", ())
        )
        if ATTACHMENT_SUFFIX.search(link) or REGISTRY_CMS_ATTACHMENT.search(parts.path) or ncss_attachment:
            if ATTACHMENT_TEXT.search(seen_title + nearby) or is_result_page:
                attachments_in_dom[link] = None
        elif RESULT_TITLE.search(seen_title):
            notices_in_dom[link] = None
    return list(attachments_in_dom)[:MAX_ATTACHMENTS_PER_NOTICE], list(notices_in_dom)[:MAX_NOTICES_PER_SOURCE]


def _discover_source(
    fetcher: PublicFetcher, url: str, limit: int,
    render: Callable[[FetchedDocument], FetchedDocument] | None,
    project_query: str,
) -> OfficialDiscovery:
    result = OfficialDiscovery()
    visited = set()

    def get(link: str, *, attachment: bool = False) -> FetchedDocument | None:
        if link in visited or not official_host(link):
            return None
        visited.add(link)
        try:
            source = fetcher.with_official_attachment_limit(host=urlsplit(link).hostname) if attachment else fetcher
            document = source.get(link)
            if not official_host(document.url):
                raise FetchError("官方赛事来源跳转到未识别的外部站点")
            return document
        except FetchError as exc:
            result.diagnostics.append(OfficialDiagnostic(link, "fetch", str(exc)))
            return None

    def extract(document: FetchedDocument, notice: FetchedDocument | None = None) -> None:
        try:
            entries = parse_award_document(
                document, notice=notice, limit=limit - len(result.entries), project_query=project_query,
            )
        except SOFT_PARSE_ERRORS as exc:
            result.diagnostics.append(OfficialDiagnostic(document.url, "parse", f"名单解析失败（{type(exc).__name__}）"))
        else:
            result.entries.extend(entries)
            empty_reason = "未读到该作品的逐项获奖证据" if project_query else "未读到逐项获奖名单"
            result.diagnostics.append(OfficialDiagnostic(document.url, "parse", "识别作品奖项" if entries else empty_reason, len(entries)))

    def process(document: FetchedDocument, *, follow_notices: bool) -> None:
        if document.content_type not in {"text/html", "application/xhtml+xml"}:
            extract(document)
            return
        attachments, notices = award_links(document)
        title = notice_title(document)
        if render and not (attachments or notices) and host_under(document.url, DYNAMIC_ORGANIZERS):
            try:
                document = render(document)
            except FetchError as exc:
                result.diagnostics.append(OfficialDiagnostic(document.url, "fetch", str(exc)))
            else:
                attachments, notices = award_links(document)
                title = notice_title(document)
        if RESULT_TITLE.search(title):
            extract(document)
        result.diagnostics.append(OfficialDiagnostic(document.url, "discover", "公告附件与同站结果入口", len(attachments) + len(notices)))
        for link in attachments:
            if len(result.entries) >= limit:
                break
            if attachment := get(link, attachment=True):
                extract(attachment, notice=document)
        if follow_notices:
            for link in notices:
                if len(result.entries) >= limit:
                    break
                if child := get(link):
                    process(child, follow_notices=False)

    if document := get(url):
        process(document, follow_notices=True)
    return result


def discover_official_awards(
    fetcher: PublicFetcher, limit: int, *, source_urls: tuple[str, ...] | None = None,
    render: Callable[[FetchedDocument], FetchedDocument] | None = None,
    project_query: str = "",
) -> OfficialDiscovery:
    if limit < 1:
        return OfficialDiscovery()
    sources = tuple(dict.fromkeys(source_urls if source_urls is not None else DEFAULT_OFFICIAL_URLS))[:16]
    if project_query and source_urls is None:
        # Let known attachments start before browser work can occupy the shared
        # deadline. Routine collection keeps its existing source order.
        sources = tuple(sorted(sources, key=lambda url: host_under(url, DYNAMIC_ORGANIZERS)))
    with ThreadPoolExecutor(max_workers=12 if project_query else 6, thread_name_prefix="official-award") as pool:
        tasks = [pool.submit(_discover_source, fetcher, url, limit, render, project_query) for url in sources]
        found = [task.result() for task in tasks]
    result = OfficialDiscovery(diagnostics=[notice for page in found for notice in page.diagnostics])
    seen = set()
    for group in zip_longest(*(page.entries for page in found)):
        for entry in group:
            if entry is None:
                continue
            key = (entry.event, entry.edition, entry.track, entry.project, entry.institution, entry.status)
            if key in seen:
                continue
            seen.add(key)
            result.entries.append(entry)
            if len(result.entries) >= limit:
                return result
    return result

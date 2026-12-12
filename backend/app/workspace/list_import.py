import base64
import binascii
import csv
import re
from collections.abc import Iterator
from dataclasses import dataclass
from io import StringIO
from pathlib import PurePath
from zipfile import BadZipFile

from pypdf.errors import PyPdfError

from app.analytics.software_track import classify_software
from app.award_evidence import OFFICIAL_NAME_HEADERS, OFFICIAL_PRIZE_HEADERS
from app.connectors.cn_sources.official_tables import TableLine, clean_cells, excel_lines, pdf_lines
from app.connectors.cn_sources.official_awards import official_host
from app.connectors.common import valid_link
from app.connectors.global_sources.devpost_community_connector import is_devpost_project
from app.fetching import FetchError, FetchedDocument
from app.provenance_gate import normalize_text, repo_identity
from app.workspace.batch_models import BatchImport, BatchLink, BatchRow, MAX_INPUT_BYTES

MAX_ROWS = 5_000
MEDIA_TYPES = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".csv": "text/csv",
               ".pdf": "application/pdf", ".txt": "text/plain"}
HEADERS = {
    "title": (OFFICIAL_NAME_HEADERS - {"队伍名称", "团队名称"}) | {"创业项目名称", "作品", "项目", "项目名称和团队", "project", "projectname", "title", "name"},
    "institution": {"院校", "学校", "学校名称", "高校", "高校名称", "所属院校", "团队", "团队名称", "团队成员", "单位",
                    "school", "institution", "team"},
    "team": {"负责人", "团队负责人", "队长", "成员", "参赛队员", "teamlead", "members"},
    "award": OFFICIAL_PRIZE_HEADERS | {"赛事与奖级", "award", "prize"},
    "event": {"赛事", "赛事全称", "比赛名称", "竞赛名称", "event", "competition"},
    "track": {"赛道", "组别", "方向", "track", "category"},
    "edition": {"届次", "届数", "edition"},
    "year": {"年份", "年度", "year"},
    "project_url": {"官方作品链接", "作品链接", "项目链接", "projecturl", "devpost", "url"},
}
URL = re.compile(r"https?://[^\s<>\"'|｜，、；。]+", re.I)


@dataclass(frozen=True)
class TextLine(TableLine):
    raw: str = ""


def link_kind(url: str) -> BatchLink:
    if not valid_link(url):
        return BatchLink(url=url, kind="unsupported", disposition="unused", reason="链接无效或受限")
    if is_devpost_project(url):
        return BatchLink(url=url, kind="devpost", disposition="source", reason="用于检查公开作品、团队及奖项")
    if identity := repo_identity(url):
        return BatchLink(url=url, kind="github" if identity[0] == "github.com" else "gitee",
                         disposition="candidate", reason="输入仅提供候选仓库，仍需公开来源证明归属")
    if official_host(url):
        return BatchLink(url=url, kind="source", disposition="source", reason="用于定位公开获奖名单，内容仍需逐项核查")
    return BatchLink(url=url, kind="unsupported", disposition="unused", reason="未识别为支持的作品、仓库或主办方来源")


def parse_links(cells: tuple[str, ...]) -> list[BatchLink]:
    urls = dict.fromkeys(match.rstrip(").]") for cell in cells for match in URL.findall(cell))
    links = [link_kind(url) for url in urls]
    for kind in ("devpost", "source"):
        matches = [link for link in links if link.kind == kind]
        if len(matches) > 1:
            for link in matches:
                link.disposition, link.reason = "unused", "存在多个同类来源，请人工选择一条后重新核验"
    return links


def decode(payload: BatchImport) -> tuple[str, str, bytes]:
    if payload.text.strip() and not payload.content and not payload.filename:
        return "粘贴的获奖名单.txt", "text/plain", payload.text.encode("utf-8")
    if payload.text.strip() or not payload.content or not payload.filename:
        raise ValueError("请粘贴名单，或选择一份 XLSX、CSV、PDF 附件")
    filename = PurePath(payload.filename.replace("\\", "/")).name
    ext = PurePath(filename).suffix.casefold()
    if ext not in {".xlsx", ".pdf", ".csv"} or any(ord(char) < 32 for char in filename):
        raise ValueError("附件仅支持 XLSX、CSV、PDF")
    try:
        body = base64.b64decode(payload.content, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("附件编码无效") from exc
    if not 0 < len(body) <= MAX_INPUT_BYTES:
        raise ValueError("附件为空或超过 20 MiB")
    if (ext == ".pdf" and not body.startswith(b"%PDF-")) or (ext == ".xlsx" and not body.startswith(b"PK\x03\x04")):
        raise ValueError("附件内容与扩展名不符")
    return filename, MEDIA_TYPES[ext], body


def text_lines(body: bytes, mime: str) -> Iterator[TableLine]:
    try:
        source = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = body.decode("gb18030")
    if "\x00" in source:
        raise ValueError("名单含无效文本")
    if mime == "text/plain":
        for index, line in enumerate(source.splitlines(), start=1):
            yield TextLine(f"row={index}", clean_cells(re.split(r"[|｜\t]", line.strip())), raw=line)
        return
    lines = StringIO(source, newline="")
    dialect = csv.Sniffer().sniff(source[:4_096], delimiters=",;\t") if any(c in source[:4096] for c in ",;\t") else csv.excel
    reader = csv.reader(lines, dialect=dialect)
    source_lines = source.splitlines(keepends=True)
    row = 1
    for values in reader:
        yield TextLine(f"row={row}", clean_cells(values), raw="".join(source_lines[row - 1:reader.line_num]).rstrip("\r\n"))
        row = reader.line_num + 1


def parse_rows(filename: str, mime: str, body: bytes) -> list[BatchRow]:
    # An uploaded file contributes traceable inputs. Its name and contents do
    # not confer official status on any asserted award, identity, or date.
    document = FetchedDocument("", body, mime, None, 0, filename, "")
    stream = (excel_lines(document) if mime == MEDIA_TYPES[".xlsx"] else pdf_lines(document)
              if mime == "application/pdf" else text_lines(body, mime))
    columns: dict[str, int] = {}
    rows: list[BatchRow] = []
    sheet = ""
    seen: dict[tuple, str] = {}
    try:
        for line in stream:
            if line.anchor.startswith("sheet=") and line.anchor.split("&", 1)[0] != sheet:
                sheet = line.anchor.split("&", 1)[0]
                columns = {}
            values = [value.replace(" ", "").rstrip(":：").casefold() for value in line.cells]
            possible = {field: i for i, value in enumerate(values) for field, names in HEADERS.items() if value in names}
            if "title" in possible:
                columns = possible
                continue
            if not line.anchor or not any(line.cells):
                continue

            def column(field: str, fallback: int = -1) -> str:
                index = columns.get(field, fallback if not columns else -1)
                return line.cells[index] if 0 <= index < len(line.cells) else ""

            title = column("title", 0)[:180]
            institution = column("institution", 1)[:160]
            team, track, edition, year = (column(field)[:160] for field in ("team", "track", "edition", "year"))
            event, tier = column("event")[:180], column("award", 2)[:180]
            if not columns:
                if URL.match(institution):
                    institution = ""
                if URL.match(tier):
                    tier = ""
            if not event and "·" in tier:
                event, tier = (part.strip() for part in tier.rsplit("·", 1))
            award = " · ".join(filter(None, (event, edition, year, track, tier)))[:500]
            links = parse_links(line.cells)
            project_url = next((link.url for link in links if link.kind == "devpost" and link.disposition == "source"), "")
            source_url = next((link.url for link in links if link.kind == "source" and link.disposition == "source"), "")
            candidates = [link.url for link in links if link.disposition == "candidate"]
            raw = line.raw if isinstance(line, TextLine) else " | ".join(line.cells)
            category = classify_software(title, award, line.scope)
            key = tuple(normalize_text(value).casefold() for value in (title, institution, team, award)) + tuple(sorted(link.url for link in links))
            disposition, reason = "valid", ""
            if not title or re.fullmatch(r"\d+", title) or (not columns and mime not in {"text/plain", "text/csv"}):
                disposition, reason = "excluded", "未在作品名称列识别到有效项目"
            elif key in seen:
                disposition, reason = "duplicate", f"重复输入，同一条目首次位于 {seen[key]}"
            else:
                seen[key] = line.anchor
                if project_url and category == "unknown":
                    category = "software"
                if category == "unknown":
                    reason = "软件分类未知，请补充类型或公开来源"
                elif category == "other":
                    reason = "分类为非软件，未发起软件核验"
            rows.append(BatchRow(title=title, institution=institution, award=award, anchor=line.anchor, original_text=raw,
                                 disposition=disposition, software_track=category, project_url=project_url, event=event,
                                 track=track, tier=tier, edition=edition, year=year, team=team, links=links,
                                 award_source=source_url, repository_hint=candidates[0] if len(candidates) == 1 else "",
                                 check_status="pending" if disposition == "valid" and category == "software" else "unchecked",
                                 check_reason=reason))
            if len(rows) > MAX_ROWS:
                raise ValueError("名单超过 5,000 条可读记录，请拆分后导入")
    except (csv.Error, PyPdfError, BadZipFile, UnicodeError, FetchError, RuntimeError, TypeError, KeyError, IndexError, OSError) as exc:
        raise ValueError("附件无法解码为带作品列的可核对名单") from exc
    finally:
        stream.close()
    if not any(row.disposition == "valid" for row in rows):
        raise ValueError("未识别到作品行。请保留作品名称列，扫描版 PDF 可先转换成文本或表格")
    return rows

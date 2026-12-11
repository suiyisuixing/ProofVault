import base64
import binascii
import csv
import re
from collections.abc import Iterator
from io import StringIO
from pathlib import PurePath
from zipfile import BadZipFile

from pypdf.errors import PyPdfError

from app.analytics.software_track import classify_software
from app.award_evidence import OFFICIAL_NAME_HEADERS, OFFICIAL_PRIZE_HEADERS
from app.connectors.cn_sources.official_tables import TableLine, clean_cells, excel_lines, pdf_lines
from app.connectors.common import valid_link
from app.connectors.global_sources.devpost_community_connector import is_devpost_project
from app.fetching import FetchError, FetchedDocument
from app.provenance_gate import normalize_text
from app.workspace.batch_models import BatchImport, BatchRow, MAX_INPUT_BYTES

MAX_ROWS = 5_000
MEDIA_TYPES = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".csv": "text/csv",
               ".pdf": "application/pdf", ".txt": "text/plain"}
HEADERS = {
    "title": (OFFICIAL_NAME_HEADERS - {"队伍名称", "团队名称"}) | {"创业项目名称", "作品", "项目", "项目名称和团队", "project", "projectname", "title", "name"},
    "institution": {"院校", "学校", "学校名称", "高校", "高校名称", "所属院校", "团队", "团队名称", "团队成员", "单位",
                    "school", "institution", "team"},
    "award": OFFICIAL_PRIZE_HEADERS | {"赛事与奖级", "award", "prize"},
    "event": {"赛事", "赛事全称", "比赛名称", "竞赛名称", "event", "competition"},
    "track": {"赛道", "组别", "方向", "track", "category"},
    "project_url": {"官方作品链接", "作品链接", "项目链接", "projecturl", "devpost", "url"},
}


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
            yield TableLine(f"row={index}", clean_cells(re.split(r"[|｜\t]", line.strip())))
        return
    lines = StringIO(source, newline="")
    dialect = csv.Sniffer().sniff(source[:4_096], delimiters=",;\t") if any(c in source[:4096] for c in ",;\t") else csv.excel
    reader = csv.reader(lines, dialect=dialect)
    row = 1
    for values in reader:
        yield TableLine(f"row={row}", clean_cells(values))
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
    seen = set()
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
            if not line.anchor or (not columns and mime not in {"text/plain", "text/csv"}):
                continue
            title_idx = columns.get("title", 0)
            if title_idx >= len(line.cells) or not (title := line.cells[title_idx][:180]) or re.fullmatch(r"\d+", title):
                continue
            def column(field: str, fallback: int = -1) -> str:
                index = columns.get(field, fallback if not columns else -1)
                return line.cells[index] if 0 <= index < len(line.cells) else ""

            institution = column("institution", 1)[:160]
            track = column("track")
            award = " · ".join(filter(None, (column("event"), track, column("award", 2))))[:240]
            index = columns.get("project_url", 3 if not columns else -1)
            candidate = valid_link(line.cells[index]) if 0 <= index < len(line.cells) and line.cells[index].startswith("https://") else ""
            project_url = candidate if is_devpost_project(candidate) else ""
            key = (normalize_text(title).casefold(), institution.casefold(), award.casefold(), project_url)
            if key in seen:
                continue
            seen.add(key)
            category = classify_software(title, award, line.scope)
            rows.append(BatchRow(title=title, institution=institution, award=award, anchor=line.anchor,
                                 software_track="software" if project_url and category == "unknown" else category,
                                 project_url=project_url))
            if len(rows) > MAX_ROWS:
                raise ValueError("名单超过 5,000 条可读记录，请拆分后导入")
    except (csv.Error, PyPdfError, BadZipFile, UnicodeError, FetchError, RuntimeError, TypeError, KeyError, IndexError, OSError) as exc:
        raise ValueError("附件无法解码为带作品列的可核对名单") from exc
    finally:
        stream.close()
    if not rows:
        raise ValueError("未识别到作品行。请保留作品名称列，扫描版 PDF 可先转换成文本或表格")
    return rows

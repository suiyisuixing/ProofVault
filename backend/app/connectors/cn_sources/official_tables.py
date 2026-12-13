"""Bounded readers for public result lists and their source coordinates."""
from collections import defaultdict
from collections.abc import Iterator
from copy import copy
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urlencode
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as DecompressionError

from bs4 import BeautifulSoup
from pypdf import PdfReader

from app.fetching import FetchedDocument, FetchError
from app.provenance_gate import normalize_text

MAX_PDF_PAGES = 120
MAX_OFFICE_ROWS = 5_000
MAX_COLUMNS = 64
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
OFFICE_CHUNK_BYTES = 64 * 1024
XML_DECLARATIONS = (b"<!DOCTYPE", b"<!ENTITY")
XML_OVERLAP = max(map(len, XML_DECLARATIONS)) - 1
MAX_PDF_OBJECTS = 12_000


@dataclass(frozen=True)
class TableLine:
    anchor: str
    cells: tuple[str, ...]
    scope: str = ""


def clean_cells(parts) -> tuple[str, ...]:
    return tuple(normalize_text(str(value)) if value is not None else "" for value in parts)


def _validate_office_member(package: ZipFile, member: ZipInfo, remaining: int) -> int:
    # OOXML uses stored or deflated entries. Other codecs can expand without a read limit.
    if member.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or member.flag_bits & 1:
        raise FetchError("获奖附件使用不支持的压缩或加密方式")
    # ZipExtFile normally truncates output to the directory's file_size. Allow
    # a probe past that declaration without changing the parser's metadata.
    probe = copy(member)
    probe.file_size = remaining + 1
    is_xml = member.filename.lower().endswith((".xml", ".rels"))
    tail = b""
    count = 0
    with package.open(probe) as stream:
        while chunk := stream.read(min(OFFICE_CHUNK_BYTES, remaining + 1)):
            count += len(chunk)
            remaining -= len(chunk)
            if remaining < 0:
                raise FetchError("获奖附件的展开体积超过限制")
            if count > member.file_size:
                raise FetchError("获奖附件的实际展开体积与声明不符")
            if is_xml:
                window = tail + chunk.replace(b"\x00", b"").upper()
                if any(token in window for token in XML_DECLARATIONS):
                    raise FetchError("获奖附件包含禁止的 XML 类型声明")
                tail = window[-XML_OVERLAP:]
    if count != member.file_size:
        raise FetchError("获奖附件的实际展开体积与声明不符")
    return remaining


def validate_office_package(data: bytes) -> None:
    try:
        with ZipFile(BytesIO(data)) as package:
            files = package.infolist()
            if len(files) > 2_048 or sum(file.file_size for file in files) > MAX_PACKAGE_BYTES:
                raise FetchError("获奖附件的展开体积超过限制")
            remaining = MAX_PACKAGE_BYTES
            for member in files:
                remaining = _validate_office_member(package, member, remaining)
    except (BadZipFile, EOFError, DecompressionError, NotImplementedError) as exc:
        raise FetchError("获奖附件压缩包损坏或格式不受支持") from exc


def excel_lines(document: FetchedDocument) -> Iterator[TableLine]:
    from openpyxl import load_workbook

    validate_office_package(document.body)
    sheetbook = load_workbook(BytesIO(document.body), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in sheetbook.worksheets[:24]:
            if sheet.sheet_state != "visible":
                continue
            for index, row in enumerate(
                sheet.iter_rows(max_row=min(sheet.max_row or MAX_OFFICE_ROWS, MAX_OFFICE_ROWS),
                                max_col=min(sheet.max_column or MAX_COLUMNS, MAX_COLUMNS), values_only=True),
                start=1,
            ):
                yield TableLine(urlencode({"sheet": sheet.title, "row": index}), clean_cells(row), sheet.title)
    finally:
        sheetbook.close()


def word_lines(document: FetchedDocument) -> Iterator[TableLine]:
    from docx import Document
    from docx.text.paragraph import Paragraph

    validate_office_package(document.body)
    word = Document(BytesIO(document.body))
    table = 0
    for block in word.iter_inner_content():
        if isinstance(block, Paragraph):
            yield TableLine("", (normalize_text(block.text),))
            continue
        table += 1
        if table > 100:
            break
        for index, row in enumerate(block.rows[:MAX_OFFICE_ROWS], start=1):
            cells = [""] * row.grid_cols_before + [cell.text for cell in row.cells[:MAX_COLUMNS]]
            yield TableLine(f"table={table}&row={index}", clean_cells(cells))


def html_lines(document: FetchedDocument) -> Iterator[TableLine]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    for element in soup.select("script, style, template, noscript, nav, header, footer, [hidden]"):
        element.decompose()
    table_count = 0
    for element in soup.find_all(("table", "h2", "h3", "h4", "p")):
        if element.find_parent("table") is not None:
            continue
        if element.name != "table":
            yield TableLine("", (normalize_text(element.get_text(" ", strip=True)),))
            continue
        table_count += 1
        if table_count > 100:
            break
        for index, row in enumerate(element.find_all("tr", limit=MAX_OFFICE_ROWS), start=1):
            if row.find_parent("table") is not element:
                continue
            cells = row.find_all(("td", "th"), recursive=False, limit=MAX_COLUMNS)
            if any(cell.get("rowspan", "1") != "1" for cell in cells):
                # Rows with any vertical merge need a source-specific decoder.
                break
            yield TableLine(f"table={table_count}&row={index}",
                            clean_cells(cell.get_text(" ", strip=True) for cell in cells))


def point(x: float, y: float, matrix) -> tuple[float, float]:
    return x * matrix[0] + y * matrix[2] + matrix[4], x * matrix[1] + y * matrix[3] + matrix[5]


def wrapped_text(fragments: list[tuple[float, float, str]]) -> str:
    lines: list[list[tuple[float, str]]] = []
    baseline = None
    for x, y, text in sorted(fragments, key=lambda item: (-item[1], item[0])):
        # Mixed Latin and Han fonts may differ by a small offset on one line.
        if baseline is None or baseline - y > .8:
            lines.append([])
            baseline = y
        lines[-1].append((x, text))
    parts = ["".join(text for _, text in sorted(line)) for line in lines]
    merged = ""
    for part in parts:
        if merged and part and merged[-1:].isascii() and part[:1].isascii() and merged[-1:].isalnum() and part[:1].isalnum():
            merged += " "
        merged += part
    return normalize_text(merged)


def horizontal_rows(horizontal, vertical) -> dict:
    """Recover ruled rows whose borders are drawn as thin filled rectangles."""
    spans = defaultdict(set)
    for left, right, y in horizontal:
        spans[left, right].add(y)
    rows = {}
    for (left, right), boundaries in spans.items():
        levels = sorted(boundaries)
        for bottom, top in zip(levels, levels[1:]):
            if not 7 <= top - bottom <= 160:
                continue
            divides = sorted({
                x for x, start, end in vertical if left + 2 < x < right - 2
                and start <= bottom + .7 and end >= top - .7
            })
            columns = [left, *divides, right]
            if len(columns) <= MAX_COLUMNS + 1:
                rows[bottom, top] = list(zip(columns, columns[1:]))
    return rows


def pdf_grid_rows(page) -> tuple[str, list[tuple[str, ...]]]:
    """Read positioned text from clipped cells or explicitly ruled rows."""
    frames: set[tuple[float, float, float, float]] = set()
    fragments: list[tuple[float, float, str]] = []
    horizontal, vertical = set(), set()
    width, height = float(page.mediabox.width), float(page.mediabox.height)

    def operand(operator, values, cm, _tm):
        if operator != b"re" or len(values) != 4 or len(frames) >= MAX_PDF_OBJECTS:
            return
        x, y, w, h = map(float, values)
        if cm[1] != 0 or cm[2] != 0:
            return
        first, last = point(x, y, cm), point(x + w, y + h, cm)
        left, right = sorted((first[0], last[0]))
        bottom, top = sorted((first[1], last[1]))
        if 8 <= w < width * .95 and 7 <= h < height * .26:
            frames.add((round(bottom, 1), round(top, 1), round(left, 1), round(right, 1)))
        elif width * .2 <= w < width * .95 and .2 <= h <= 3 and len(horizontal) < MAX_PDF_OBJECTS:
            horizontal.add((round(left, 1), round(right, 1), round((bottom + top) / 2, 1)))
        elif .2 <= w <= 3 and h >= 7 and len(vertical) < MAX_PDF_OBJECTS:
            vertical.add((round((left + right) / 2, 1), round(bottom, 1), round(top, 1)))

    def visit(value, cm, tm, _font, _size):
        if not value.strip() or len(fragments) >= MAX_PDF_OBJECTS:
            return
        x, y = point(tm[4], tm[5], cm)
        fragments.append((x, y, value.strip("\r\n")))

    page_text = page.extract_text(visitor_operand_before=operand, visitor_text=visit) or ""
    grids = defaultdict(list)
    for bottom, top, left, right in sorted(frames):
        grids[bottom, top].append((left, right))
    for span, cols in horizontal_rows(horizontal, vertical).items():
        if span not in grids:
            grids[span] = cols
    lines: list[tuple[str, ...]] = []
    for (bottom, top), columns in sorted(grids.items(), key=lambda item: -item[0][1]):
        if len(columns) > MAX_COLUMNS or any(a[1] > b[0] + .3 for a, b in zip(columns, columns[1:])):
            continue
        row_fragments = [(x, y, value) for x, y, value in fragments if bottom <= y < top]
        cells = tuple(
            wrapped_text([(x, y, value) for x, y, value in row_fragments if left <= x < right])
            for left, right in columns
        )
        if any(cells):
            lines.append(cells)
    return page_text, lines


def pdf_lines(document: FetchedDocument) -> Iterator[TableLine]:
    reader = PdfReader(BytesIO(document.body))
    if reader.is_encrypted:
        raise FetchError("获奖附件为加密 PDF")
    for page_idx, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        try:
            if len(page.get_contents().get_data()) > 16 * 1024 * 1024:
                continue
        except AttributeError:
            continue
        page_text, rows = pdf_grid_rows(page)
        if page_idx == 1:
            for title in page_text.splitlines()[:12]:
                yield TableLine("", (normalize_text(title),))
        # Without cell geometry there is no reliable way to associate a wrapped
        # project name with its award row. Leave such PDFs for manual review.
        for row_idx, cells in enumerate(rows, start=1):
            yield TableLine(f"page={page_idx}&row={row_idx}", cells)


def source_format(document: FetchedDocument) -> str:
    from urllib.parse import urlsplit

    path = urlsplit(document.url).path.lower()
    mime = document.content_type
    if document.body.startswith(b"%PDF-"):
        return "pdf"
    if document.body.startswith(b"PK"):
        if path.endswith(".xlsx") or "spreadsheetml" in mime:
            return "xlsx"
        if path.endswith(".docx") or "wordprocessingml" in mime:
            return "docx"
        # University CMS attachment URLs often have opaque IDs and an octet-stream MIME type.
        try:
            with ZipFile(BytesIO(document.body)) as package:
                names = set(package.namelist())
                if "xl/workbook.xml" in names:
                    return "xlsx"
                if "word/document.xml" in names:
                    return "docx"
        except BadZipFile:
            pass
    if mime in {"text/html", "application/xhtml+xml"}:
        return "html"
    raise FetchError("来源未返回可解析的 HTML、PDF、Excel 或 Word 名单")

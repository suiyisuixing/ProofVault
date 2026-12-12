"""Read archived evidence without executing markup or contacting its source."""
from io import BytesIO
import json
import re
from urllib.parse import parse_qs
from zipfile import BadZipFile

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.connectors.cn_sources.official_tables import MAX_PDF_PAGES, excel_lines, source_format, word_lines
from app.fetching import FetchedDocument, FetchError
from app.schemas import WireModel

PREVIEW_PAGE_SIZE = 100_000
HTML = re.compile(rb"<(?:!doctype\s+html|html\b|body\b|article\b|div\b|head\b)", re.I)


class SnapshotPreview(WireModel):
    sha256: str
    text: str
    kind: str
    next_offset: int | None = None


def pdf_text(raw: bytes) -> str:
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted:
        return ""
    sections = []
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], 1):
        contents = page.get_contents()
        if contents is None or len(contents.get_data()) > 16 * 1024 * 1024:
            continue
        if text := page.extract_text():
            sections.append(f"第 {number} 页\n{text.strip()}")
    return "\n\n".join(sections)


def office_text(raw: bytes, url: str, mime: str) -> tuple[str, str]:
    document = FetchedDocument(url, raw, mime, None, 200, "", "")
    kind = source_format(document)
    lines = excel_lines(document) if kind == "xlsx" else word_lines(document)
    text = []
    for line in lines:
        if not any(line.cells):
            continue
        anchor = parse_qs(line.anchor)
        location = []
        if anchor.get("sheet"):
            location.append(f"工作表 {anchor['sheet'][0]}")
        if anchor.get("table"):
            location.append(f"表 {anchor['table'][0]}")
        if anchor.get("row"):
            location.append(f"第 {anchor['row'][0]} 行")
        cells = " | ".join(line.cells)
        text.append(f"{' · '.join(location)}    {cells}" if location else cells)
    return "\n".join(text), kind


def text_preview(raw: bytes, url: str, mime: str) -> tuple[str, str]:
    try:
        if raw.startswith(b"%PDF-"):
            return pdf_text(raw), "pdf"
        if raw.startswith(b"PK\x03\x04"):
            return office_text(raw, url, mime)
        if mime in {"text/html", "application/xhtml+xml"} or HTML.search(raw[:1024]):
            document = BeautifulSoup(raw, "html.parser")
            for tag in document.select("script, style, iframe, template, noscript"):
                tag.decompose()
            return (document.body or document).get_text("\n", strip=True), "html"
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16"), "text"
        if b"\0" in raw[:4096] or sum(byte < 32 and byte not in (9, 10, 13) for byte in raw[:512]) > 12:
            return "", "binary"
        try:
            decoded = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = raw.decode("gb18030")
        if len(decoded) <= 1_000_000 and decoded.lstrip().startswith(("{", "[")):
            try:
                return json.dumps(json.loads(decoded), ensure_ascii=False, indent=2), "json"
            except (ValueError, RecursionError):
                pass
        return decoded, "text"
    except (BadZipFile, FetchError, PyPdfError, TypeError, ValueError, KeyError, OSError, RuntimeError, SyntaxError):
        return "", "binary"


def paginate(sha256: str, text: str, kind: str, offset: int) -> SnapshotPreview:
    end = offset + PREVIEW_PAGE_SIZE
    return SnapshotPreview(sha256=sha256, text=text[offset:end], kind=kind,
                           next_offset=end if end < len(text) else None)

from io import BytesIO

import httpx
import pytest
from docx import Document
from openpyxl import Workbook

from app.award_evidence import award_tier_in_text, award_patterns
from app.connectors.cn_sources.official_awards import discover_official_awards, parse_award_document
from app.connectors.cn_sources.official_tables import pdf_grid_rows, wrapped_text
from app.fetching import FetchError, FetchedDocument, PublicFetcher
from app.provenance_gate import normalize_text

BASE = "https://contest.example.edu.cn"
TITLE = "中国国际大学生创新大赛（2026）高教主赛道获奖名单"
PROJECT = "融合低功耗滑轨与视觉的巡检系统"
HTML = f"""
<html><title>{TITLE}</title><body><h1>{TITLE}</h1>
<p>发布日期：2026年6月1日</p><h2>金奖</h2>
<table>
<tr><th>参赛项目</th><th>学校</th><th>负责人</th></tr>
<tr><td>{PROJECT}</td><td>测试大学</td><td>测试人员</td></tr>
</table></body></html>
"""


def fetched(path, body, mime="text/html"):
    return FetchedDocument(BASE + path, body, mime, "utf-8", 200, "OK", "2026-12-11T00:00:00Z")


def assert_verified(entry, expected):
    assert award_tier_in_text(award_patterns(PROJECT), PROJECT.casefold(), entry.anchored_url,
                              entry.title, normalize_text(entry.quote), entry.evidence_text) == expected


def test_html_result_preserves_caption_heading_table_row_and_publication():
    found, = parse_award_document(fetched("/published", HTML.encode()))
    assert found.project == PROJECT
    assert (found.event, found.edition, found.track, found.tier, found.status) == (
        "中国国际大学生创新大赛", "2026", "高教主赛道", "金奖", "final"
    )
    assert found.anchor == "table=1&row=2"
    assert found.published_at == "2026-06-01"
    assert found.institution == "测试大学"
    assert found.people == ("测试人员",)
    assert_verified(found, "金奖")


def test_html_provisional_is_a_separate_row_and_cannot_verify_as_final():
    html = HTML.replace("获奖名单", "拟授奖名单")
    found, = parse_award_document(fetched("/preliminary", html.encode()))
    assert found.status == "provisional"
    assert_verified(found, "")


def test_ambiguous_announcement_does_not_invent_project_result():
    page = f"<html><title>{TITLE}</title><p>获得金奖的作品共六项</p></html>"
    assert parse_award_document(fetched("/totals", page.encode())) == []


def test_does_not_trust_result_table_on_unsupported_host():
    document = FetchedDocument("https://unrelated-news.com/results", HTML.encode(), "text/html",
                               "utf-8", 200, "OK", "2026-12-11T00:00:00Z")
    assert parse_award_document(document) == []


def test_xlsx_attachment_preserves_sheet_and_row():
    book = Workbook()
    sheet = book.active
    sheet.title = "获奖作品名单"
    sheet.append(("参赛项目", "获奖等次", "学校", "负责人"))
    sheet.append((PROJECT, "一等奖", "测试大学", "测试人员"))
    buffer = BytesIO()
    book.save(buffer)
    book.close()
    document = fetched("/attachment.xlsx", buffer.getvalue(), "application/octet-stream")
    entry, = parse_award_document(document, notice=fetched("/published", HTML.encode()))
    assert (entry.project, entry.tier) == (PROJECT, "一等奖")
    assert entry.anchor.endswith("&row=2") and entry.anchor.startswith("sheet=")
    assert entry.document.body == buffer.getvalue()
    assert_verified(entry, "一等奖")


def test_docx_document_heading_applies_to_only_its_rows():
    word = Document()
    word.add_paragraph("银奖")
    table = word.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "作品名称"
    table.cell(0, 1).text = "学校"
    table.cell(1, 0).text = PROJECT
    table.cell(1, 1).text = "测试大学"
    buffer = BytesIO()
    word.save(buffer)
    document = fetched("/download/1234", buffer.getvalue(), "application/octet-stream")
    result, = parse_award_document(document, notice=fetched("/published", HTML.encode()))
    assert result.anchor == "table=1&row=2"
    assert result.tier == "银奖"
    assert result.document.body == buffer.getvalue()
    assert_verified(result, "银奖")


def test_official_harvester_traverses_links_and_isolates_source_errors():
    links = '<html><title>赛事列表</title><a href="/published">全国决赛获奖名单</a></html>'

    def respond(request: httpx.Request) -> httpx.Response:
        pages = {"/list": links, "/published": HTML}
        body = pages.get(request.url.path)
        return httpx.Response(200, text=body, headers={"Content-Type": "text/html; charset=utf-8"}) if body else httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = discover_official_awards(
            PublicFetcher(client, 1), 5, source_urls=(BASE + "/invalid", BASE + "/list", BASE + "/published"),
        )
    assert [entry.project for entry in result.entries] == [PROJECT]
    assert any(item.stage == "fetch" and "503" in item.reason for item in result.diagnostics)
    assert any(item.stage == "parse" and item.count == 1 for item in result.diagnostics)


def test_attachment_limit_is_binary_and_single_host_only():
    declared_length = str(12 * 1024 * 1024)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "https://other.edu.cn/file.pdf"})
        mime = "text/html" if request.url.path == "/page" else "application/pdf"
        return httpx.Response(200, headers={"Content-Type": mime, "Content-Length": declared_length},
                              content=b"sample")

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        normal = PublicFetcher(client, 1)
        official = normal.with_official_attachment_limit(host="contest.example.edu.cn")
        assert official.get(BASE + "/file.pdf").body == b"sample"
        for current, path in ((normal, "/file.pdf"), (official, "/redirect"), (official, "/page")):
            with pytest.raises(FetchError, match="8 MiB"):
                current.get(BASE + path)


@pytest.mark.parametrize("ruled", [False, True])
def test_pdf_grid_preserves_multiline_name_and_official_cells(ruled):
    class Page:
        class mediabox:
            width = 842
            height = 595

        def extract_text(self, *, visitor_operand_before, visitor_text):
            matrix = [1, 0, 0, -1, 0, 595]
            clipped = ((41, 100, 34, 20), (75, 100, 150, 20), (225, 100, 90, 20),
                       (41, 120, 34, 50), (75, 120, 150, 50), (225, 120, 90, 50))
            lines = ((41, 100, 274, 1), (41, 120, 274, 1), (41, 170, 274, 1),
                     (75, 100, 1, 70), (225, 100, 1, 70))
            for rect in lines if ruled else clipped:
                visitor_operand_before(b"re", rect, matrix, None)
            for value, x, y in (
                ("序号", 50, 113), ("参赛项目", 130, 113), ("学校", 240, 113),
                ("1", 50, 144), ("融合低功耗滑轨", 80, 132), ("与视觉的巡检系统", 80, 152), ("测试大学", 233, 144),
            ):
                visitor_text(value, matrix, [1, 0, 0, 1, x, y], None, 10)
            return "原文"

    text, rows = pdf_grid_rows(Page())
    assert text == "原文"
    assert rows == [("序号", "参赛项目", "学校"), ("1", PROJECT, "测试大学")]


def test_pdf_joins_mixed_fonts_on_the_same_baseline_in_visual_order():
    assert wrapped_text([(5, 12, "基于"), (20, 11.9, "SLAM"), (40, 12, "视觉"),
                         (5, 1, "的项目")]) == "基于SLAM视觉的项目"

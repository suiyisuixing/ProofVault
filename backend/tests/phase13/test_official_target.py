from io import BytesIO
from threading import Event

import httpx
import pytest
from docx import Document
from openpyxl import Workbook

from app.award_evidence import anchored_official_award
from app.connectors.cn_sources import official_awards
from app.connectors.cn_sources.official_awards import discover_official_awards, parse_award_document
from app.fetching import FetchedDocument, PublicFetcher
from app.research.models import Observation, ResearchItem
from app.research.store import ResearchStore
from app.workspace.models import Entry, TrackingPatch
from app.workspace.store import WorkspaceStore


BASE = "https://contest.example.edu.cn"
PROJECT = "星桥——面向复杂环境的智能巡检"
TITLE = "中国国际大学生创新大赛（2026）高教主赛道获奖名单"
CAPTURED_AT = "2026-12-11T00:00:00Z"


def _document(path: str, body: bytes, content_type: str = "text/html") -> FetchedDocument:
    return FetchedDocument(BASE + path, body, content_type, "utf-8", 200, "OK", CAPTURED_AT)


def _attachment() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "获奖名单"
    sheet.append(("作品名称", "获奖等次", "学校"))
    for index in range(75):
        sheet.append((f"其他独立获奖项目{index:02d}", "金奖", "测试大学"))
    sheet.append((PROJECT + "二代", "金奖", "其他大学"))
    sheet.append((PROJECT, "一等奖", "测试大学"))
    with BytesIO() as stream:
        workbook.save(stream)
        body = stream.getvalue()
    workbook.close()
    return body


def test_targeted_award_scan_reaches_late_rows_without_using_result_slots_for_other_projects():
    notice = _document("/published", f"<title>{TITLE}</title>".encode())
    attachment = _document("/awards.xlsx", _attachment(), "application/octet-stream")

    unfiltered, = parse_award_document(attachment, notice=notice, limit=1)
    matched, = parse_award_document(
        attachment, notice=notice, limit=1, project_query="《星桥－ 面向复杂环境的智能巡检》",
    )
    assert unfiltered.project == "其他独立获奖项目00"
    assert (matched.project, matched.anchor, matched.tier, matched.status) == (
        PROJECT, "sheet=%E8%8E%B7%E5%A5%96%E5%90%8D%E5%8D%95&row=78", "一等奖", "final",
    )
    assert matched.document.body == attachment.body
    assert parse_award_document(attachment, notice=notice, project_query="星桥") == []
    assert parse_award_document(attachment, notice=notice, project_query="《》") == []


def test_targeted_default_registry_starts_static_attachments_before_dynamic_pages(monkeypatch):
    static = BASE + "/official-results"
    dynamic = tuple(f"https://tianchi.aliyun.com/competition/{i}" for i in range(13))
    started = Event()

    def find_source(_fetcher, url, _limit, _render, _project):
        if url == static:
            started.set()
        else:
            assert started.wait(2), "dynamic requests occupied the entire download pool"
        return official_awards.OfficialDiscovery()

    monkeypatch.setattr(official_awards, "DEFAULT_OFFICIAL_URLS", (*dynamic, static))
    monkeypatch.setattr(official_awards, "_discover_source", find_source)
    with httpx.Client() as client:
        discover_official_awards(PublicFetcher(client, 5), 1, project_query=PROJECT)
    assert started.is_set()


def test_targeted_official_discovery_retains_provisional_and_final_attachments():
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/announcements":
            return httpx.Response(
                200,
                text='<a href="/proposed">拟授奖名单</a><a href="/published">最终获奖名单</a>',
                headers={"Content-Type": "text/html; charset=utf-8"},
            )
        if request.url.path in {"/proposed", "/published"}:
            title = TITLE.replace("获奖名单", "拟授奖名单") if request.url.path == "/proposed" else TITLE
            return httpx.Response(
                200, text=f'<title>{title}</title><a href="{request.url.path}.xlsx">获奖附件</a>',
                headers={"Content-Type": "text/html; charset=utf-8"},
            )
        assert request.url.path in {"/proposed.xlsx", "/published.xlsx"}
        return httpx.Response(
            200, content=_attachment(),
            headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = discover_official_awards(
            PublicFetcher(client, 5), 2, source_urls=(BASE + "/announcements",), project_query=PROJECT,
        )

    assert [(entry.status, entry.project) for entry in result.entries] == [
        ("provisional", PROJECT), ("final", PROJECT),
    ]
    assert {entry.document.url for entry in result.entries} == {BASE + "/proposed.xlsx", BASE + "/published.xlsx"}


def test_word_merged_award_heading_preserves_physical_table_row():
    notice = _document("/published", f"<title>{TITLE}</title>".encode())
    word = Document()
    table = word.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "一等奖"
    for cell, value in zip(table.rows[1].cells, ("学校名称", "创业项目名称", "负责人")):
        cell.text = value
    for cell, value in zip(table.rows[2].cells, ("测试大学", PROJECT, "示范负责人")):
        cell.text = value
    with BytesIO() as stream:
        word.save(stream)
        attachment = _document("/list.docx", stream.getvalue(), "application/octet-stream")

    entry, = parse_award_document(attachment, notice=notice, project_query=PROJECT)
    assert (entry.project, entry.tier, entry.anchor, entry.status) == (PROJECT, "一等奖", "table=1&row=3", "final")
    assert anchored_official_award(entry.anchored_url, entry.title, entry.quote,
                                   entry.evidence_text, PROJECT.casefold()) == "一等奖"


@pytest.mark.parametrize("existing_copy", [False, True])
def test_legacy_provisional_rekey_keeps_observations_and_workspace_tracking(repository, existing_copy):
    research = ResearchStore(repository.db)
    workspace = WorkspaceStore(repository.db, repository.snapshots)
    legacy = ResearchItem(id="research-award-example", title=PROJECT, region="cn", status="provisional",
                          captured_at=CAPTURED_AT, tier="一等奖")
    observation = Observation(observed_at=CAPTURED_AT, evidence_sha256="a" * 64, stars=14)
    url = "https://github.com/example/project"
    research.put(legacy)
    research.observe(legacy.id, url, observation)
    tracked = workspace.patch(
        Entry(id=legacy.id, title=PROJECT, query=PROJECT),
        TrackingPatch(watching=True, interval_hours=24), repository.clock(),
    )

    provisional_key = "research-provisional-example"
    if existing_copy:
        research.put(legacy.model_copy(update={"id": provisional_key}))
        research.observe(provisional_key, url, observation)
    research.rekey_legacy_provisional(legacy.id, provisional_key)
    research.rekey_legacy_provisional(legacy.id, provisional_key)

    assert research.get(legacy.id) is None
    assert research.get(provisional_key) == legacy.model_copy(update={"id": provisional_key})
    assert research.observations(provisional_key, url) == [observation]
    assert workspace.get(legacy.id) == tracked

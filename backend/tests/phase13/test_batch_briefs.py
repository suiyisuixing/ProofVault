import base64
from hashlib import sha256
from io import BytesIO
from threading import Event
from time import monotonic, sleep

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.analytics.diligence_models import DiligenceReport, DiligenceSignal, RelatedEvidence
from app.fetching import FetchError
from app.main import create_app
from app.research.models import ResearchEvidence
from app.workspace import service
from app.workspace.batch_models import BatchImport
from app.workspace.list_import import decode, parse_rows


API = "/api/v1/workspace"
ACTIVE = "智能巡检软件"
STALLED = "机器学习分类器"
UNKNOWN = "自然语言处理助理"
OTHER = "低盐土壤调理材料"
STAMP = "2026-12-11T08:00:00.000001Z"
OFFICIAL = "https://awards.example.edu.cn/notice.pdf"
SECRET = "fixture-byok-credential-absolute-value"
INJECTION = '<script>alert("proofvault")</script>'


def xlsx_rows() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Winners"
    sheet.append(["项目名称", "学校", "获奖等级"])
    sheet.append([ACTIVE, "示范大学", "金奖"])
    sheet.append([OTHER, "农业学院", "二等奖"])
    with BytesIO() as stream:
        workbook.save(stream)
        raw = stream.getvalue()
    workbook.close()
    return raw


def pdf_rows() -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/PV"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }),
        }),
    })
    content = []
    for y, row in (
        (700, ("Project Name", "Team", "Award")),
        (675, ("Image AI", "Example University", "First Prize")),
        (650, ("Soil conditioner", "Example Farm", "Second Prize")),
    ):
        for x, width, label in zip((35, 215, 395), (180, 180, 180), row):
            content.append(f"q {x} {y} {width} 25 re W n BT /PV 10 Tf 1 0 0 1 {x + 7} {y + 8} Tm ({label}) Tj ET Q")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(content).encode("ascii"))
    page.replace_contents(stream)
    with BytesIO() as buffer:
        writer.write(buffer)
        return buffer.getvalue()


@pytest.mark.parametrize("filename, original, expected", [
    ("awards.csv", lambda: ("项目名称,学校,获奖等级\n"
                           f'{ACTIVE},"示范大学\n研发组",金奖\n{OTHER},农业学院,二等奖\n').encode("utf-8-sig"),
     [(ACTIVE, "software", "row=2"), (OTHER, "other", "row=4")]),
    ("awards.xlsx", xlsx_rows, [(ACTIVE, "software", "sheet=Winners&row=2"), (OTHER, "other", "sheet=Winners&row=3")]),
    ("awards.pdf", pdf_rows, [("Image AI", "software", "page=1&row=2"), ("Soil conditioner", "other", "page=1&row=3")]),
])
def test_award_list_decoders_keep_original_binary_and_exact_anchors(filename, original, expected):
    original = original()
    name, media, raw = decode(BatchImport(filename=filename, content=base64.b64encode(original).decode("ascii")))
    assert name == filename and raw == original
    rows = parse_rows(name, media, raw)
    assert [(row.title, row.software_track, row.anchor) for row in rows] == expected


def test_batch_routes_persist_summary_and_safe_html_after_offline_restart(monkeypatch):
    entered, release = Event(), Event()
    lookups = []
    raw_bytes = b"The public notice artifact and its printed award row"
    digest = sha256(raw_bytes).hexdigest()
    source_repo = "https://github.com/demo-team/prototype?api_key=not-public&line=3"

    def no_http(request):
        raise AssertionError(f"offline verification unexpectedly requested {request.url.host}")

    def checked(query, *, repository, settings, transport, institution):
        lookups.append((query, institution))
        entered.set()
        assert release.wait(3)
        if query == UNKNOWN:
            raise FetchError("expected fixture has no verified public evidence")
        assert repository.snapshots.save_blob(raw_bytes) == digest
        is_active = query == ACTIVE
        return DiligenceReport(
            key="active-fixture" if is_active else "stalled-fixture", kind="award",
            query=query, title=query, url=OFFICIAL, captured_at=STAMP, first_captured_at=STAMP,
            description=f"技术证据 {INJECTION} {SECRET}", award_status="confirmed",
            award_tier="一等奖", award_event="软件作品竞赛", award_institution=institution,
            award_date="2026-12-10", event_date="2026-12-10",
            latest_activity_at=STAMP if is_active else "2026-12-04T00:00:00Z",
            vitality="confirmed_post_award_active" if is_active else "pre_award_only_stalled",
            software_track="software", observed_repository=source_repo,
            related=[RelatedEvidence(title="参考仓库", url=source_repo, kind="repository", status="verified",
                                      reason="官方公告与团队互链", evidence_sha256=digest)],
            evidence=[ResearchEvidence(url=OFFICIAL, label="官方附件", kind="attachment",
                                       sha256=digest, mime_type="application/pdf", anchor="page=2&row=6",
                                       quote=f"原文摘录 {INJECTION}", fetched_at=STAMP)],
            signals=[DiligenceSignal(label="开发提交", value="已读回", detail="提交时间已核验", evidence=[digest])],
            questions=["维护者的后续发布计划未公开"],
        )

    monkeypatch.setattr(service, "run_due_diligence", checked)
    transport = httpx.MockTransport(no_http)
    text = f"{ACTIVE} | 示范大学 | 一等奖\n{OTHER} | 农业学院 | 金奖\n{STALLED} | 工程学院 | 二等奖\n{UNKNOWN} | 软件学院 | 三等奖"
    with TestClient(create_app(enable_scheduler=False, outbound_transport=transport)) as client:
        assert client.put("/api/v1/settings", json={"llmApiKey": SECRET}).status_code == 200
        try:
            response = client.post(f"{API}/batches", json={"text": text})
            assert response.status_code == 202, response.text
            batch = response.json()
            key = batch["id"]
            assert batch["processed"] == 0 and batch["totalToCheck"] == 3
            assert entered.wait(3)
            assert client.get(f"{API}/batches/{key}/brief").status_code == 409
        finally:
            release.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            batch = client.get(f"{API}/batches/{key}").json()
            if batch["status"] == "done":
                break
            sleep(.01)
        assert batch["status"] == "done" and batch["processed"] == 3
        assert sorted(lookups) == sorted([(ACTIVE, "示范大学"), (STALLED, "工程学院"), (UNKNOWN, "软件学院")])
        assert batch["totals"] == {"total": 4, "software": 3, "verifiedRepositories": 2,
                                  "postAwardActive": 1, "stalled": 1, "unresolved": 1}
        assert [row["anchor"] for row in batch["rows"]] == ["row=1", "row=2", "row=3", "row=4"]
        assert batch["rows"][1]["report"] is None and batch["rows"][3]["status"] == "insufficient_evidence"
        saved = client.patch(f"{API}/projects/active-fixture/tracking", json={"notes": "只在本机存放的独立私记"})
        assert saved.status_code == 200 and saved.json()["notes"] == "只在本机存放的独立私记"

    with TestClient(create_app(enable_scheduler=False, outbound_transport=transport)) as restarted:
        repeated = restarted.post(f"{API}/batches", json={"text": text})
        assert repeated.status_code == 202 and repeated.json() == batch
        assert len(lookups) == 3
        for path in (f"{API}/batches/{key}/brief", f"{API}/projects/active-fixture/brief"):
            exported = restarted.get(path)
            assert exported.status_code == 200, exported.text
            item = exported.json()
            html = item["content"]
            assert item["filename"].endswith(".html") and item["mimeType"] == "text/html"
            assert html.startswith("<!doctype html>") and "Content-Security-Policy" in html
            assert "确认赛后活跃" in html and "维护者的后续发布计划未公开" in html
            assert "获奖/发布日" in html and "首次捕获日" in html and "最新开发异动日" in html
            assert digest in html and "page=2&amp;row=6" in html and 'href="#' in html
            assert f'{OFFICIAL}#page=2&amp;row=6' in html
            assert "line=3" in html and "not-public" not in html
            assert SECRET not in html and "只在本机存放的独立私记" not in html
            assert "<script>" not in html and "&lt;script&gt;" in html
        assert restarted.get(f"/api/v1/research/snapshots/{digest}").content == raw_bytes
        assert restarted.get(f"/api/v1/research/snapshots/{batch['inputSha256']}").content == text.encode("utf-8")

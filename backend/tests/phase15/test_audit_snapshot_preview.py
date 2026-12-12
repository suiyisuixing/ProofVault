from hashlib import sha256
from io import BytesIO

from openpyxl import Workbook

from app.audit.snapshot_preview import PREVIEW_PAGE_SIZE
from app.workspace.example_data import example_reports


def test_preview_reads_the_frozen_example_without_outbound_requests(mock_client):
    proof = example_reports()[0].evidence[0]

    def forbid_outbound(request):
        raise AssertionError(f"unexpected outbound request: {request.url}")

    with mock_client(forbid_outbound) as client:
        response = client.get(f"/api/v1/research/snapshots/{proof.sha256}/preview",
                              params={"mimeType": proof.mime_type})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        payload = response.json()
        assert payload["sha256"] == proof.sha256
        assert proof.mime_type == "text/plain"
        assert payload["kind"] == "text"
        assert "原始响应 SHA-256" in payload["text"]
        assert "Project Blackbox" in payload["text"]
        assert "Grand Prize" in payload["text"]


def test_preview_removes_active_markup_and_preserves_raw_download(client, repository):
    body = b"<html><title>Public evidence</title><body><p>Prize</p><script>ACTIVECODE</script><iframe>EXTERNALFRAME</iframe><p>Details</p></body></html>"
    digest = repository.snapshots.save_blob(body)
    response = client.get(f"/api/v1/research/snapshots/{digest}/preview")
    assert response.json() == {"sha256": digest, "text": "Prize\nDetails", "kind": "html", "nextOffset": None}
    frozen = client.get(f"/api/v1/research/snapshots/{digest}")
    assert frozen.content == body
    assert sha256(frozen.content).hexdigest() == digest
    assert client.get(f"/api/v1/research/snapshots/{'1' * 64}/preview").status_code == 404


def test_xlsx_preview_retains_sheet_and_row_coordinate(client, repository):
    workbook = Workbook()
    active = workbook.active
    active.title = "正式结果"
    active.append(["团队", "奖项"])
    active.append(["例子", "一等奖"])
    frozen = BytesIO()
    workbook.save(frozen)
    digest = repository.snapshots.save_blob(frozen.getvalue())
    preview = client.get(f"/api/v1/research/snapshots/{digest}/preview").json()
    assert preview["kind"] == "xlsx"
    assert "工作表 正式结果 · 第 2 行    例子 | 一等奖" in preview["text"]


def test_snapshot_text_preview_can_read_past_first_page(client, repository):
    digest = repository.snapshots.save_blob(("a" * PREVIEW_PAGE_SIZE + "结尾").encode())
    route = f"/api/v1/research/snapshots/{digest}/preview"
    first = client.get(route).json()
    assert first["nextOffset"] == PREVIEW_PAGE_SIZE
    assert len(first["text"]) == PREVIEW_PAGE_SIZE
    following = client.get(route, params={"offset": first["nextOffset"]}).json()
    assert following["text"] == "结尾"
    assert following["nextOffset"] is None

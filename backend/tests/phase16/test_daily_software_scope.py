"""Offline checks that the daily reader and every export share one visibility rule."""

import base64
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app

INDEX = "/api/v1/archives/daily"
EXPORT = "/api/v1/export"
DAY = "2026-12-09"
OTHER_DAY = "2026-12-10"
VISIBLE_ONLY = {"softwareOnly": True}
HIDDEN = "https://www.example.cn/hidden-agriculture"
PAGES = {
    "https://www.example.edu/visible": ("智能巡检软件", "software"),
    "https://www.example.cn/review": ("灰盒观察站", "unknown"),
    HIDDEN: ("土壤调理材料", "other"),
}


@pytest.fixture
def daily_client():
    now = datetime(2026, 12, 9, 12, tzinfo=timezone(timedelta(hours=8)))

    def source(request):
        title, _ = PAGES[str(request.url)]
        return httpx.Response(200, html=(
            f'<meta name="citation_title" content="{title}"><article><h1>{title}</h1>'
            f'<p>{title} 项目记录了方法与实施流程，并给出了逐项可核验的公开资料。</p></article>'
        ))

    app = create_app(offline=True, outbound_transport=httpx.MockTransport(source), schedule_clock=lambda: now)
    with TestClient(app) as client:
        ids = {}
        for url, (_, track) in PAGES.items():
            response = client.post("/api/v1/projects/manual", json={"url": url, "section": "papers"})
            assert response.status_code == 200, response.text
            assert response.json()["softwareTrack"] == track
            ids[track] = response.json()["id"]
        now += timedelta(days=1)
        repeat = client.post("/api/v1/projects/manual", json={"url": HIDDEN, "section": "papers"})
        assert repeat.json()["id"] == ids["other"]
        yield client, ids


def test_daily_software_scope_counts_unknowns_and_keeps_unfiltered_archive(daily_client, data_dir):
    client, ids = daily_client
    original = client.get(f"{INDEX}/{DAY}").json()
    assert original["projectCount"] == 3 and HIDDEN in original["markdown"]
    path = data_dir / original["mdPath"]
    frozen = path.read_bytes()
    (day,) = client.get(INDEX, params=VISIBLE_ONLY).json()["items"]
    assert (day["date"], day["cnCount"], day["globalCount"], day["runCount"]) == (DAY, 1, 1, 2)
    detail = client.get(f"{INDEX}/{DAY}", params=VISIBLE_ONLY).json()
    assert day["projectIds"] == detail["projectIds"] == sorted([ids["software"], ids["unknown"]])
    assert day["projectCount"] == detail["projectCount"] == detail["runCount"] == 2
    assert {card["softwareTrack"] for card in detail["articles"]} == {"software", "unknown"}
    assert HIDDEN not in detail["markdown"] and "土壤调理材料" not in detail["markdown"]
    assert client.get(f"{INDEX}/{OTHER_DAY}", params=VISIBLE_ONLY).status_code == 404
    assert client.get(INDEX, params={**VISIBLE_ONLY, "section": "github"}).json()["items"] == []
    cn = client.get(f"{INDEX}/{DAY}", params={**VISIBLE_ONLY, "region": "cn", "sections": "papers"}).json()
    assert cn["projectIds"] == [ids["unknown"]]
    assert path.read_bytes() == frozen
    assert client.get(f"{INDEX}/{DAY}", params={"softwareOnly": False}).json() == original


def test_daily_software_exports_exclude_hidden_projects_sources_and_audit_records(daily_client):
    client, ids = daily_client
    request = {**VISIBLE_ONLY, "dates": [OTHER_DAY, DAY], "includeAuditTrail": True}
    for kind in ("markdown", "json", "csv", "zip"):
        result = client.post(EXPORT, json={**request, "format": kind})
        assert result.status_code == 200, result.text
        content = result.json()["content"]
        if kind == "zip":
            with ZipFile(BytesIO(base64.b64decode(content))) as archive:
                assert len(archive.namelist()) == 3
                assert not any(OTHER_DAY in name for name in archive.namelist())
                content = "\n".join(archive.read(name).decode("utf-8-sig") for name in archive.namelist())
        elif kind == "json":
            (chapter,) = json.loads(content)
            assert chapter["date"] == DAY
            assert {item["id"] for item in chapter["projects"]} == {ids["software"], ids["unknown"]}
            assert len(chapter["audit"]) == len(chapter["runs"]) == 2
        assert "智能巡检软件" in content and "灰盒观察站" in content
        assert HIDDEN not in content and "土壤调理材料" not in content and ids["other"] not in content


def test_daily_software_empty_selection_never_falls_back_to_full_export(daily_client):
    client, ids = daily_client
    for scope in ({"dates": [OTHER_DAY]}, {"projectIds": [ids["other"]]}, {"section": "github"}):
        for kind in ("markdown", "zip", "csv", "json"):
            response = client.post(EXPORT, json={**VISIBLE_ONLY, **scope, "format": kind})
            assert response.status_code == 422, response.text
            assert response.json() == {"detail": "当前筛选范围内没有可导出的项目"}
    legacy = client.post(EXPORT, json={"format": "markdown", "dates": [OTHER_DAY]}).json()
    assert HIDDEN in legacy["content"]


def test_day_returns_only_visible_watch_membership_without_notes_or_schedule_changes(daily_client):
    client, ids = daily_client
    day = f"{INDEX}/{DAY}"
    original = client.get(day).json()
    assert original["watchedProjectIds"] == []
    for track in ("software", "other"):
        path = "/api/v1/workspace/projects/" + ids[track] + "/tracking"
        before = client.patch(path, json={"notes": "PRIVATE_FIXTURE", "state": "review"}).json()
        after = client.patch(path, json={"watching": True}).json()
        assert after["watching"]
        for key in ("state", "notes", "notesRevision", "intervalHours", "watchPaused"):
            assert after.get(key) == before.get(key)
    filtered = client.get(day, params=VISIBLE_ONLY)
    assert filtered.json()["watchedProjectIds"] == [ids["software"]]
    assert "PRIVATE_FIXTURE" not in filtered.text
    all_items = client.get(day).json()
    assert set(all_items["watchedProjectIds"]) == {ids["software"], ids["other"]}
    assert original["markdown"] == all_items["markdown"]
    assert client.patch(path, json={"watching": False}).json()["watching"] is False
    assert client.get(day).json()["watchedProjectIds"] == [ids["software"]]

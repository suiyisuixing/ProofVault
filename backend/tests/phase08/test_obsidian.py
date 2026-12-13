from datetime import datetime
import os
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.obsidian.service import INDEX

API = "/api/v1"
NOTE_DAY = "2026-12-10"


def content(_):
    return httpx.Response(200, html="<title>原创项目现场验证</title><main>原创项目现场验证获一等奖。原始赛事文件给出了公开评测背景，准确率 94.2%，"
                                     "核验页面可直接查验，公开记录包含完整的项目说明。</main>")


def time_at(day):
    return datetime.fromisoformat(f"{day}T20:30:45").replace(tzinfo=ZoneInfo("Asia/Shanghai"))


def test_manual_ingest_syncs_frontmatter_and_incrementally_indexes_multiple_days(tmp_path):
    # Windows forbids double quotes in names but accepts apostrophes and #,
    # which still exercise special-character escaping in the Obsidian URI.
    folder = tmp_path / ("研究笔记 # 'Vault'" if os.name == "nt" else '研究笔记 "Vault"')
    folder.mkdir()
    now = [time_at(NOTE_DAY)]
    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(content), schedule_clock=lambda: now[0])
    with TestClient(app) as client:
        settings = client.put(f"{API}/settings", json={
            "obsidianEnabled": True, "obsidianVaultPath": str(folder), "obsidianSubfolder": "知识库/ProofVault",
            "outputLanguage": "original",
        })
        assert settings.status_code == 200, settings.text
        assert client.get(f"{API}/obsidian/status").json()["syncedFilesCount"] == 0
        manual = client.post(f"{API}/projects/manual", json={"url": "https://www.pku.edu.cn/paper-event/day-one"})
        assert manual.status_code == 200
        target = folder / "知识库" / "ProofVault"
        doc = target / "每日内容" / "2026-12" / f"{NOTE_DAY}.md"
        evidence = doc.read_text(encoding="utf-8")
        assert evidence.startswith("---\ngenerated_by: ProofVault\n")
        assert all(value in evidence for value in (
            f"date: {NOTE_DAY}", "region: cn", "language: original", 'sections: ["awards"]',
            "item_count: 1", "tags: [ProofVault]", "<details>",
        ))
        assert (target / "比赛获奖" / f"{NOTE_DAY}_比赛获奖.md").is_file()
        assert not (target / "论文迭代").exists()
        index = target / INDEX
        assert f"[[知识库/ProofVault/每日内容/2026-12/{NOTE_DAY}|每日内容]]" in index.read_text(encoding="utf-8")

        now[0] = time_at("2026-12-11")
        manual = client.post(f"{API}/projects/manual", json={"url": "https://www.pku.edu.cn/paper-event/day-two"})
        assert manual.status_code == 200
        result = client.post(f"{API}/obsidian/sync", json={"dates": ["2026-12-11"]}).json()
        assert result["ok"] and result["syncedFilesCount"] == 3
        assert parse_qs(urlsplit(result["obsidianUri"]).query)["path"] == [str(index)]
        index_text = index.read_text(encoding="utf-8")
        assert NOTE_DAY in index_text and "2026-12-11" in index_text
        status = client.get(f"{API}/obsidian/status").json()
        assert status["vaultExists"] and status["enabled"] and status["syncedFilesCount"] == 5
        assert status["lastSyncedAt"] == result["syncedAt"] == "2026-12-11 20:30:45"


@pytest.mark.parametrize("path", ["..", "../escape", "nested/../escape", "/Users/project", "a\\..\\b", "", "notes|evil"])
def test_obsidian_rejects_invalid_subfolders(tmp_path, path):
    with TestClient(create_app(enable_scheduler=False)) as client:
        assert client.put(f"{API}/settings", json={"obsidianSubfolder": path}).status_code == 422
        result = client.post(f"{API}/obsidian/sync", json={"vaultPath": str(tmp_path), "subfolder": path})
        assert result.status_code == 422


def test_obsidian_protects_unmanaged_notes_and_rejects_symlink_and_cross_origin(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    managed = vault / "ProofVault"
    managed.mkdir()
    user_index = managed / INDEX
    user_index.write_text("# Existing personal note")
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (vault / "escape").symlink_to(outside, target_is_directory=True)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:
            pytest.skip("creating a symlink needs Windows Developer Mode or a privilege")
        raise

    with TestClient(create_app(enable_scheduler=False)) as client:
        route = f"{API}/obsidian/sync"
        assert client.post(route, json={"vaultPath": str(vault / "missing")}).status_code == 422
        assert client.post(route, json={"vaultPath": str(vault), "dates": ["2026-02-30"]}).status_code == 422
        assert client.post(route, json={"vaultPath": str(vault), "subfolder": "escape"}).status_code == 422
        assert client.post(route, json={"vaultPath": str(vault)}).status_code == 422
        headers = {"Origin": "https://www.python.org"}
        assert client.get(f"{API}/obsidian/status", headers=headers).status_code == 403
        assert client.post(route, json={"vaultPath": str(vault)}, headers=headers).status_code == 403
        assert client.put(f"{API}/settings", json={"obsidianEnabled": True}, headers=headers).status_code == 403
        assert user_index.read_text() == "# Existing personal note"
        assert list(outside.iterdir()) == []


def test_explicit_sync_can_write_empty_index_without_editing_saved_preferences(tmp_path):
    with TestClient(create_app(enable_scheduler=False)) as client:
        result = client.post(f"{API}/obsidian/sync", json={"vaultPath": str(tmp_path), "dates": []})
        assert result.status_code == 200 and result.json()["syncedFilesCount"] == 1
        status = client.get(f"{API}/obsidian/status").json()
        assert status["vaultPath"] == "" and not status["enabled"]


@pytest.mark.parametrize("selected", [True, False])
def test_sync_reports_unwritable_source_archive_then_recovers(tmp_path, data_dir, monkeypatch, selected):
    from app.archives import service

    vault = tmp_path / "Vault"
    vault.mkdir()
    app = create_app(enable_scheduler=False, outbound_transport=httpx.MockTransport(content),
                     schedule_clock=lambda: time_at(NOTE_DAY))
    with TestClient(app) as client:
        payload = {"vaultPath": str(vault)}
        if selected:
            payload["dates"] = [NOTE_DAY]
        with monkeypatch.context() as overrides:
            def unavailable(*args):
                raise OSError("fixture disk unavailable")

            overrides.setattr(service, "write_text_atomically", unavailable)
            result = client.post(f"{API}/projects/manual", json={"url": "https://www.pku.edu.cn/project"})
            assert result.status_code == 200
            assert client.post(f"{API}/obsidian/sync", json=payload).status_code == 422
            assert not (vault / "ProofVault" / INDEX).exists()
        retry = client.post(f"{API}/obsidian/sync", json=payload)
        assert retry.status_code == 200 and retry.json()["syncedFilesCount"] == 3
        assert NOTE_DAY in (vault / "ProofVault" / INDEX).read_text()

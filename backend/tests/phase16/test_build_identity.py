import json

from fastapi.testclient import TestClient

from app import build_identity
from app.config import SettingsStore
from app.main import create_app
from app.schemas import SettingsPatch


def test_source_build_id_changes_for_a_dirty_input_but_ignores_local_settings(tmp_path):
    source = tmp_path / "backend" / "app" / "manual_ingest.py"
    source.parent.mkdir(parents=True)
    source.write_text("VALUE = 1\n")
    first_id = build_identity.current_build_id(tmp_path)
    assert build_identity.BUILD_ID_PATTERN.fullmatch(first_id)
    (tmp_path / "settings.json").write_text('{"privateConfig": "synthetic"}')
    assert build_identity.current_build_id(tmp_path) == first_id

    source.write_text("VALUE = 2\n")
    assert build_identity.current_build_id(tmp_path) != first_id


def test_bundle_records_same_version_different_artifacts_without_absolute_paths(tmp_path, monkeypatch):
    synthetic_head = "3" * 40
    first = build_identity.build_manifest(tmp_path, version="1.2.0", channel="stable", commit=synthetic_head)
    second = build_identity.build_manifest(tmp_path, version="1.2.0", channel="stable", commit=synthetic_head)
    assert first["sourceSha256"] == second["sourceSha256"]
    assert first["sourceCommit"] == second["sourceCommit"] == synthetic_head
    assert first["version"] == second["version"] == "1.2.0"
    assert first["buildId"] != second["buildId"]

    info = tmp_path / "_build_info.json"
    info.write_text(json.dumps(first))
    assert str(tmp_path) not in info.read_text()
    monkeypatch.setattr(build_identity, "BUNDLED_INFO", info)
    monkeypatch.setattr(build_identity.sys, "frozen", True, raising=False)
    assert build_identity.current_build_id() == first["buildId"]
    info.write_text(json.dumps({"buildId": str(tmp_path)}))
    assert build_identity.current_build_id() is None


def test_offline_runtime_keeps_legacy_settings_and_disables_background_work(data_dir):
    data_dir.mkdir()
    legacy_settings = {
        "llmModel": "historical-model",
        "llmBaseUrl": "https://example.com/api",
        "enableCnSources": False,
        "enableGlobalSources": False,
        "autoUpdateCheck": True,
        "autoUpdateDownload": True,
    }
    settings_path = data_dir / "settings.json"
    settings_path.write_text(json.dumps(legacy_settings))
    saved = settings_path.read_bytes()
    with TestClient(create_app(offline=True, seed_default_schedules=True)) as client:
        health = client.get("/api/v1/health").json()
        assert health["activeSchedulesCount"] == 0
        assert health["offline"] is True
        assert build_identity.BUILD_ID_PATTERN.fullmatch(health["buildId"])
        assert client.get("/api/v1/settings").json()["deepseekModel"] == "historical-model"
        assert client.app.state.scheduler.loop is None
    assert settings_path.read_bytes() == saved

    store = SettingsStore(data_dir)
    store.update(SettingsPatch(enable_cn_sources=False))
    migrated = store.read()
    assert migrated.deepseek_model == migrated.llm_model == "historical-model"
    saved = settings_path.read_bytes()
    store.update(SettingsPatch(enable_cn_sources=False))
    assert settings_path.read_bytes() == saved

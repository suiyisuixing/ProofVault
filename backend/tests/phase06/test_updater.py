import asyncio
import hashlib
import json
import plistlib
import os
import stat
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app
from app.updater.repo import DEFAULT_GITHUB_UPDATE_REPO
from app.version import parse_version

API = "/api/v1"
UPDATE = API + "/updater"
REPO = DEFAULT_GITHUB_UPDATE_REPO
CUSTOM_REPO = "octo/ProofVault"
TAG = "v1.0.1"
PKG = "ProofVault-1.0.1-Installer.pkg"
DMG = "ProofVault-1.0.1-macOS-arm64.dmg"
MANIFEST = "SHA256SUMS.txt"
PAYLOAD = b"ProofVault verified test payload\r\n" * 6000
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
TOKEN = "ghp_fixture-updater-private-0123456789"
ASSET_IDS = {PKG: 21, DMG: 22, MANIFEST: 23}


@pytest.fixture(autouse=True)
def legacy_installed_version(monkeypatch):
    # These fixtures model upgrades from 1.0.0 to a mocked 1.0.1.
    monkeypatch.setenv("PROOFVAULT_VERSION", "1.0.0")


def no_ai(request):
    pytest.fail("Updater must not access the configured model transport")


def app_with(outbound, **kwargs):
    return create_app(outbound_transport=httpx.MockTransport(outbound),
                      model_transport=httpx.MockTransport(no_ai), enable_scheduler=False, **kwargs)


def status(client):
    return client.get(f"{UPDATE}/status").json()


def wait_state(client, state):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        current = status(client)
        if current["state"] == state:
            return current
        if current["state"] == "error":
            pytest.fail(str(current))
        time.sleep(.02)
    pytest.fail(f"Updater state did not reach {state}: {status(client)}")


class Chunks(httpx.SyncByteStream):
    def __init__(self, data, pause=None):
        self.data = data
        self.pause = pause

    def __iter__(self):
        yield self.data[:65536]
        if self.pause:
            assert self.pause.wait(timeout=5)
        yield self.data[65536:]


class ReleaseServer:
    def __init__(self, *, names=(PKG, DMG, MANIFEST), asset_api=False, repo=REPO, tag=TAG):
        self.repo = repo
        self.tag = tag
        self.names = names
        self.asset_api = asset_api
        self.calls = []
        self.content = PAYLOAD
        self.redirect = ""
        self.manifest = f"# {len(PAYLOAD)} bytes\n{DIGEST}  {PKG}\n{DIGEST} *{DMG}\n"
        self.pause = None

    def release(self):
        rows = []
        for name in self.names:
            row = {"name": name,
                   "browser_download_url": f"https://github.com/{self.repo}/releases/download/{self.tag}/{name}",
                   "size": len(PAYLOAD) if name != MANIFEST else len(self.manifest)}
            if self.asset_api:
                row["url"] = f"https://api.github.com/repos/{self.repo}/releases/assets/{ASSET_IDS[name]}"
            rows.append(row)
        return {"tag_name": self.tag, "assets": rows, "body": "Release changelog",
                "published_at": "2026-12-09T10:15:00Z"}

    def __call__(self, request):
        self.calls.append(request)
        assert request.headers["accept-encoding"] == "gzip, identity"
        if request.url.path == f"/repos/{self.repo}/releases/latest":
            return httpx.Response(200, json=self.release())
        name = request.url.path.rsplit("/", 1)[-1]
        if self.asset_api and request.url.host == "api.github.com":
            name = next((key for key, value in ASSET_IDS.items() if name == str(value)), name)
        if name == MANIFEST:
            return httpx.Response(200, text=self.manifest)
        if self.redirect and request.url.host in {"github.com", "api.github.com"}:
            return httpx.Response(302, headers={"Location": self.redirect})
        return httpx.Response(200, stream=Chunks(self.content, self.pause),
                              headers={"Content-Length": str(len(self.content))})


def test_defaults_preserve_old_settings_and_normalize_repository(data_dir):
    data_dir.mkdir()
    old = data_dir / "settings.json"
    old.write_text(json.dumps({"requestTimeoutSec": 9}))
    network = ReleaseServer()
    with TestClient(app_with(network)) as client:
        initial = status(client)
        assert initial == {
            "currentVersion": "1.0.0", "latestVersion": "1.0.0", "releaseTag": "", "updateAvailable": False,
            "repo": DEFAULT_GITHUB_UPDATE_REPO, "autoUpdateCheck": False, "autoUpdateDownload": False,
            "state": "idle", "progress": 0,
            "downloadedBytes": 0, "totalBytes": 0, "assetName": "", "assetKind": "", "releaseUrl": "",
            "releaseNotes": "", "publishedAt": "", "lastCheckedAt": "", "downloadedPath": "",
            "sha256Verified": False, "canSelfReplace": False, "installMode": "pkg_installer",
            "message": "可检查 GitHub 最新版本", "error": "",
        }
        values = {"githubUpdateRepo": f"https://github.com/{CUSTOM_REPO}.git", "autoUpdateCheck": True,
                  "autoUpdateDownload": True}
        saved = client.put(f"{API}/settings", json=values).json()
        assert saved["githubUpdateRepo"] == CUSTOM_REPO and saved["requestTimeoutSec"] == 9
        assert saved["autoUpdateCheck"] and saved["autoUpdateDownload"]
        if os.name != "nt":
            assert stat.S_IMODE(old.stat().st_mode) == 0o600
    with TestClient(app_with(network)) as restarted:
        flags = status(restarted)
        assert flags["repo"] == CUSTOM_REPO and not flags["autoUpdateCheck"] and not flags["autoUpdateDownload"]
        saved = restarted.get(f"{API}/settings").json()
        assert saved["autoUpdateCheck"] and saved["autoUpdateDownload"]
        assert not network.calls


def test_check_uses_default_repository_without_body_and_preserves_explicit_clear():
    calls = []

    def release(request):
        calls.append(request)
        assert str(request.url) == "https://api.github.com/repos/suiyisuixing/ProofVault/releases/latest"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"tag_name": "v1.0.0", "assets": []})

    with TestClient(app_with(release)) as client:
        assert client.get(f"{API}/settings").json()["githubUpdateRepo"] == "suiyisuixing/ProofVault"
        checked = client.post(f"{UPDATE}/check")
        assert checked.status_code == 200 and checked.json()["state"] == "up_to_date"
        saved = client.put(f"{API}/settings", json={"githubUpdateRepo": ""})
        assert saved.status_code == 200 and saved.json()["githubUpdateRepo"] == ""
        assert status(client)["repo"] == ""

    with TestClient(app_with(release)) as restarted:
        response = restarted.post(f"{UPDATE}/check")
        assert response.status_code == 422
        assert response.json()["detail"] == "请先配置 GitHub 更新仓库（格式：owner/repo）"
        assert len(calls) == 1


@pytest.mark.parametrize("repo", [
    "https://github.example.org/octo/ProofVault", "http://github.com/octo/ProofVault",
    "https://who@github.com/octo/ProofVault", "https://github.com/octo/ProofVault?q=s",
    "https://github.com/octo/ProofVault#tag", "https://github.com/octo/%2e%2e", "../ProofVault",
    "octo/..", "octo/repo/subdir", "octo/a b",
])
def test_reject_invalid_repository_before_any_network(repo):
    network = ReleaseServer()
    with TestClient(app_with(network)) as client:
        assert client.put(f"{API}/settings", json={"githubUpdateRepo": repo}).status_code == 422
        assert client.post(f"{UPDATE}/check", json={"repo": repo}).status_code == 422
        assert not network.calls


@pytest.mark.parametrize("value", ["true", 1, None])
def test_update_switches_require_booleans(value):
    with TestClient(app_with(ReleaseServer())) as client:
        assert client.put(f"{API}/settings", json={"autoUpdateCheck": value}).status_code == 422
        assert client.put(f"{API}/settings", json={"autoUpdateDownload": value}).status_code == 422


def test_remote_browser_cannot_configure_or_install_updates():
    network = ReleaseServer()
    with TestClient(app_with(network)) as client:
        outside = {"Origin": "https://unsafe.invalid"}
        assert client.put(f"{API}/settings", json={"githubUpdateRepo": REPO}, headers=outside).status_code == 403
        for endpoint in ("check", "download", "install"):
            assert client.post(f"{UPDATE}/{endpoint}", headers=outside).status_code == 403
        assert client.post(f"{UPDATE}/check", headers={"Origin": "null"}).status_code == 403
        local = client.post(f"{UPDATE}/check", json={"repo": REPO}, headers={"Origin": "http://127.0.0.1:5178"})
        assert local.status_code == 200 and local.json()["state"] == "available"
        assert client.get(f"{API}/settings").json()["githubUpdateRepo"] == REPO


@pytest.mark.parametrize(("left", "right"), [
    ("v1.2.0", "1.1.99"), ("1.0.1", "1.0.1-rc.9"), ("1.0.1-rc.10", "1.0.1-rc.2"),
    ("1.0.1-alpha.beta", "1.0.1-alpha.7"), ("1.0.1-alpha.beta", "1.0.1-alpha"),
])
def test_semver_precedence(left, right):
    assert parse_version(left)[1] > parse_version(right)[1]
    assert parse_version("v1.0.1+new")[1] == parse_version("1.0.1+old")[1]


@pytest.mark.parametrize("invalid", ["1.0", "v0.01", "0.1-rc", "v1.01.0", "1.3.0-rc.01", "v1.1.0/../asset", "1.1.0-"])
def test_reject_non_semver(invalid):
    with pytest.raises(ValueError):
        parse_version(invalid)


def test_stable_short_tag_and_asset_names(monkeypatch):
    assert parse_version("v0.1") == parse_version("0.1") == ("0.1", parse_version("0.1.0")[1])
    monkeypatch.delenv("PROOFVAULT_VERSION")
    monkeypatch.delenv("PROOFVAULT_RELEASE_CHANNEL", raising=False)
    monkeypatch.delenv("PROOFVAULT_APP_BUNDLE", raising=False)
    package = "ProofVault-0.1-Installer.pkg"
    network = ReleaseServer(names=(package, MANIFEST), tag="v0.1")
    with TestClient(app_with(network)) as client:
        health = client.get(f"{API}/health").json()
        assert health["version"] == "0.1" and health.get("releaseChannel", "stable") == "stable"
        check = client.post(f"{UPDATE}/check").json()
        assert check["releaseTag"] == "v0.1" and check["state"] == "up_to_date"
        assert check["currentVersion"] == check["latestVersion"] == "0.1"
    monkeypatch.setenv("PROOFVAULT_VERSION", "0.1.0-rc.1")
    with TestClient(app_with(network)) as client:
        check = client.post(f"{UPDATE}/check").json()
        assert check["state"] == "available" and check["assetName"] == package


@pytest.mark.parametrize("version", ["1.0.0", "1.1.2", "1.2.3"])
def test_renumbered_release_cannot_roll_back_to_legacy_assets(monkeypatch, version):
    monkeypatch.setenv("PROOFVAULT_VERSION", "0.1")
    network = ReleaseServer(names=(f"ProofVault-{version}-Installer.pkg", MANIFEST), tag=f"v{version}")
    with TestClient(app_with(network)) as client:
        prefs = {"autoUpdateCheck": True, "autoUpdateDownload": True}
        assert client.put(f"{API}/settings", json=prefs).status_code == 200
        check = client.app.state.updater.check(automatic=True)
        assert not check.update_available and "历史版本" in check.message
        assert not check.asset_name and not check.release_tag
        assert client.post(f"{UPDATE}/download").status_code == 409
        assert client.post(f"{UPDATE}/install").status_code == 409
        assert all(call.url.path.endswith("/releases/latest") for call in network.calls)


@pytest.mark.parametrize("version", ["0.1.1", "1.2.4"])
def test_renumbered_release_accepts_future_updates(monkeypatch, version):
    monkeypatch.setenv("PROOFVAULT_VERSION", "0.1")
    package = f"ProofVault-{version}-Installer.pkg"
    with TestClient(app_with(ReleaseServer(names=(package, MANIFEST), tag=f"v{version}"))) as client:
        check = client.post(f"{UPDATE}/check").json()
        assert check["state"] == "available" and check["assetName"] == package


def test_local_trial_preserves_display_version_and_stored_preferences(tmp_path, monkeypatch):
    bundle = tmp_path / "ProofVault.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleShortVersionString": "0.1", "ProofVaultReleaseChannel": "trial",
    }))
    network = ReleaseServer()
    with TestClient(app_with(network)) as previous:
        preferences = {"githubUpdateRepo": REPO, "autoUpdateCheck": True, "autoUpdateDownload": True}
        assert previous.put(f"{API}/settings", json=preferences).status_code == 200
        settings_file = previous.app.state.settings_store.path
        saved = settings_file.read_bytes()
    monkeypatch.setenv("PROOFVAULT_VERSION", "1.1.4")
    with TestClient(app_with(network, app_bundle=bundle)) as client:
        health = client.get(f"{API}/health").json()
        assert health["version"] == "0.1" and health["releaseChannel"] == "trial"
        current = status(client)
        assert current["currentVersion"] == current["latestVersion"] == "0.1"
        assert current["releaseChannel"] == "trial" and not current["updateAvailable"]
        assert current["autoUpdateCheck"] and current["autoUpdateDownload"]
        assert "试用版 0.1" in current["message"] and not current["canSelfReplace"]
        updater = client.app.state.updater
        assert not updater.due(datetime.now(UTC))
        assert updater.check(automatic=True).state == "idle"
        for endpoint in ("check", "download", "install"):
            body = {"repo": "somewhere/else"} if endpoint == "check" else {}
            response = client.post(f"{UPDATE}/{endpoint}", json=body)
            assert response.status_code == 409 and response.json()["detail"] == current["message"]
        assert settings_file.read_bytes() == saved
        assert not network.calls


def test_running_version_from_info_plist_and_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("PROOFVAULT_VERSION", raising=False)
    bundle = tmp_path / "ProofVault.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.0.1"}))
    outgoing = ReleaseServer()
    app = app_with(outgoing, app_bundle=bundle)
    with TestClient(app) as client:
        assert client.get(f"{API}/health").json()["version"] == "1.0.1"
        assert client.get("/openapi.json").json()["info"]["version"] == "1.0.1"
        result = client.post(f"{UPDATE}/check", json={"repo": REPO}).json()
        assert result["state"] == "up_to_date" and result["currentVersion"] == "1.0.1"
        assert client.post(f"{UPDATE}/download").status_code == 409
    monkeypatch.setenv("PROOFVAULT_VERSION", "1.1.5")
    with TestClient(app_with(outgoing, app_bundle=bundle)) as client:
        assert status(client)["currentVersion"] == client.get(f"{API}/health").json()["version"] == "1.1.5"


def test_authenticated_private_asset_redirect_strips_token_and_streams(data_dir):
    network = ReleaseServer(asset_api=True)
    network.redirect = "https://objects.githubusercontent.com/sha/fixture"
    network.pause = Event()
    with TestClient(app_with(network)) as client:
        client.put(f"{API}/settings", json={"githubUpdateRepo": REPO, "githubToken": TOKEN,
                                           "deepseekApiKey": "sk-fixture-update-model"})
        try:
            assert client.post(f"{UPDATE}/download", json={}).status_code == 200
            until = time.monotonic() + 5
            while time.monotonic() < until:
                partial = status(client)
                if partial["downloadedBytes"] == 65536:
                    break
                assert partial["state"] != "error", partial
                time.sleep(.02)
            else:
                pytest.fail("download progress did not advance")
            assert 0 < partial["progress"] < 100 and partial["state"] == "downloading"
            assert client.post(f"{UPDATE}/download").json()["state"] == "downloading"
            assert not (data_dir / "updates" / TAG / PKG).exists()
        finally:
            network.pause.set()
        final = wait_state(client, "downloaded")
        assert Path(final["downloadedPath"]).read_bytes() == PAYLOAD
        assert final["sha256Verified"] and final["progress"] == 100 and final["assetKind"] == "pkg"
        assert final["totalBytes"] == final["downloadedBytes"] == len(PAYLOAD)
        assert not list((data_dir / "updates").rglob("*.part"))
        hosts = [req.url.host for req in network.calls]
        assert hosts == ["api.github.com", "api.github.com", "api.github.com", "objects.githubusercontent.com"]
        assert all(req.headers["authorization"] == f"Bearer {TOKEN}" for req in network.calls[:-1])
        assert "authorization" not in network.calls[-1].headers
        assert TOKEN not in json.dumps(final)


@pytest.mark.parametrize("location", [
    "https://github.com.evil.invalid/steal", "http://release-assets.githubusercontent.com/wrong",
    "https://github.com@external.invalid/no", "https://github.com:444/invalid",
])
def test_redirect_to_rejected_destination_never_sends_request(location, data_dir):
    network = ReleaseServer()
    network.redirect = location
    with TestClient(app_with(network)) as client:
        client.put(f"{API}/settings", json={"githubUpdateRepo": REPO, "githubToken": TOKEN})
        client.post(f"{UPDATE}/download")
        result = wait_state(client, "error")
        assert not result["sha256Verified"] and "白名单" in result["error"]
        assert len(network.calls) == 3
        assert all(req.url.host in {"api.github.com", "github.com"} for req in network.calls)
        assert not list((data_dir / "updates").rglob("*.part"))


@pytest.mark.parametrize("kind", ["mutated", "no-manifest", "missing-digest", "duplicate-digest"])
def test_installer_never_publishes_unverified_bytes(kind, data_dir):
    network = ReleaseServer(names=(PKG,) if kind == "no-manifest" else (PKG, MANIFEST))
    if kind == "mutated":
        network.content = b"!" + PAYLOAD[1:]
    elif kind == "missing-digest":
        network.manifest = f"{DIGEST}  other.pkg\n"
    elif kind == "duplicate-digest":
        network.manifest += f"\n{DIGEST}  {PKG}\n"
    with TestClient(app_with(network)) as client:
        client.put(f"{API}/settings", json={"githubUpdateRepo": REPO})
        response = client.post(f"{UPDATE}/download")
        assert response.status_code == (409 if kind == "no-manifest" else 200)
        failed = wait_state(client, "error")
        assert ("SHA-256" if kind == "mutated" else "SHA256SUMS.txt") in failed["error"]
        assert failed["downloadedPath"] == "" and not failed["sha256Verified"]
        assert not (data_dir / "updates" / TAG / PKG).exists()
        assert not list((data_dir / "updates").rglob("*.part"))
        assert client.post(f"{UPDATE}/install").status_code == 409


def test_cached_verified_file_survives_restart_and_install_rechecks(monkeypatch, data_dir):
    from app.updater import install

    commands = []
    # Exercise the macOS installer boundary without changing the test process's platform.
    monkeypatch.setattr(install, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(install, "checked_command", lambda args, *_, **__: commands.append(args))
    network = ReleaseServer()
    with TestClient(app_with(network)) as client:
        client.post(f"{UPDATE}/check", json={"repo": REPO})
        client.post(f"{UPDATE}/download")
        original = wait_state(client, "downloaded")
        count = len(network.calls)
        assert client.post(f"{UPDATE}/download").json()["state"] == "downloaded"
        assert len(network.calls) == count
    with TestClient(app_with(network)) as client:
        cached = client.post(f"{UPDATE}/check", json={}).json()
        assert cached["state"] == "downloaded" and cached["sha256Verified"]
        assert len(network.calls) == count + 2
        assert cached["downloadedPath"] == original["downloadedPath"]
        response = client.post(f"{UPDATE}/install")
        assert response.status_code == 200
        result = response.json()
        assert result["mode"] == "pkg_installer" and result["ok"] and not result["shouldQuitApp"]
        assert commands == [["/usr/bin/open", Path(cached["downloadedPath"])]]
        Path(cached["downloadedPath"]).write_bytes(b"not the release")
        rejected = client.post(f"{UPDATE}/install")
        assert rejected.status_code == 409 and "二次复核" in rejected.json()["detail"]
        assert len(commands) == 1


def test_automatic_start_and_six_hours_download_without_models():
    now = [datetime(2026, 12, 9, 9, tzinfo=UTC)]
    network = ReleaseServer()
    app = app_with(network, schedule_clock=lambda: now[0])
    with TestClient(app) as client:
        scheduler = app.state.scheduler

        async def tick():
            await scheduler.tick()
            assert not network.calls
            client.put(f"{API}/settings", json={"githubUpdateRepo": REPO, "autoUpdateCheck": True,
                                               "autoUpdateDownload": True, "googleApiKey": "fixture"})
            await scheduler.tick()
            await scheduler.checking_update
            wait_state(client, "downloaded")
            count = len(network.calls)
            assert count == 3
            now[0] += timedelta(hours=5, minutes=59, seconds=59)
            await scheduler.tick()
            assert len(network.calls) == count
            now[0] += timedelta(seconds=1)
            await scheduler.tick()
            await scheduler.checking_update
            assert len(network.calls) == count + 2
            client.put(f"{API}/settings", json={"autoUpdateCheck": False})
            now[0] += timedelta(hours=7)
            await scheduler.tick()
            assert len(network.calls) == count + 2
        asyncio.run(tick())


@pytest.mark.parametrize("asset", [DMG, PKG])
def test_forks_require_manual_download_and_never_start_an_installer(data_dir, monkeypatch, asset):
    from app.updater.install import NativeInstaller

    monkeypatch.setattr(NativeInstaller, "can_replace", property(lambda _: True))
    monkeypatch.setattr(NativeInstaller, "install", lambda *_: pytest.fail("unofficial installer launched"))
    network = ReleaseServer(repo=CUSTOM_REPO, names=(asset, MANIFEST))
    with TestClient(app_with(network)) as client:
        prefs = {"githubUpdateRepo": CUSTOM_REPO, "autoUpdateCheck": True, "autoUpdateDownload": True}
        assert client.put(f"{API}/settings", json=prefs).status_code == 200
        updater = client.app.state.updater
        assert not updater.due(datetime.now(UTC))
        current = updater.check(automatic=True)
        assert not current.can_self_replace and not current.auto_update_check and not current.auto_update_download
        assert not network.calls
        checked = client.post(f"{UPDATE}/check").json()
        assert checked["state"] == "available" and "非官方" in checked["message"]
        assert not checked["canSelfReplace"] and checked["installMode"] != "self_replace"
        assert len(network.calls) == 1
        assert client.post(f"{UPDATE}/download").status_code == 200
        result = wait_state(client, "downloaded")
        assert result["sha256Verified"] and not result["canSelfReplace"]
        assert Path(result["downloadedPath"]).read_bytes() == PAYLOAD
        assert not (data_dir / "updates" / TAG / asset).exists()
        rejected = client.post(f"{UPDATE}/install")
        assert rejected.status_code == 409 and "非官方" in rejected.json()["detail"]
        network.repo = REPO
        checked = client.post(f"{UPDATE}/check", json={"repo": REPO}).json()
        assert checked["state"] == "downloading" and checked["canSelfReplace"]
        trusted = wait_state(client, "downloaded")
        assert Path(trusted["downloadedPath"]) == data_dir / "updates" / TAG / asset


def test_repository_change_during_final_hash_cancels_launch(monkeypatch):
    from app.schemas import SettingsPatch
    from app.updater import service

    network = ReleaseServer()
    with TestClient(app_with(network)) as client:
        assert client.post(f"{UPDATE}/download").status_code == 200
        wait_state(client, "downloaded")
        updater = client.app.state.updater
        real_match = service.matches_checksum

        def change_repo(*args):
            valid = real_match(*args)
            updater.settings.update(SettingsPatch(github_update_repo=CUSTOM_REPO))
            return valid

        monkeypatch.setattr(service, "matches_checksum", change_repo)
        monkeypatch.setattr(updater.native, "install", lambda *_: pytest.fail("stale plan launched"))
        response = client.post(f"{UPDATE}/install")
        assert response.status_code == 409 and "来源已变化" in response.json()["detail"]
        assert status(client)["state"] == "idle"
        assert updater.plan is None and not updater.digest

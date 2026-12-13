import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from authorized_client import AuthorizedClient as TestClient

from app.updater import install as native
from app.updater.install import BUNDLE_ID, HELPER, NativeInstaller
from app.updater.models import UpdateError
from test_updater import DMG, REPO, UPDATE, ReleaseServer, app_with, wait_state

DESKTOP = Path(__file__).resolve().parents[3] / "desktop"
pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="requires macOS")


def bundle(path, version, *, bundle_id=BUNDLE_ID, with_helper=False):
    contents = path / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    shutil.copy("/usr/bin/true", contents / "MacOS/ProofVault")
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": bundle_id,
        "CFBundleExecutable": "ProofVault",
        "CFBundleName": "ProofVault fixture",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
    }))
    if with_helper:
        (path / HELPER).parent.mkdir()
        shutil.copy("/usr/bin/true", path / HELPER)
    subprocess.run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", path],
                   check=True, capture_output=True, timeout=15)
    return path


def test_checked_dmg_flows_to_self_replace_route(tmp_path, monkeypatch):
    installed = bundle(tmp_path / "ProofVault.app", "1.0.0", with_helper=True)
    launches = []

    def prepare(self, target, asset, version):
        launches.append((target, asset, version))
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr(NativeInstaller, "prepare_replacement", prepare)
    network = ReleaseServer()
    with TestClient(app_with(network, app_bundle=installed)) as client:
        checked = client.post(f"{UPDATE}/check", json={"repo": REPO}).json()
        assert checked["assetKind"] == "dmg" and checked["canSelfReplace"]
        assert checked["currentVersion"] == "1.0.0" and checked["installMode"] == "self_replace"
        client.post(f"{UPDATE}/download")
        ready = wait_state(client, "downloaded")
        result = client.post(f"{UPDATE}/install").json()
        assert result["shouldQuitApp"] and result["mode"] == "self_replace"
        assert result["targetPath"] == str(installed)
        assert launches == [(installed, Path(ready["downloadedPath"]), "1.0.1")]
        assert Path(ready["downloadedPath"]).name == DMG
        assert client.get(f"{UPDATE}/status").json()["state"] == "installing"


def test_real_read_only_image_stage_and_codesign_before_detached_worker(tmp_path, monkeypatch):
    installed = bundle(tmp_path / "ProofVault.app", "1.0.0", with_helper=True)
    payload = tmp_path / "payload"
    bundle(payload / "ProofVault.app", "1.0.1", with_helper=True)
    image = tmp_path / "update.dmg"
    subprocess.run(["/usr/bin/hdiutil", "create", "-srcfolder", payload, "-volname", "ProofVault test",
                    "-format", "UDZO", image], check=True, capture_output=True, timeout=30)
    launches = []

    # Keep the real subprocess runner for hdiutil, ditto and codesign.
    actual_process = subprocess.Popen

    def capture_worker(args, **options):
        if Path(args[0]).name == "proofvault-update":
            launches.append((args, options))
            return SimpleNamespace(poll=lambda: None)
        return actual_process(args, **options)

    monkeypatch.setattr(native.subprocess, "Popen", capture_worker)
    owner = 24680
    installer = NativeInstaller(installed, owner, tmp_path)
    result, worker = installer.install(image, "1.0.1")
    assert result.should_quit_app and worker
    (args, options), = launches
    helper, target, backup_slot, parent, *_ = args
    assert target == installed and parent == str(owner)
    assert options["start_new_session"] and options["cwd"] == helper.parent
    assert backup_slot.is_dir() and not (helper.parent / "mounted").exists()
    assert native.bundle_identifier(backup_slot) == BUNDLE_ID
    assert native.app_bundle_version(backup_slot) == "1.0.1"
    assert native.app_bundle_version(installed) == "1.0.0"


@pytest.mark.parametrize("damage", ["bad-signature", "wrong-bundle", "wrong-version"])
def test_stage_rejects_invalid_app_without_touching_installed_app(tmp_path, monkeypatch, damage):
    installed = bundle(tmp_path / "ProofVault.app", "1.0.0", with_helper=True)
    invalid = bundle(tmp_path / "payload" / "ProofVault.app",
                     "1.0.2" if damage == "wrong-version" else "1.0.1",
                     bundle_id="test.unrelated.app" if damage == "wrong-bundle" else BUNDLE_ID)
    if damage == "bad-signature":
        (invalid / "Contents" / "MacOS" / "ProofVault").write_bytes(b"changed after signing")

    def extract(_, destination):
        shutil.copytree(invalid, destination)

    monkeypatch.setattr(NativeInstaller, "extract", staticmethod(extract))
    installer = NativeInstaller(installed, None, tmp_path)
    with pytest.raises(UpdateError, match="签名校验|标识或版本"):
        installer.install(tmp_path / "update.dmg", "1.0.1")
    assert native.app_bundle_version(installed) == "1.0.0"
    assert list(tmp_path.glob(".proofvault-update-*")) == []


@pytest.mark.parametrize("identity, assessed, cleared, error", [
    ("ad-hoc", False, False, ""),
    ("different", True, False, "开发团队"),
    ("same", False, False, "Gatekeeper"),
    ("same", True, True, ""),
])
def test_quarantine_requires_matching_developer_and_gatekeeper(
    tmp_path, monkeypatch, identity, assessed, cleared, error,
):
    current = bundle(tmp_path / "current" / "ProofVault.app", "1.0.0")
    candidate = bundle(tmp_path / "candidate" / "ProofVault.app", "1.0.1")
    attribute = ["/usr/bin/xattr", "-p", native.QUARANTINE, candidate]
    subprocess.run(["/usr/bin/xattr", "-w", native.QUARANTINE, "0081;00000000;ProofVault Test;", candidate], check=True)
    actual_command = native.checked_command

    def identity_for(path):
        if identity == "ad-hoc":
            return ""
        return "OTHERTEAM" if identity == "different" and path == candidate else "SIGNEDTEAM"

    def assess(args, message, *, timeout=60):
        if args[0] == "/usr/sbin/spctl":
            if not assessed:
                raise UpdateError(message)
            return subprocess.CompletedProcess(args, 0)
        return actual_command(args, message, timeout=timeout)

    monkeypatch.setattr(native, "team_identifier", identity_for)
    monkeypatch.setattr(native, "checked_command", assess)
    if error:
        with pytest.raises(UpdateError, match=error):
            native.verify_bundle(candidate, current, "1.0.1")
    else:
        native.verify_bundle(candidate, current, "1.0.1")
    assert (subprocess.run(attribute, capture_output=True).returncode != 0) is cleared


def test_native_atomic_exchange_and_rollback_on_restart_error(tmp_path):
    source = tmp_path / "TestSwap.swift"
    source.write_text("""
import Foundation

enum Trial: Error { case unableToRestart }

@main
struct TestSwap {
    static func main() throws {
        let args = CommandLine.arguments
        let target = URL(fileURLWithPath: args[1])
        let slot = URL(fileURLWithPath: args[2])
        do {
            try replaceBundle(at: target, using: slot) {
                precondition(try! String(contentsOf: target.appendingPathComponent("version"), encoding: .utf8) == "new")
                precondition(try! String(contentsOf: slot.appendingPathComponent("version"), encoding: .utf8) == "old")
                if args[3] == "rollback" { throw Trial.unableToRestart }
            }
        } catch ReplacementFailure.restartFailed {
            precondition(args[3] == "rollback")
        }
    }
}
""", encoding="utf-8")
    executable = tmp_path / "check-native-swap"
    subprocess.run(
        ["/usr/bin/swiftc", "-O", "-parse-as-library", "-module-cache-path", tmp_path / "swift-modules",
         DESKTOP / "AppReplacement.swift", source, "-o", executable],
        check=True, capture_output=False, timeout=90,
    )
    for operation in ("success", "rollback"):
        folder = tmp_path / operation
        target = folder / "ProofVault.app"
        old = folder / ".ProofVault.app.backup"
        for path, content in ((target, "old"), (old, "new")):
            path.mkdir(parents=True)
            (path / "version").write_text(content)
        subprocess.run([executable, target, old, operation], check=True, timeout=10)
        expected = ("new", "old") if operation == "success" else ("old", "new")
        assert ((target / "version").read_text(), (old / "version").read_text()) == expected

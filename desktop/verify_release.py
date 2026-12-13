"""Validate the current release without installing it or touching the user's library."""

import base64
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import plistlib
import re
from shutil import copyfile
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import ProxyHandler, Request, build_opener
from xml.etree import ElementTree
from zipfile import ZipFile

from ds_store import DSStore

PROJECT = Path(__file__).resolve().parents[1]
VERSION = os.environ.get("PROOFVAULT_VERSION") or "0.1"
CHANNEL = os.environ.get("PROOFVAULT_RELEASE_CHANNEL") or "stable"
TRIAL = CHANNEL == "trial"
assert CHANNEL == "stable" or (TRIAL and VERSION == "0.1")
APP_ONLY = os.environ.get("PROOFVAULT_BUILD_APP_ONLY") == "1"
DEFAULT_RELEASE = PROJECT / "release"
if TRIAL:
    DEFAULT_RELEASE = DEFAULT_RELEASE / "本地试用版-0.1"
RELEASE = Path(os.environ.get("PROOFVAULT_RELEASE_DIR") or DEFAULT_RELEASE).resolve()
ASSETS = PROJECT / "assets"
TEMPLATE_INFO = plistlib.loads((PROJECT / "desktop/Info.plist").read_bytes())
TEMPLATE_VERSION = TEMPLATE_INFO["CFBundleShortVersionString"]
BUILD_NUMBER = TEMPLATE_INFO["CFBundleVersion"]
APP = "ProofVault.app"
PKG = f"ProofVault-{VERSION}-Installer.pkg"
DMG = f"ProofVault-{VERSION}-macOS-arm64.dmg"
MAIN = Path("Contents/MacOS/ProofVault")
ENGINE = Path("Contents/Resources/engine/proofvault-engine")
UPDATER = Path("Contents/Helpers/proofvault-update")
WEB = Path("Contents/Resources/web")


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("src"):
            self.files.append(("javascript", attrs["src"]))
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.files.append(("text/css", attrs["href"]))


def verify_signature(app):
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", app],
        check=True,
    )


def isolated_environment(directory):
    home = directory / "home"
    temporary = directory / "tmp"
    data = directory / "data"
    home.mkdir()
    temporary.mkdir()
    data.mkdir(mode=0o700)
    # The relocatable-package test verifies offline behavior using an initially empty library.
    (data / "settings.json").write_text('{"researchFeedUrls":[]}', encoding="utf-8")
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "TZ": "Asia/Shanghai",
        "PROOFVAULT_DATA_DIR": str(data),
        "PROOFVAULT_WECHAT_EXPORTER_URL": "",
    }


def verify_build_record(app):
    manifest = RELEASE / "BUILD_INFO.json"
    if not manifest.is_file() and not APP_ONLY:
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    build_id = data["buildId"]
    assert re.fullmatch(r"bundle-[0-9a-f]{64}", build_id)
    assert build_id == info["ProofVaultBuildID"]
    assert data["version"] == info["CFBundleShortVersionString"] == VERSION
    assert data["channel"] == info["ProofVaultReleaseChannel"] == CHANNEL
    assert info["CFBundleVersion"] == BUILD_NUMBER
    assert re.fullmatch(r"[0-9a-f]{64}", data["sourceSha256"])
    contents = app / "Contents"
    assets = sorted((app / WEB).rglob("*"))
    artifacts = (app / MAIN, app / ENGINE, app / UPDATER, contents / "Info.plist", *assets)
    computed = {
        path.relative_to(contents).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in artifacts if path.is_file()
    }
    assert data["artifactsSha256"] == computed
    return build_id


def verify_relocation(work):
    app = work / APP
    subprocess.run(["/usr/bin/ditto", RELEASE / APP, app], check=True)
    verify_signature(app)
    build_id = verify_build_record(app)
    environment = isolated_environment(work)
    if APP_ONLY:
        environment["PROOFVAULT_OFFLINE"] = "1"
        settings = Path(environment["PROOFVAULT_DATA_DIR"]) / "settings.json"
        settings.write_text(json.dumps({
            "llmModel": "historical-model", "enableCnSources": False, "enableGlobalSources": False,
            "researchFeedUrls": [], "obsidianEnabled": False, "autoUpdateCheck": False,
        }), encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}/"
    opener = build_opener(ProxyHandler({}))
    log = work / "relocated-engine.log"

    environment["PROOFVAULT_UI_TICKET"] = secrets.token_hex(32)
    session_headers = {}

    def request(path, payload=None, status=200):
        data = json.dumps(payload).encode() if payload is not None else None
        message = Request(urljoin(base, path), data=data, headers={"Content-Type": "application/json", **session_headers})
        with opener.open(message, timeout=2) as result:
            assert result.status == status, path
            return result.headers.get_content_type(), result.read()

    started = time.monotonic()
    with log.open("wb") as output, subprocess.Popen(
        [app / ENGINE, "--port", str(port), "--web-dir", app / WEB, "--parent-pid", str(os.getpid()),
         "--app-bundle", app],
        cwd=work, env=environment, stdout=output, stderr=subprocess.STDOUT,
    ) as engine:
        try:
            while time.monotonic() - started < 15 and engine.poll() is None:
                try:
                    content_type, body = request("/api/v1/health")
                    break
                except (URLError, TimeoutError):
                    time.sleep(0.05)
            else:
                raise AssertionError(f"Relocated engine failed to start:\n{log.read_text()}")
            assert content_type == "application/json"
            health = json.loads(body)
            assert (health["status"], health["version"], health["activeSchedulesCount"]) == (
                "ok", VERSION, 0 if APP_ONLY else 1,
            )
            if build_id:
                assert health["buildId"] == build_id
            if TRIAL:
                assert health["releaseChannel"] == "trial"
            assert health["dbProjectsCount"] == 0 and not health["llmConfigured"]
            print(f"Relocated engine /api/v1/health HTTP 200 in {time.monotonic() - started:.3f}s: {health}")

            session_headers["X-ProofVault-Ticket"] = environment["PROOFVAULT_UI_TICKET"]
            _, grant = request("/api/v1/session", {})
            session_headers = {"X-ProofVault-Session": json.loads(grant)["token"]}
            content_type, page = request("/")
            assert content_type == "text/html" and page == (app / WEB / "index.html").read_bytes()
            assets = EntryAssets()
            assets.feed(page.decode("utf-8"))
            assert {kind for kind, _ in assets.files} == {"javascript", "text/css"}
            for kind, url in assets.files:
                content_type, body = request(url)
                assert kind in content_type and body == (app / WEB / url).read_bytes()
                print(f"HTTP 200 {url} ({content_type}, {len(body)} bytes)")
            try:
                request("/api/v1/__relocation_probe__")
            except HTTPError as error:
                with error:
                    assert error.code == 404 and error.headers.get_content_type() == "application/json"
                    assert json.load(error) == {"detail": "Not Found"}
            else:
                raise AssertionError("Unknown API was not a JSON 404")

            if APP_ONLY:
                verify_candidate_routes(work, request)
                return
            _, schedules_body = request("/api/v1/schedules")
            rules = json.loads(schedules_body)["items"]
            assert {(r["id"], r["cronExpr"], r["enabled"]) for r in rules} == {
                ("sched_daily_global", "30 8 * * *", True),
                ("sched_daily_cn", "0 20 * * *", False),
            }
            assert (Path(environment["PROOFVAULT_DATA_DIR"]) / "proofvault.db").is_file()
            ca = app / ENGINE.parent / "_internal/certifi/cacert.pem"
            assert b"-----BEGIN CERTIFICATE-----" in ca.read_bytes()
            print("HTTP 200 /, HTTP 404 unknown API (JSON), production schedules and bundled CA verified")
            for rule in rules:
                print(f'{rule["id"]}: {rule["cronExpr"]}, enabled={rule["enabled"]}')
            verify_phase_05(work, request)
            verify_phase_06(request)
            verify_phase_08(work, request)
            verify_phase_10(request)
            verify_phase_12(request)
            verify_phase_13(request)
        finally:
            if engine.poll() is None:
                engine.terminate()
                try:
                    engine.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    engine.kill()
                    raise


def verify_candidate_routes(work, request):
    _, settings = request("/api/v1/settings")
    assert json.loads(settings)["deepseekModel"] == "historical-model"
    _, body = request("/api/v1/workspace/examples")
    case = json.loads(body)["items"][0]
    assert case["evidence"]
    _, example_body = request(f"/api/v1/workspace/projects/{case['key']}/brief")
    _, batch_body = request("/api/v1/workspace/batches", {
        "text": "ProofVault\nClassNote\n校园二手交易小程序\n开源代码审查工具",
    }, status=202)
    key = json.loads(batch_body)["id"]
    endpoint = f"/api/v1/workspace/batches/{key}"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        _, poll = request(endpoint)
        if json.loads(poll)["status"] == "done":
            break
        time.sleep(0.05)
    else:
        raise AssertionError("候选版未完成名单核验")
    _, list_body = request(f"{endpoint}/brief")
    for name, body in (("example", example_body), ("batch", list_body)):
        brief = json.loads(body)
        assert brief["mimeType"] == "text/html"
        content = brief["content"]
        parser = EntryAssets()
        parser.feed(content)
        assert not parser.files and "<script" not in content
        path = work / f"{name}-brief.html"
        path.write_text(content, encoding="utf-8")
        assert path.read_text(encoding="utf-8") == content
    print("Candidate verified: legacy settings, examples, batch polling and standalone HTML exports")


def verify_phase_05(work, request):
    _, archives = request("/api/v1/archives/daily")
    archive_index = json.loads(archives)
    assert Path(archive_index["archiveDir"]) == work / "data" / "daily_archives"
    assert archive_index["items"] == []
    _, runs = request("/api/v1/audit/runs")
    assert json.loads(runs) == {"items": []}
    for board, source in (("total_stars", "live"), ("star_growth", "tracked")):
        _, data = request(f"/api/v1/github/leaderboard?board={board}&source={source}")
        result = json.loads(data)
        assert (result["board"], result["source"]) == (board, source)
        assert result["autoRefreshMinutes"] == result["aiTokensUsed"] == 0
        assert result["items"] == []
    day = "2026-12-09"
    _, data = request("/api/v1/export", {"dates": [day], "format": "zip"})
    export = json.loads(data)
    assert export["mimeType"] == "application/zip" and export["encoding"] == "base64"
    assert export["filename"].endswith(".zip")
    saved = verify_native_zip(work, data)
    assert saved.read_bytes() == base64.b64decode(export["content"], validate=True)
    with ZipFile(saved) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == [
            f"{day}_ProofVault_情报归档.md", f"{day}_爬取与AI审计证据.json", "summary.csv",
        ]
        assert archive.read("summary.csv").startswith(b"\xef\xbb\xbf")
    print("Phase 05 relocated archive, audit and zero-token leaderboard routes verified")
    print("Relocated ZIP export decoded and atomically written by the native save implementation")


def verify_native_zip(work, payload):
    source = work / "CheckSave.swift"
    source.write_text("""
import Foundation

@main
struct CheckSave {
    static func main() throws {
        let args = CommandLine.arguments
        let value = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as! [String: String]
        let export = ExportFile(filename: value["filename"]!, content: value["content"]!, encoding: value["encoding"]!)!
        precondition(export.fileExtension == "zip")
        precondition(ExportFile(filename: "invalid.zip", content: "%%%", encoding: "base64") == nil)
        precondition(ExportFile(filename: "invalid.zip", content: "plain", encoding: "utf-8") == nil)
        try export.write(to: URL(fileURLWithPath: args[2]))
    }
}
""", encoding="utf-8")
    executable = work / "check-native-save"
    message = work / "export.json"
    saved = work / "native-save.zip"
    message.write_bytes(payload)
    subprocess.run([
        "/usr/bin/swiftc", "-O", "-target", "arm64-apple-macos13.0", "-parse-as-library",
        "-module-cache-path", work / "swift-modules", PROJECT / "desktop/ExportFile.swift", source, "-o", executable,
    ], check=True)
    subprocess.run([executable, message, saved], cwd=work, env=isolated_check_environment(work), check=True)
    return saved


def verify_phase_06(request):
    _, body = request("/api/v1/updater/status")
    status = json.loads(body)
    assert (status["currentVersion"], status["latestVersion"]) == (VERSION, VERSION)
    if TRIAL:
        assert status["releaseChannel"] == "trial"
        assert not status["canSelfReplace"]
        assert not status["updateAvailable"]
        print(f"Relocated local trial reports {VERSION} with public updates disabled")
        return
    assert status["canSelfReplace"] and status["state"] == "idle"
    assert status["repo"] == "suiyisuixing/ProofVault"
    assert not (status["autoUpdateCheck"] or status["autoUpdateDownload"])
    print(f"Relocated updater reports {VERSION}, default repo {status['repo']} and self-replacement available")


def verify_phase_08(work, request):
    _, body = request("/api/v1/settings")
    config = json.loads(body)
    assert config["enabledSections"] == ["papers", "awards", "github"]
    assert config["outputLanguage"] == "zh" and config["defaultRegionScope"] == "all"
    assert config["confirmBeforeUpdate"] and not config["auditDefaultExpanded"]
    _, body = request("/api/v1/llm/catalog")
    catalog = json.loads(body)
    assert {"gemini-4-carbon", "gemini-3.5-flash-lite"} <= {model["id"] for model in catalog["google"]}
    assert {provider["id"] for provider in catalog["local"]} == {"ollama", "lmstudio", "vllm"}
    _, body = request("/api/v1/obsidian/status")
    status = json.loads(body)
    assert not status["enabled"] and not status["vaultExists"]
    vault = work / "isolated Obsidian vault"
    vault.mkdir()
    _, body = request("/api/v1/obsidian/sync", {"vaultPath": str(vault), "dates": []})
    result = json.loads(body)
    assert result["ok"] and result["syncedFilesCount"] == 1
    index = (vault / "ProofVault" / "00_ProofVault知识库总索引.md").read_text()
    assert index.startswith("---\ngenerated_by: ProofVault\n")
    print("Phase 08 model catalog, preference defaults and isolated Obsidian index verified")


def verify_phase_10(request):
    _, body = request("/api/v1/settings")
    assert json.loads(body)["defaultUpdateMaxItems"] == 18
    _, body = request("/api/v1/archives/daily?region=global")
    assert json.loads(body)["items"] == []
    try:
        request("/api/v1/search/live", {"query": " "})
    except HTTPError as error:
        with error:
            assert error.code == 422 and error.headers.get_content_type() == "application/json"
    else:
        raise AssertionError("Live search did not reject a blank query")
    print("Phase 10 bundled search validation, regional archives and update-size default verified")


def verify_phase_12(request):
    _, body = request("/api/v1/workspace/watchlist")
    assert json.loads(body) == {"items": [], "errors": []}
    _, body = request("/api/v1/projects?earlyResearch=true")
    assert json.loads(body)["total"] == 0
    try:
        request("/api/v1/workspace/projects/not-in-this-library")
    except HTTPError as error:
        with error:
            assert error.code == 404 and json.load(error) == {"detail": "项目不存在"}
    else:
        raise AssertionError("Workspace returned a record for an unknown project")
    print("Phase 12 bundled workspace, watchlist and early research filter verified")


def verify_phase_13(request):
    _, body = request("/api/v1/research")
    research = json.loads(body)
    assert research["total"] == 0 and research["items"] == []
    assert research["sources"]["official"]["status"] == "pending"
    assert research["sources"]["publicFeeds"]["status"] == "not_configured"
    assert set(research["sources"]) == {
        "official", "crawl4ai", "publicFeeds", "wechatPublic", "wechatExporter",
        "openCompetitions", "awardRepositories",
    }
    assert research["sources"]["wechatExporter"]["status"] in {"not_configured", "disabled"}
    assert research["sources"]["crawl4ai"]["status"] == "offline"
    try:
        request("/api/v1/research/snapshots/" + "0" * 64)
    except HTTPError as error:
        with error:
            assert error.code == 404 and json.load(error) == {"detail": "找不到可核验的原始快照"}
    else:
        raise AssertionError("Research returned bytes for a missing snapshot")
    _, example_body = request("/api/v1/workspace/examples")
    cases = json.loads(example_body)["items"]
    assert 1 <= len(cases) <= 2
    case = cases[0]
    assert case["vitality"] == "confirmed_post_award_active"
    assert case["awardDate"] and case["latestActivityAt"] > case["awardDate"]
    assert case["questions"] and any(row["status"] == "verified" and row["kind"] == "repository" for row in case["related"])
    for item in case["evidence"]:
        _, source = request("/api/v1/research/snapshots/" + item["sha256"])
        assert sha256(source).hexdigest() == item["sha256"]
    _, brief_body = request(f"/api/v1/workspace/projects/{case['key']}/brief")
    brief = json.loads(brief_body)
    assert brief["filename"].endswith(".html") and brief["mimeType"] == "text/html"
    assert "SHA-256" in brief["content"] and case["awardDate"] in brief["content"] and "<script" not in brief["content"]
    print("Phase 13 relocated real example and its evidence opened without outbound requests")
    print("Phase 13 optional sources degrade gracefully and snapshot route verifies local evidence")


def isolated_check_environment(work):
    return {"PATH": "/usr/bin:/bin", "HOME": str(work / "home"), "TMPDIR": str(work / "tmp")}


def verify_machos(app):
    count = 0
    minimums = set()
    for path in (app / "Contents").rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as candidate:
            if candidate.read(4) != b"\xcf\xfa\xed\xfe":
                continue
        assert subprocess.check_output(["/usr/bin/lipo", "-archs", path], text=True).strip() == "arm64", path
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True)
        build = subprocess.check_output(["/usr/bin/vtool", "-show-build", path], text=True)
        match = re.search(r"(?m)^\s*(?:minos|version)\s+(\d+(?:\.\d+)+)", build)
        assert match, path
        minimums.add(match[1])
        assert tuple(int(n) for n in match[1].split(".")[:2]) <= (13, 0), path
        dependencies = subprocess.check_output(["/usr/bin/otool", "-L", path], text=True).splitlines()[1:]
        for dependency in dependencies:
            location = dependency.strip().split(" (compatibility version", 1)[0]
            assert location.startswith(("@", "/usr/lib/", "/System/Library/")), (path, location)
        count += 1
    assert count > 2
    print(f"{count} signed arm64 Mach-O files, minimum macOS versions {sorted(minimums)}, bundled or system dependencies")


def verify_installer(work):
    expanded = work / "pkg"
    subprocess.run(["/usr/sbin/pkgutil", "--expand-full", RELEASE / PKG, expanded], check=True)
    component = expanded / "ProofVault-component.pkg"
    info = ElementTree.parse(component / "PackageInfo").getroot()
    assert info.attrib["install-location"] == "/Applications"
    assert info.attrib["version"] == BUILD_NUMBER
    assert info.attrib.get("relocatable") == "false" and not info.findall("relocate/*")
    assert any(bundle.get("path") == f"./{APP}" for bundle in info.findall("bundle"))
    distribution = ElementTree.parse(expanded / "Distribution").getroot()
    assert distribution.findtext("title") == f"ProofVault · 证源库 {VERSION}"
    assert distribution.find("options").get("hostArchitectures") == "arm64"
    assert distribution.find("volume-check/allowed-os-versions/os-version").get("min") == "13.0"
    for page in ("welcome", "conclusion"):
        filename = distribution.find(page).get("file")
        expected = (ASSETS / filename).read_bytes().replace(TEMPLATE_VERSION.encode(), VERSION.encode())
        assert (expanded / "Resources" / filename).read_bytes() == expected
    app = component / "Payload" / APP
    verify_embedded_app(app)
    print(f"PKG payload /Applications/{APP}, relocatable=false, branded Chinese Installer verified")


def verify_embedded_app(app):
    verify_signature(app)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == VERSION and info["CFBundleVersion"] == BUILD_NUMBER
    for entry in (MAIN, ENGINE, UPDATER, Path("Contents/_CodeSignature/CodeResources")):
        assert (app / entry).read_bytes() == (RELEASE / APP / entry).read_bytes(), entry


def verify_image(work):
    # Give the check its own mount even if Finder already has the release open.
    image = work / DMG
    copyfile(RELEASE / DMG, image)
    subprocess.run(["/usr/bin/hdiutil", "verify", image], check=True)
    info = plistlib.loads(subprocess.check_output(["/usr/bin/hdiutil", "imageinfo", "-plist", image]))
    assert info["Format"] == "UDZO"
    mount = work / "dmg"
    mount.mkdir()
    attached = plistlib.loads(subprocess.check_output([
        "/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, "-plist", image,
    ]))
    device = next(item["dev-entry"] for item in attached["system-entities"] if "mount-point" in item)
    try:
        volume = plistlib.loads(subprocess.check_output(["/usr/sbin/diskutil", "info", "-plist", device]))
        assert volume["VolumeName"] == "ProofVault" and volume["WritableVolume"] is False
        assert (mount / "Applications").readlink() == Path("/Applications")
        assert (mount / ".background.png").read_bytes() == (ASSETS / "dmg-background.png").read_bytes()
        assert (mount / ".VolumeIcon.icns").read_bytes() == (ASSETS / "ProofVault.icns").read_bytes()
        with DSStore.open(str(mount / ".DS_Store"), "r") as layout:
            view = layout["."]["icvp"]
            assert view["backgroundType"] == 2 and view["backgroundImageAlias"]
            assert layout[APP]["Iloc"] == (180, 210)
            assert layout["Applications"]["Iloc"] == (480, 210)
        verify_embedded_app(mount / APP)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", device], check=True)
    print("Read-only ProofVault UDZO, Finder positions, background, volume icon and Applications link verified")


def main():
    if TRIAL:
        info = plistlib.loads((RELEASE / APP / "Contents/Info.plist").read_bytes())
        assert info["CFBundleIdentifier"] == "com.yuwei.proofvault"
        assert info["CFBundleShortVersionString"] == VERSION and info["CFBundleVersion"] == BUILD_NUMBER
        assert info["ProofVaultReleaseChannel"] == "trial"
    elif not APP_ONLY:
        subprocess.run(["/usr/bin/shasum", "-a", "256", "-c", "SHA256SUMS.txt"], cwd=RELEASE, check=True)
    with tempfile.TemporaryDirectory(prefix="proofvault-relocation-", dir="/tmp") as temporary:
        work = Path(temporary).resolve()
        verify_relocation(work)
        verify_machos(work / APP)
        if not TRIAL and not APP_ONLY:
            verify_installer(work)
            verify_image(work)


if __name__ == "__main__":
    main()

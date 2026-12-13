"""Keep the public identity, native build and development defaults in sync."""
import json
import plistlib
import re
import tomllib
from pathlib import Path
from xml.etree import ElementTree

from app.version import DEFAULT_VERSION, bundle_release, parse_version

ROOT = Path(__file__).resolve().parents[3]


def test_release_version_agrees_across_packaging_and_the_ui():
    desktop = ROOT / "desktop"
    info = plistlib.loads((desktop / "Info.plist").read_bytes())
    installer = ElementTree.parse(desktop / "InstallerDistribution.xml").getroot()
    assert bundle_release(info) == (DEFAULT_VERSION, "stable")
    assert installer.findtext("title") == f"ProofVault · 证源库 {DEFAULT_VERSION}"
    # Keep native build and installer receipt increasing across the renumbering.
    build = info["CFBundleVersion"]
    assert build.isdigit() and int(build) > 1
    assert installer.find("pkg-ref[@version]").get("version") == build
    assert tomllib.loads((ROOT / "backend/pyproject.toml").read_text("utf-8"))["project"]["version"] == DEFAULT_VERSION
    npm = json.loads((ROOT / "frontend/package.json").read_text("utf-8"))["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", npm)
    assert parse_version(npm)[1] == parse_version(DEFAULT_VERSION)[1]
    assert 'PROOFVAULT_VERSION:-' + DEFAULT_VERSION + '}' in (desktop / "build_release.sh").read_text("utf-8")
    assert f'VERSION = os.environ.get("PROOFVAULT_VERSION") or "{DEFAULT_VERSION}"' in (
        desktop / "verify_release.py").read_text("utf-8")
    assert f'?? "{DEFAULT_VERSION}"' in (desktop / "ProofVaultApp.swift").read_text("utf-8")
    assert f"(v{DEFAULT_VERSION})" in (ROOT / "assets/pkg-welcome.html").read_text("utf-8")
    assert f"releases/tag/v{DEFAULT_VERSION}" in (ROOT / "README.md").read_text("utf-8")
    assert f"version -cne '{DEFAULT_VERSION}'" in (ROOT / "scripts/windows/setup_and_run.ps1").read_text("utf-8")
    client = (ROOT / "frontend/src/services/apiClient.ts").read_text("utf-8")
    assert f'export const DEFAULT_APP_VERSION = "{DEFAULT_VERSION}"' in client
    assert "useState(DEFAULT_APP_VERSION)" in (ROOT / "frontend/src/App.tsx").read_text("utf-8")

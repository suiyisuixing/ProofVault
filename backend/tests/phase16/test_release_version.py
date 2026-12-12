"""Keep the shipped app, development server and installer defaults consistent."""
import json
import plistlib
import re
import tomllib
from pathlib import Path
from xml.etree import ElementTree

from app.version import DEFAULT_VERSION

ROOT = Path(__file__).resolve().parents[3]


def test_release_version_agrees_across_packaging_and_the_ui():
    desktop = ROOT / "desktop"
    info = plistlib.loads((desktop / "Info.plist").read_bytes())
    installer = ElementTree.parse(desktop / "InstallerDistribution.xml").getroot()
    assert info["CFBundleVersion"] == info["CFBundleShortVersionString"] == DEFAULT_VERSION
    assert installer.find("pkg-ref[@version]").get("version") == DEFAULT_VERSION
    assert tomllib.loads((ROOT / "backend/pyproject.toml").read_text("utf-8"))["project"]["version"] == DEFAULT_VERSION
    assert json.loads((ROOT / "frontend/package.json").read_text("utf-8"))["version"] == DEFAULT_VERSION
    assert 'PROOFVAULT_VERSION:-' + DEFAULT_VERSION + '}' in (desktop / "build_release.sh").read_text("utf-8")
    for filename in ("App.tsx", "services/apiClient.ts"):
        text = (ROOT / "frontend/src" / filename).read_text("utf-8")
        assert set(re.findall(r'"(\d+\.\d+\.\d+)"', text)) == {DEFAULT_VERSION}

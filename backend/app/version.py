import os
import plistlib
import re
from pathlib import Path

DEFAULT_VERSION = "1.0.0"
_NUMBER = r"(?:0|[1-9][0-9]*)"
SEMVER = re.compile(
    rf"(?:v)?(?P<version>(?P<core>{_NUMBER}\.{_NUMBER}\.{_NUMBER})"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)"
)


def parse_version(value: str) -> tuple[str, tuple]:
    match = SEMVER.fullmatch(value) if len(value) <= 128 else None
    if not match:
        raise ValueError("版本须符合 SemVer")
    core = tuple(map(int, match["core"].split(".")))
    parts = match["pre"].split(".") if match["pre"] else []
    if any(part.isdigit() and part.startswith("0") and len(part) > 1 for part in parts):
        raise ValueError("预发布版本数字不得包含前导零")
    identifiers = tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts)
    return match["version"], (core, not parts, identifiers)


def app_bundle_version(app_bundle: Path) -> str:
    with (app_bundle / "Contents" / "Info.plist").open("rb") as source:
        values = plistlib.load(source)
    version = values.get("CFBundleShortVersionString") if isinstance(values, dict) else None
    if not isinstance(version, str):
        raise ValueError("App 缺少版本号")
    return parse_version(version)[0]


def current_version(app_bundle: Path | None = None) -> str:
    if override := os.environ.get("PROOFVAULT_VERSION"):
        try:
            return parse_version(override)[0]
        except ValueError:
            pass
    if app_bundle is None and (configured := os.environ.get("PROOFVAULT_APP_BUNDLE")):
        app_bundle = Path(configured).expanduser()
    if app_bundle is not None:
        try:
            return app_bundle_version(app_bundle)
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
    return DEFAULT_VERSION

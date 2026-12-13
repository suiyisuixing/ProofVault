import os
import plistlib
import re
from pathlib import Path
from typing import Literal, TypeAlias

ReleaseChannel: TypeAlias = Literal["stable", "trial"]

DEFAULT_VERSION = "0.1"
_NUMBER = r"(?:0|[1-9][0-9]*)"
SEMVER = re.compile(
    rf"(?:v)?(?P<version>(?P<core>{_NUMBER}\.{_NUMBER}\.{_NUMBER})"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)"
)


def parse_version(value: str) -> tuple[str, tuple]:
    # Keep the public tag and artifact names intact, but compare 0.1 as 0.1.0.
    if value in ("0.1", "v0.1"):
        return "0.1", ((0, 1, 0), True, ())
    match = SEMVER.fullmatch(value) if len(value) <= 128 else None
    if not match:
        raise ValueError("版本须符合 SemVer")
    core = tuple(map(int, match["core"].split(".")))
    parts = match["pre"].split(".") if match["pre"] else []
    if any(part.isdigit() and part.startswith("0") and len(part) > 1 for part in parts):
        raise ValueError("预发布版本数字不得包含前导零")
    identifiers = tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts)
    return match["version"], (core, not parts, identifiers)


def bundle_metadata(app_bundle: Path) -> dict:
    with (app_bundle / "Contents" / "Info.plist").open("rb") as source:
        values = plistlib.load(source)
    if not isinstance(values, dict):
        raise ValueError("App 的 Info.plist 无效")
    return values


def bundle_release(values: dict) -> tuple[str, ReleaseChannel]:
    version = values.get("CFBundleShortVersionString")
    if not isinstance(version, str):
        raise ValueError("App 缺少版本号")
    if values.get("ProofVaultReleaseChannel") == "trial":
        # Legacy trials carry an explicit channel flag, independent of the version.
        if re.fullmatch(rf"{_NUMBER}\.{_NUMBER}", version):
            return version, "trial"
        return parse_version(version)[0], "trial"
    return parse_version(version)[0], "stable"


def app_bundle_version(app_bundle: Path) -> str:
    return bundle_release(bundle_metadata(app_bundle))[0]


def current_release(app_bundle: Path | None = None) -> tuple[str, ReleaseChannel]:
    if app_bundle is None and (configured := os.environ.get("PROOFVAULT_APP_BUNDLE")):
        app_bundle = Path(configured).expanduser()
    values = {}
    if app_bundle is not None:
        try:
            values = bundle_metadata(app_bundle)
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
    # The installed trial's identity is authoritative even if a development override was inherited.
    if values.get("ProofVaultReleaseChannel") == "trial":
        return bundle_release(values)
    if not values and os.environ.get("PROOFVAULT_RELEASE_CHANNEL") == "trial":
        return bundle_release({
            "ProofVaultReleaseChannel": "trial",
            "CFBundleShortVersionString": os.environ.get("PROOFVAULT_VERSION") or "0.1",
        })
    if override := os.environ.get("PROOFVAULT_VERSION"):
        try:
            return parse_version(override)[0], "stable"
        except ValueError:
            pass
    try:
        return bundle_release(values)
    except ValueError:
        return DEFAULT_VERSION, "stable"


def current_version(app_bundle: Path | None = None) -> str:
    return current_release(app_bundle)[0]

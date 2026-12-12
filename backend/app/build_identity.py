"""Fingerprint build inputs without reading local settings or storing absolute paths."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[2]
BUNDLED_INFO = Path(__file__).with_name("_build_info.json")
BUILD_ID_PATTERN = re.compile(r"(?:source|bundle)-[0-9a-f]{64}")

_SOURCE_TREES = {
    "backend/app": {".py"},
    "backend/app/workspace/example_evidence": {".bin", ".json"},
    "frontend/src": {".css", ".json", ".ts", ".tsx", ".js", ".jsx", ".svg", ".png", ".woff2"},
    "frontend/public": {".css", ".html", ".ico", ".png", ".svg", ".woff2"},
    "desktop": {".py", ".sh", ".swift", ".plist", ".xml"},
    "assets": {".icns", ".png", ".html"},
}
_SOURCE_FILES = (
    "backend/build_engine.sh", "backend/run_server.py", "backend/pyproject.toml",
    "backend/requirements.txt", "backend/requirements-build.txt", "backend/requirements-render.txt",
    "frontend/index.html", "frontend/package.json", "frontend/pnpm-lock.yaml",
    "frontend/pnpm-workspace.yaml", "frontend/tsconfig.json", "frontend/vite.config.ts",
)


def source_digest(project: Path) -> str:
    files = {project / name for name in _SOURCE_FILES}
    for directory, extensions in _SOURCE_TREES.items():
        for parent, directories, names in os.walk(project / directory):
            directories[:] = [name for name in directories if not name.startswith(".") and name != "__pycache__"]
            files.update(
                Path(parent) / name for name in names
                if not name.startswith(".") and Path(name).suffix in extensions
            )
    digest = hashlib.sha256()
    for path in sorted(files):
        if not path.is_file() or path.is_symlink():
            continue
        digest.update(path.relative_to(project).as_posix().encode())
        digest.update(b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def current_build_id(project: Path | None = None) -> str | None:
    if getattr(sys, "frozen", False):
        try:
            build_id = json.loads(BUNDLED_INFO.read_text(encoding="utf-8"))["buildId"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return build_id if isinstance(build_id, str) and BUILD_ID_PATTERN.fullmatch(build_id) else None
    return f"source-{source_digest(project or PROJECT)}"


def build_manifest(project: Path, *, version: str, channel: str, commit: str = "") -> dict[str, str]:
    source = source_digest(project)
    # Identical inputs can still produce distinct signed artifacts on separate machines.
    unique = hashlib.sha256(f"{source}:{version}:{channel}:{uuid4().hex}".encode()).hexdigest()
    result = {"buildId": f"bundle-{unique}", "sourceSha256": source, "version": version, "channel": channel}
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        result["sourceCommit"] = commit
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Record this build's identity")
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--channel", choices=("stable", "trial"), required=True)
    parser.add_argument("--commit", default="")
    args = parser.parse_args()
    metadata = build_manifest(PROJECT, version=args.version, channel=args.channel, commit=args.commit)
    args.output.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

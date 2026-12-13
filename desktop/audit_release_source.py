"""Scan exactly the Git objects selected for a public ProofVault release."""

import argparse
import hashlib
import re
import subprocess
from pathlib import PurePosixPath

MAX_BYTES = 5 * 1024 * 1024
LOCAL_NAMES = {"settings.json", "engine.log", ".env", ".netrc", ".npmrc", "id_rsa", "id_ed25519"}
LOCAL_DIRS = {".proofvault", ".venv", "node_modules", "release", "00_" + "Codex协作指令舱"}
RULES = {
    "GitHub credential": rb"\b(?:gh[pousr]_[A-Za-z0-9_-]{12,255}|github_pat_[A-Za-z0-9_]{18,255})",
    "AI credential": rb"(?<![A-Za-z0-9_-])(?:sk-[A-Za-z0-9_-]{12,255}|AIza[A-Za-z0-9_-]{14,75})",
    "AWS credential": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "Slack credential": rb"\bxox[baprs]-[A-Za-z0-9-]{12,255}",
    "private key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "URL with credentials": rb"https?://[^\s/'\x22]+:[^\s/'\x22]+@[A-Za-z0-9.-]+",
    "local home path": rb"/Users/[A-Za-z0-9][A-Za-z0-9._-]*/",
}
PATTERNS = {name: re.compile(pattern) for name, pattern in RULES.items()}
# SHA-256 of intentionally synthetic inputs, scoped to their fixture files.
TEST_FIXTURES = {
    "backend/tests/phase02/test_connectors.py": {
        "268c1c22be9781cb0e926900197ea17a8bc0f5235e8511969eef9be0df3770e1",
    },
    "backend/tests/phase02/test_settings_and_proxy.py": {
        "0f0f00f26ff2db77c9d3e136c51e255123577e66502225e0adb6c867e813eadf",
        "333d539acc3cb1cc2e530419cb6ee5b9eb05670ffe57e4eb6dce30e3b6bd588c",
        "585ba384b9c69cf54020a15117f9d481a54b10a20b5708eb6feb91aaf6e6308b",
        "a0d000da253e6cd89af0c3dc6452b24e50b8ce0bc3e4f23adc07158656f24268",
        "b9689e752d07feae5919de93cdd6aa51285bc7e20dd6cd288bc50c92755c1b3a",
    },
    "backend/tests/phase03/test_extractor.py": {
        "7839648714a6e4ba4d41caf5f76c2a11516ce211eaf772561449e979a44b9ac1",
        "97927fa5b800883c9d81a377b28a163f1c68535ce20688c6ea9e9d6518191286",
    },
    "backend/tests/phase05/test_archives_audit.py": {
        "004a6657a14374e3c96b4167de864b56125cbd25ba855b99f654c44108df4e40",
        "18734fde22802d9f33d3ba5da10962bb3f3b719c4cfa6956568ae63faad37d27",
    },
    "backend/tests/phase05/test_github_leaderboard.py": {
        "09209214fe1eca6dd14b92bea339ec4dacbe49f5919777bf2988ef6e3f525b34",
        "0cc7362b98e2e966a3cf74a327806795638fc0cb0a4539ba48f3149d248c4e5a",
    },
    "backend/tests/phase06/test_updater.py": {
        "a3c47616cd3e9c74d9ebf0b81727d8fd1eebaaa683b583bc6b6d2fc2fc3dad81",
        "cdb3b8ee4c0d3c1863f2c33130a0d977474a7e9709acd6eca7320cb040f5b5f2",
    },
    "backend/tests/phase11/test_renderer_network.py": {
        "8765a746d37e0acc24b8300f69a5740efca5ac8afad33453a0e5bb4b57ed965a",
    },
    "backend/tests/test_api_contract.py": {
        "398ebdfafa02adb4417c1262d0f9b622f4eccea784b1fe8cd25aa9b0f417b772",
        "6ddafd127f38959b2ea42c669bfbc909b77ec293769095c1e38cef1aeeb7b175",
    },
    "backend/tests/test_manual_ingest.py": {
        "00acbe26cb6cde7b784465d7a292de3e185d607368054de1277f47e7eda080a5",
        "a895d8561804b2dfa5d7c8a38f942833c6fbe8b76628baaf10e2bc3a27390f2d",
    },
}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def objects(tree: str | None):
    listing = git("ls-tree", "-rz", tree) if tree else git("ls-files", "--stage", "-z")
    for record in listing.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        fields = metadata.split()
        mode = fields[0]
        oid = fields[2] if tree else fields[1]
        if not tree and fields[2] != b"0":
            mode = b"unmerged"
        path = raw_path.decode("utf-8", errors="backslashreplace")
        yield mode, oid.decode("ascii"), path


def local_file(path: PurePosixPath) -> bool:
    filename = path.name.lower()
    return (
        filename in LOCAL_NAMES or ".db" in filename or filename.endswith((".pem", ".p12", ".pfx", ".key"))
        or any(part in LOCAL_DIRS for part in path.parts[:-1]) or filename.endswith(".tsbuildinfo")
        or path.parts[:2] in {("frontend", "dist"), ("backend", "dist"), ("backend", "build")}
    )


def safe_path(path: str) -> str:
    raw = path.encode("utf-8")
    for regex in PATTERNS.values():
        raw = regex.sub(b"[redacted]", raw)
    return repr(raw.decode("utf-8"))


def check(tree: str | None) -> bool:
    files = oversized = violations = fixtures = 0
    for mode, oid, path in objects(tree):
        files += 1
        label = safe_path(path)
        if mode not in {b"100644", b"100755", b"120000"} or local_file(PurePosixPath(path)):
            print(f"{label}: local-only file or unsupported Git entry")
            violations += 1
            continue
        if int(git("cat-file", "-s", oid)) > MAX_BYTES:
            print(f"{label}: exceeds 5 MiB")
            oversized += 1
            continue
        contents = git("cat-file", "blob", oid)
        approved = TEST_FIXTURES.get(path, set())
        for category, pattern in PATTERNS.items():
            for match in pattern.finditer(contents):
                if hashlib.sha256(match.group()).hexdigest() in approved:
                    fixtures += 1
                else:
                    line = contents.count(b"\n", 0, match.start()) + 1
                    print(f"{label}:{line}: {category}")
                    violations += 1
    print(f"Release source audit: {files} files, {oversized} over 5 MiB, "
          f"{violations} sensitive or disallowed matches, {fixtures} known synthetic matches.")
    return bool(files) and not (oversized or violations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--index", action="store_true", help="audit the staged snapshot before committing")
    source.add_argument("--tree", help="audit a committed tree before tagging or publishing")
    args = parser.parse_args()
    raise SystemExit(0 if check(args.tree) else 1)

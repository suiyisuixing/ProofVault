"""Exercise the production macOS export writer without invoking AppKit or a save panel."""

from base64 import b64encode
from pathlib import Path
import subprocess
import sys

import pytest


DESKTOP = Path(__file__).resolve().parents[3] / "desktop"
pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="requires macOS")


@pytest.fixture(scope="module")
def native_export(tmp_path_factory):
    work = tmp_path_factory.mktemp("swift-export")
    program = work / "TestExport.swift"
    program.write_text("""
import Foundation

@main
struct TestExport {
    static func main() {
        let args = CommandLine.arguments
        guard let file = ExportFile(filename: args[1], content: args[2], encoding: args[3]) else {
            print("rejected")
            return
        }
        let folder = URL(fileURLWithPath: args[4], isDirectory: true)
        do {
            try file.write(to: folder.appendingPathComponent(file.filename))
            print("saved " + file.fileExtension)
        } catch {
            print("write failed")
        }
    }
}
""", encoding="utf-8")
    executable = work / "test-export"
    subprocess.run(
        ["/usr/bin/swiftc", "-O", "-parse-as-library", "-module-cache-path", work / "swift-modules",
         DESKTOP / "ExportFile.swift", program, "-o", executable],
        check=True, timeout=90,
    )

    def run(folder, name, content, encoding):
        return subprocess.run(
            [executable, name, content, encoding, folder], check=True, capture_output=True,
            encoding="utf-8", timeout=10,
        ).stdout.strip()

    return run


@pytest.mark.parametrize(("name", "content", "suffix"), [
    ("核验简报.html", '<!doctype html><meta charset="utf-8"><h1>证源库 · 名单复核</h1>', "html"),
    ("项目底稿.MD", "# 赛后记录\n\n仅供复核 · 数据 95%\n", "md"),
])
def test_native_utf8_export_replaces_only_selected_file(native_export, tmp_path, name, content, suffix):
    folder = tmp_path / "保存目录"
    folder.mkdir()
    target = folder / name
    target.write_bytes(b"previous contents")
    # The proposed name must not move the export out of the selected directory.
    assert native_export(folder, "../" + name, content, "utf-8") == "saved " + suffix
    assert target.read_bytes() == content.encode("utf-8")
    assert not (tmp_path / name).exists()


def test_native_base64_export_is_byte_exact(native_export, tmp_path):
    raw = bytes(range(256)) + b"\x00\xff\r\n"
    assert native_export(tmp_path, "原始快照.bin", b64encode(raw).decode("ascii"), "base64") == "saved bin"
    assert (tmp_path / "原始快照.bin").read_bytes() == raw


@pytest.mark.parametrize(("name", "content", "encoding"), [
    ("文档.pdf", "plain text", "utf-8"),
    ("归档.zip", "!not-base64!", "base64"),
    ("底稿.md", "text", "utf-16"),
    ("其他.unsupported", "text", "utf-8"),
])
def test_native_invalid_payload_preserves_existing_file(native_export, tmp_path, name, content, encoding):
    target = tmp_path / name
    target.write_bytes(b"keep")
    assert native_export(tmp_path, name, content, encoding) == "rejected"
    assert target.read_bytes() == b"keep"


def test_native_write_to_a_directory_reports_error_and_preserves_contents(native_export, tmp_path):
    directory = tmp_path / "简报.html"
    directory.mkdir()
    marker = directory / "original"
    marker.write_bytes(b"keep")
    assert native_export(tmp_path, directory.name, "测试", "utf-8") == "write failed"
    assert marker.read_bytes() == b"keep"
    assert set(tmp_path.iterdir()) == {directory}

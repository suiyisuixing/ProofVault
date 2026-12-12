"""Inspect a trusted ProofVault makehybrid/UDZO build without attaching a disk.

Build-time only. Never use this restricted reader on downloaded updates. It
accepts one Apple partition map HFS+ volume with inline extents, not arbitrary
disk images. It checks data forks against the staged tree without extracting
names from the image to disk. The mounted release test remains separate.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import stat
import struct
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unicodedata import normalize

HDIUTIL = "/usr/bin/hdiutil"
MAX_IMAGE = 512 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def u16(b, pos):
    return struct.unpack_from(">H", b, pos)[0]


def u32(b, pos):
    return struct.unpack_from(">I", b, pos)[0]


def u64(b, pos):
    return struct.unpack_from(">Q", b, pos)[0]


def check_udzo(image: Path):
    """The UDIF trailer names an XML block map. UDZO uses zlib data runs."""
    size = image.stat().st_size
    require(512 <= size <= MAX_IMAGE, "Unsupported DMG size")
    with image.open("rb") as stream:
        stream.seek(-512, os.SEEK_END)
        trailer = stream.read(512)
        require(trailer[:4] == b"koly" and u32(trailer, 4) == 4, "Unsupported UDIF trailer")
        require(0 < u64(trailer, 492) <= MAX_IMAGE // 512, "Unsupported sector count")
        offset, length = struct.unpack_from(">QQ", trailer, 216)
        require(0 < length <= 8 * 1024 * 1024 and offset + length <= size - 512, "Invalid UDIF map")
        stream.seek(offset)
        parts = plistlib.loads(stream.read(length))["resource-fork"]["blkx"]
    kinds = set()
    for part in parts:
        block = part["Data"]
        require(block[:4] == b"mish" and len(block) == 204 + u32(block, 200) * 40, "Bad run table")
        kinds.update(u32(block, i) for i in range(204, len(block), 40))
    require(0x80000005 in kinds and kinds <= {0, 1, 2, 0x7FFFFFFE, 0x80000005, 0xFFFFFFFF}, "Expected UDZO")


def hfs_date(seconds: int):
    return datetime(1904, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)


def read_catalog(raw: Path):
    require(1024 <= raw.stat().st_size <= MAX_IMAGE, "Unsupported raw image size")
    disk = memoryview(raw.read_bytes())
    count = u32(disk, 516)
    require(disk[512:514] == b"PM" and 1 <= count <= 63, "Expected an Apple partition map")
    parts = [disk[i * 512:(i + 1) * 512] for i in range(1, count + 1)]
    hfs = [p for p in parts if bytes(p[48:80]).rstrip(b"\0") == b"Apple_HFS"]
    require(len(hfs) == 1, "Expected one HFS+ volume")
    start, size = u32(hfs[0], 8) * 512, u32(hfs[0], 12) * 512
    require(start + size <= len(disk), "Truncated HFS+ partition")
    volume = disk[start:start + size]
    header = volume[1024:1536]
    require(header[:2] == b"H+" and u16(header, 2) == 4, "Expected HFS+")
    block_size = u32(header, 40)
    require(block_size in (512, 1024, 2048, 4096, 8192), "Unsupported HFS+ allocation size")

    def fork(record, offset):
        length = u64(record, offset)
        chunks = []
        for i in range(8):
            first, blocks = struct.unpack_from(">II", record, offset + 16 + 8 * i)
            end = (first + blocks) * block_size
            require(end <= size, "Extent exceeds partition")
            if blocks:
                chunks.append(volume[first * block_size:end])
        require(length <= sum(map(len, chunks)), "Extent overflow is not supported")
        return b"".join(chunks)[:length]

    catalog = fork(header, 272)
    # The initial node descriptor occupies 14 bytes before the B-tree header.
    leaf, node_size = u32(catalog, 14 + 10), u16(catalog, 14 + 18)
    require(node_size in (4096, 8192, 16384, 32768), "Unsupported catalog node size")
    seen, records = set(), {}
    layout_offset = None
    while leaf:
        require(leaf not in seen and (leaf + 1) * node_size <= len(catalog), "Invalid catalog leaf")
        seen.add(leaf)
        node = catalog[leaf * node_size:(leaf + 1) * node_size]
        require(node[8] == 255, "Expected a catalog leaf")
        for index in range(u16(node, 10)):
            key = u16(node, node_size - 2 * (index + 1))
            name_size, parent = u16(node, key + 6) * 2, u32(node, key + 2)
            pos = key + 2 + u16(node, key)
            require(pos == key + 8 + name_size and pos < node_size, "Invalid catalog key")
            kind = u16(node, pos)
            if kind in (3, 4):  # Reverse directory and file lookup records.
                continue
            name = normalize("NFC", node[key + 8:pos].decode("utf-16-be"))
            cnid, mode = u32(node, pos + 8), u16(node, pos + 42)
            require(name not in ("", ".", "..") and "/" not in name and cnid not in records, "Invalid catalog entry")
            require((kind == 1 and stat.S_ISDIR(mode)) or
                    (kind == 2 and (stat.S_ISREG(mode) or stat.S_ISLNK(mode))), "Unsupported catalog record")
            if cnid == 2:
                require(u16(node, pos + 56) & 0x0400, "Missing custom volume icon flag")
            data = fork(node, pos + 88) if kind == 2 else b""
            if parent == 2 and name == ".DS_Store":
                first, blocks = struct.unpack_from(">II", node, pos + 88 + 16)
                require(0 < len(data) <= blocks * block_size, "Expected contiguous Finder layout")
                layout_offset = start + first * block_size
            records[cnid] = (name, parent, mode, u32(node, pos + 12), data)
        leaf = u32(node, 0)

    root = records[2]
    require(root[1] == 1 and stat.S_ISDIR(root[2]), "Missing root directory")
    entries = {}
    for cnid, (name, parent, mode, created, data) in records.items():
        if cnid == 2:
            continue
        components = [name]
        while parent != 2:
            directory = records[parent]
            require(len(components) < 128 and stat.S_ISDIR(directory[2]), "Invalid directory ancestry")
            components.append(directory[0])
            parent = directory[1]
        key = "/".join(reversed(components))
        require(key not in entries, "Duplicate path")
        entries[key] = (cnid, mode, created, data)
    require(layout_offset is not None, "Missing Finder layout")
    # The root catalog date is UTC. The header creation date uses local time.
    return root[0], root[3], entries, layout_offset


def verify_image(image: Path, payload: Path):
    from ds_store import DSStore
    from mac_alias import Alias

    image, payload = image.resolve(strict=True), payload.resolve(strict=True)
    check_udzo(image)
    subprocess.run([HDIUTIL, "verify", image], check=True, timeout=120)
    with tempfile.TemporaryDirectory(prefix="proofvault-hfs-") as folder:
        raw = Path(folder) / "volume.cdr"
        subprocess.run([HDIUTIL, "convert", image, "-format", "UDTO", "-o", raw], check=True, timeout=120)
        volume, created, entries, _ = read_catalog(raw)
    require(volume == "ProofVault", "Incorrect volume name")
    expected = {normalize("NFC", path.relative_to(payload).as_posix()): path for path in payload.rglob("*")}
    require(entries.keys() == expected.keys(), f"Different paths: {sorted(entries.keys() ^ expected.keys())[:8]}")
    files = links = executables = 0
    for name, path in expected.items():
        _, mode, _, data = entries[name]
        original = path.lstat().st_mode
        require(stat.S_IFMT(mode) == stat.S_IFMT(original), f"Type mismatch: {name}")
        if stat.S_ISLNK(mode):
            require(data == os.fsencode(os.readlink(path)), f"Link mismatch: {name}")
            links += 1
            continue
        require(mode & 0o111 == original & 0o111, f"Execute bits differ: {name}")
        if stat.S_ISREG(mode):
            require(hashlib.sha256(data).digest() == hashlib.sha256(path.read_bytes()).digest(), f"Digest mismatch: {name}")
            files += 1
            executables += bool(mode & 0o111)
    require(stat.S_ISLNK(entries["Applications"][1]) and entries["Applications"][3] == b"/Applications",
            "Incorrect Applications link")
    assets = Path(__file__).resolve().parents[1] / "assets"
    for name, source in ((".background.png", "dmg-background.png"), (".VolumeIcon.icns", "ProofVault.icns")):
        require(entries[name][3] == (assets / source).read_bytes(), f"Incorrect Finder artwork: {name}")
    with DSStore.open(str(payload / ".DS_Store"), "r") as layout:
        view = layout["."]["icvp"]
        require(view["backgroundType"] == 2, "Missing custom background")
        alias = Alias.from_bytes(view["backgroundImageAlias"])
        background_id, _, background_created, _ = entries[".background.png"]
        require(alias.volume.name == volume and alias.volume.creation_date == hfs_date(created)
                and alias.target.filename == ".background.png" and alias.target.folder_cnid == 2
                and alias.target.cnid == background_id and alias.target.creation_date == hfs_date(background_created),
                "Background alias mismatch")
        require(layout["ProofVault.app"]["Iloc"] == (180, 210), "App position mismatch")
        require(layout["Applications"]["Iloc"] == (480, 210), "Shortcut position mismatch")
    print(f"UDZO / HFS+ {volume}: {files} file hashes, {executables} executables, {links} links and Finder layout verified without mounting")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("payload", type=Path)
    args = parser.parse_args()
    verify_image(args.image, args.payload)

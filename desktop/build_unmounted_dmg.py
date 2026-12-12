"""Build an offline, local ProofVault UDZO release without attaching a volume.

Only use with a trusted build directory. The normal release path uses dmgbuild.
"""
from __future__ import annotations

import argparse
import os
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path

from ds_store import DSStore
from mac_alias import (
    ALIAS_EJECTABLE_DISK, ALIAS_HFS_VOLUME_SIGNATURE, ALIAS_KIND_FILE,
    Alias, TargetInfo, VolumeInfo,
)

from verify_unmounted_dmg import HDIUTIL, hfs_date, read_catalog, require, verify_image

DESKTOP = Path(__file__).resolve().parent
ASSETS = DESKTOP.parent / "assets"
VOLUME = "ProofVault"
BACKGROUND = ".background.png"


def write_layout(path: Path, settings: dict, volume_created: int, cnid: int, background_created: int):
    volume = VolumeInfo(VOLUME, hfs_date(volume_created), ALIAS_HFS_VOLUME_SIGNATURE,
                        ALIAS_EJECTABLE_DISK, 0, b"\0\0")
    target = TargetInfo(ALIAS_KIND_FILE, BACKGROUND, 2, cnid, hfs_date(background_created),
                        b"\0" * 4, b"\0" * 4, folder_name=VOLUME,
                        carbon_path=f"{VOLUME}:{BACKGROUND}", posix_path=f"/{BACKGROUND}")
    alias = Alias(volume=volume, target=target)
    (x, y), (width, height) = settings["window_rect"]
    with DSStore.open(str(path), "w+") as store:
        store["."]["vSrn"] = ("long", 1)
        store["."]["icvl"] = ("type", b"icnv")
        store["."]["bwsp"] = {
            "WindowBounds": f"{{{{{x}, {y}}}, {{{width}, {height}}}}}",
            "ShowStatusBar": False, "ShowToolbar": False, "ShowPathbar": False,
            "ShowSidebar": False, "ContainerShowSidebar": False, "ShowTabView": False,
            "PreviewPaneVisibility": False,
        }
        store["."]["icvp"] = {
            "viewOptionsVersion": 1, "backgroundType": 2, "backgroundImageAlias": alias.to_bytes(),
            "iconSize": float(settings["icon_size"]), "textSize": float(settings["text_size"]),
            "arrangeBy": "none", "labelOnBottom": True, "showItemInfo": False,
            "showIconPreview": False, "scrollPositionX": 0.0, "scrollPositionY": 0.0,
        }
        for item, position in settings["icon_locations"].items():
            store[item]["Iloc"] = position


def package_payload(payload: Path, image: Path):
    """Add Finder metadata to a fresh staging tree and verify the final compressed image."""
    settings = runpy.run_path(str(DESKTOP / "dmg_settings.py"), init_globals={"defines": {
        "app": payload / "ProofVault.app", "icon": ASSETS / "ProofVault.icns",
        "background": ASSETS / "dmg-background.png",
    }})
    require(settings["filesystem"] == "HFS+" and settings["format"] == "UDZO", "Unsupported format")
    shutil.copyfile(settings["background"], payload / BACKGROUND)
    shutil.copyfile(settings["icon"], payload / ".VolumeIcon.icns")
    (payload / "Applications").symlink_to(settings["symlinks"]["Applications"])
    # kHasCustomIcon in the root folder's FinderInfo. Only the temporary root is changed.
    subprocess.run(["/usr/bin/xattr", "-wx", "com.apple.FinderInfo", "00" * 8 + "0400" + "00" * 22,
                    payload], check=True, timeout=15)

    # Allocate the Finder data fork once. Recreating the volume would invalidate
    # the alias timestamp and could change its catalog node ID (CNID).
    layout = payload / ".DS_Store"
    write_layout(layout, settings, 1, 16, 1)
    raw = payload.parent / "volume.dmg"
    subprocess.run([HDIUTIL, "makehybrid", "-hfs", "-hfs-volume-name", VOLUME, "-hfs-openfolder",
                    payload, "-o", raw, payload], check=True, timeout=120)
    name, created, entries, offset = read_catalog(raw)
    placeholder = layout.read_bytes()
    require(name == VOLUME and entries[layout.name][3] == placeholder, "Unexpected Finder layout")
    background_id, _, background_created, _ = entries[BACKGROUND]
    del entries
    write_layout(layout, settings, created, background_id, background_created)
    final = layout.read_bytes()
    require(len(final) == len(placeholder), "Resized Finder layout")
    with raw.open("r+b") as stream:
        stream.seek(offset)
        require(stream.read(len(placeholder)) == placeholder, "Unexpected Finder extent")
        stream.seek(offset)
        stream.write(final)
    subprocess.run([HDIUTIL, "convert", raw, "-format", "UDZO", "-o", image], check=True, timeout=120)
    verify_image(image, payload)


def build_image(app: Path, output: Path):
    app = app.resolve(strict=True)
    require(app.name == "ProofVault.app" and app.is_dir(), "Expected ProofVault.app")
    require(output.suffix == ".dmg" and not os.path.lexists(output), "Expected a new .dmg path")
    require(not output.resolve().is_relative_to(app), "Cannot build inside the signed bundle")
    codesign = ["/usr/bin/codesign", "--verify", "--deep", "--strict"]
    subprocess.run([*codesign, app], check=True, timeout=60)
    with tempfile.TemporaryDirectory(prefix="proofvault-dmg-", dir=output.parent) as folder:
        payload = Path(folder) / "payload"
        payload.mkdir()
        copy = payload / app.name
        subprocess.run(["/usr/bin/ditto", app, copy], check=True, timeout=120)
        subprocess.run([*codesign, copy], check=True, timeout=60)
        image = Path(folder) / "verified.dmg"
        package_payload(payload, image)
        # Publish only after verification. Do not replace any existing file.
        os.link(image, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build_image(args.app, args.output)

"""Regression tests for local release packaging without a mounted disk."""
import subprocess
import sys
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[3] / "desktop"


@pytest.fixture
def builder(monkeypatch):
    if sys.platform != "darwin":
        pytest.skip("Offline disk images require macOS hdiutil")
    pytest.importorskip("mac_alias")
    pytest.importorskip("ds_store")
    monkeypatch.syspath_prepend(str(DESKTOP))
    import build_unmounted_dmg

    return build_unmounted_dmg


def test_round_trip_and_reject_payload_changes(builder, tmp_path):
    payload = tmp_path / "test payload"
    binary = payload / "ProofVault.app" / "Contents" / "MacOS" / "ProofVault"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"executable sample")
    binary.chmod(0o755)
    (binary.parent / "中文 café.txt").write_bytes(b"")
    link = binary.parent / "helper"
    link.symlink_to(binary.name)
    image = tmp_path / "image.dmg"
    builder.package_payload(payload, image)

    with builder.DSStore.open(str(payload / ".DS_Store"), "r") as layout:
        assert layout["."]["bwsp"]["WindowBounds"] == "{{100, 150}, {660, 510}}"
        assert layout["."]["icvp"]["iconSize"] == 88
        assert layout["."]["icvp"]["textSize"] == 13
    binary.write_bytes(b"executable Sample")
    with pytest.raises(ValueError, match="Digest mismatch"):
        builder.verify_image(image, payload)
    binary.write_bytes(b"executable sample")
    binary.chmod(0o644)
    with pytest.raises(ValueError, match="Execute bits differ"):
        builder.verify_image(image, payload)
    binary.chmod(0o755)
    link.unlink()
    link.symlink_to("other-file")
    with pytest.raises(ValueError, match="Link mismatch"):
        builder.verify_image(image, payload)
    (payload / "extra").touch()
    with pytest.raises(ValueError, match="Different paths"):
        builder.verify_image(image, payload)


def test_reject_unsigned_bundle_and_preserve_existing_output(builder, tmp_path):
    app = tmp_path / "ProofVault.app"
    app.mkdir()
    output = tmp_path / "out.dmg"
    with pytest.raises(subprocess.CalledProcessError) as error:
        builder.build_image(app, output)
    assert error.value.cmd[0] == "/usr/bin/codesign" and not output.exists()
    output.write_bytes(b"existing release")
    with pytest.raises(ValueError, match="new .dmg"):
        builder.build_image(app, output)
    assert output.read_bytes() == b"existing release"


def test_reject_non_udzo_before_conversion(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(DESKTOP))
    from verify_unmounted_dmg import verify_image

    pytest.importorskip("mac_alias")
    pytest.importorskip("ds_store")
    image = tmp_path / "bad.dmg"
    image.write_bytes(bytes(1024))
    with pytest.raises(ValueError, match="UDIF trailer"):
        verify_image(image, tmp_path)

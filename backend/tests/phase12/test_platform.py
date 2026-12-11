import errno
import os
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

import pytest

from app.filesystem import exclusive_file_lock, lock_windows, open_regular_file, write_bytes_atomically
from app.version import current_release

BACKEND = Path(__file__).resolve().parents[2]


def test_windows_lock_retry_without_swallowing_other_errors():
    attempts = []

    def simulate_msvcrt(fd, mode, length):
        attempts.append((fd, mode, length))
        if len(attempts) == 1:
            raise OSError(errno.EACCES, "held temporarily")

    lock_windows(42, simulate_msvcrt, 2)
    assert attempts == [(42, 2, 1), (42, 2, 1)]

    def invalid_descriptor(*_):
        raise OSError(errno.EBADF, "invalid descriptor")

    with pytest.raises(OSError) as error:
        lock_windows(42, invalid_descriptor, 2)
    assert error.value.errno == errno.EBADF


def test_native_lock_serializes_processes(tmp_path):
    lock = tmp_path / "文件 lock"
    waiting = tmp_path / "waiting"
    acquired = tmp_path / "acquired"
    child_code = """
import sys
from pathlib import Path
from app.filesystem import exclusive_file_lock
lock, waiting, acquired = map(Path, sys.argv[1:])
waiting.touch()
with exclusive_file_lock(lock):
    acquired.touch()
"""
    with exclusive_file_lock(lock):
        child = subprocess.Popen(
            [sys.executable, "-c", child_code, str(lock), str(waiting), str(acquired)],
            cwd=BACKEND,
        )
        try:
            start = monotonic()
            while not waiting.exists() and child.poll() is None and monotonic() - start < 5:
                sleep(0.02)
            assert waiting.is_file()
            with pytest.raises(subprocess.TimeoutExpired):
                child.wait(timeout=0.2)
            assert not acquired.exists()
        except BaseException:
            child.kill()
            child.wait(timeout=5)
            raise
    try:
        assert child.wait(timeout=5) == 0 and acquired.is_file()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_secure_file_open_refuses_symbolic_links(tmp_path):
    destination = tmp_path / "目标"
    write_bytes_atomically(destination, b"\x1a\r\nraw bytes\x00")
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(destination)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:
            pytest.skip("creating a symlink needs Windows Developer Mode or a privilege")
        raise
    with pytest.raises(OSError):
        open_regular_file(alias, os.O_RDONLY)
    with os.fdopen(open_regular_file(destination, os.O_RDONLY), "rb") as stream:
        assert stream.read() == b"\x1a\r\nraw bytes\x00"


def test_standalone_trial_release(monkeypatch):
    monkeypatch.delenv("PROOFVAULT_APP_BUNDLE", raising=False)
    monkeypatch.setenv("PROOFVAULT_RELEASE_CHANNEL", "trial")
    monkeypatch.setenv("PROOFVAULT_VERSION", "0.1")
    assert current_release() == ("0.1", "trial")

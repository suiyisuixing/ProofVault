import errno
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep

import pytest

from app import filesystem
from app.config import SettingsStore
from app.filesystem import exclusive_file_lock, lock_windows, open_regular_file, write_bytes_atomically
from app.schemas import SettingsPatch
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


def test_windows_transient_replace_preserves_original_until_success(tmp_path, monkeypatch):
    target = tmp_path / "existing"
    target.write_bytes(b"old")
    original = Path.replace
    delays = []
    attempts = []

    def occupied(source, destination):
        attempts.append(source)
        assert destination.read_bytes() == b"old"
        if len(attempts) < 3:
            error = PermissionError("temporarily occupied")
            error.winerror = 32 if len(attempts) == 1 else 5
            raise error
        return original(source, destination)

    monkeypatch.setattr(filesystem, "_REPLACE_RETRY_DELAYS", (0.01, 0.02))
    monkeypatch.setattr(filesystem, "sleep", delays.append)
    monkeypatch.setattr(Path, "replace", occupied)
    write_bytes_atomically(target, b"new")
    assert target.read_bytes() == b"new"
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert delays == [0.01, 0.02]
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("code, expected", [(32, [0.01, 0.02, 0.04, 0.08, 0.16]), (1314, [])])
def test_windows_replace_retries_are_bounded_and_specific(tmp_path, monkeypatch, code, expected):
    target = tmp_path / "existing"
    target.write_bytes(b"old")
    delays = []

    def blocked(*args):
        error = PermissionError("blocked")
        error.winerror = code
        raise error

    monkeypatch.setattr(filesystem, "_REPLACE_RETRY_DELAYS", (0.01, 0.02, 0.04, 0.08, 0.16))
    monkeypatch.setattr(filesystem, "sleep", delays.append)
    monkeypatch.setattr(Path, "replace", blocked)
    with pytest.raises(PermissionError):
        write_bytes_atomically(target, b"new")
    assert delays == expected
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


def test_concurrent_settings_reads_observe_only_complete_replacements(data_dir):
    store = SettingsStore(data_dir)
    store.update(SettingsPatch(llm_model="0"))
    start = Barrier(5, timeout=10)

    def task(index):
        start.wait()
        for seq in range(20):
            if index < 2:
                value = str(1 + index * 20 + seq)
                store.update(SettingsPatch(llm_model=value, google_model=value))
            current = store.read()
            assert current.llm_model == current.deepseek_model
            if current.llm_model != "0":
                assert current.llm_model == current.google_model

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(task, range(5)))
    assert store.read().llm_model in {"20", "40"}

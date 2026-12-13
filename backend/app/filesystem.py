import errno
import json
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import sleep
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    from fcntl import LOCK_EX, flock

_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.04, 0.08, 0.16) if os.name == "nt" else ()


def open_regular_file(path: Path, flags: int, mode: int = 0o600) -> int:
    """Reject final symlinks/reparse points and special files before reading or writing."""
    if os.name == "nt":
        from app.windows_native import open_no_follow

        fd = open_no_follow(path, flags)
    else:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "Expected a regular file", path)
    except BaseException:
        os.close(fd)
        raise
    return fd


def protect_private_file(fd: int) -> None:
    # Windows data inherits the current user's profile directory ACL.
    if os.name == "posix":
        os.fchmod(fd, 0o600)


def lock_windows(fd: int, lock_fn, mode: int) -> None:
    while True:
        try:
            lock_fn(fd, mode, 1)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EDEADLK):
                raise
            sleep(0.025)


@contextmanager
def exclusive_file_lock(path: Path) -> Iterator[None]:
    fd = open_regular_file(path, os.O_CREAT | os.O_RDWR)
    try:
        if os.name == "nt":
            # Lock byte zero, including in a newly created empty file.
            lock_windows(fd, msvcrt.locking, msvcrt.LK_NBLCK)
        else:
            flock(fd, LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def write_json_atomically(path: Path, data: Any) -> None:
    write_text_atomically(path, json.dumps(data, ensure_ascii=False))


def write_text_atomically(path: Path, text: str) -> None:
    write_bytes_atomically(path, text.encode("utf-8"))


def write_bytes_atomically(path: Path, data: bytes) -> None:
    # Keep the replacement on the same filesystem as its destination.
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temp_path = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            protect_private_file(stream.fileno())
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows file scanners can briefly block replacement. Retry the same flushed file.
        for delay in _REPLACE_RETRY_DELAYS:
            try:
                temp_path.replace(path)
                return
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (None, 5, 32, 33):
                    raise
                sleep(delay)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)

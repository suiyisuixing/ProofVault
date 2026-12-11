import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Event

import uvicorn

CHECK_INTERVAL = 1.5
ORPHAN_SHUTDOWN_GRACE = 0.35


@contextmanager
def watch_parent_process(pid: int) -> Iterator[Callable[[], bool]]:
    if os.name == "nt":
        from app.windows_native import ProcessHandle

        try:
            parent = ProcessHandle(pid)
        except ProcessLookupError:
            yield lambda: False
        else:
            with parent:
                yield parent.alive
    else:
        yield lambda: os.getppid() == pid


def watch_parent(server: uvicorn.Server, parent_pid: int, stopped: Event) -> None:
    with watch_parent_process(parent_pid) as is_alive:
        while not stopped.is_set():
            if not is_alive():
                logging.getLogger("uvicorn.error").warning("桌面宿主已退出，正在关闭内置引擎")
                server.should_exit = True
                # Let Uvicorn close idle traffic. A stuck request must not leave an orphan.
                if not stopped.wait(ORPHAN_SHUTDOWN_GRACE):
                    os._exit(0)
                return
            if stopped.wait(CHECK_INTERVAL):
                return

import logging
import os
from threading import Event

import uvicorn

CHECK_INTERVAL = 1.5
ORPHAN_SHUTDOWN_GRACE = 0.35


def watch_parent(server: uvicorn.Server, parent_pid: int, stopped: Event) -> None:
    while not stopped.is_set():
        if os.getppid() != parent_pid:
            logging.getLogger("uvicorn.error").warning("桌面宿主已退出，正在关闭内置引擎")
            server.should_exit = True
            # Let Uvicorn close idle traffic. A stuck request must not leave an orphan.
            if not stopped.wait(ORPHAN_SHUTDOWN_GRACE):
                os._exit(0)
            return
        if stopped.wait(CHECK_INTERVAL):
            return

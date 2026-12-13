import argparse
import os
import sys
from threading import Event, Thread

import certifi
import uvicorn

from app.main import create_app
from app.parent_watch import watch_parent


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 ProofVault 本地引擎")
    parser.add_argument("--port", type=int, default=os.environ.get("PROOFVAULT_PORT") or "18765")
    parser.add_argument("--web-dir", default=os.environ.get("PROOFVAULT_WEB_DIR") or None)
    parser.add_argument("--app-bundle", default=os.environ.get("PROOFVAULT_APP_BUNDLE") or None)
    parser.add_argument("--parent-pid", type=int)
    parser.add_argument("--offline", action="store_true", default=os.environ.get("PROOFVAULT_OFFLINE") == "1",
                        help="关闭出站请求和自动任务，使用指定的本地数据目录")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口须在 1 至 65535 之间")
    if args.parent_pid is not None and (args.parent_pid <= 1 or args.parent_pid != os.getppid()):
        parser.error("parent-pid 须是当前桌面宿主的进程号")
    if args.offline and not os.environ.get("PROOFVAULT_DATA_DIR"):
        parser.error("离线验收须显式设置 PROOFVAULT_DATA_DIR")
    if getattr(sys, "frozen", False):
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    try:
        app = create_app(seed_default_schedules=True, web_dir=args.web_dir,
                         ui_ticket=os.environ.pop("PROOFVAULT_UI_TICKET", None),
                         app_bundle=args.app_bundle, parent_pid=args.parent_pid, offline=args.offline)
    except ValueError as error:
        parser.error(str(error))

    config = uvicorn.Config(
        app, host="127.0.0.1", port=args.port, workers=1, proxy_headers=False,
        loop="asyncio", http="h11", ws="none", lifespan="on",
    )
    server = uvicorn.Server(config)
    stopped = Event()
    guard = None
    if args.parent_pid is not None:
        guard = Thread(target=watch_parent, args=(server, args.parent_pid, stopped), daemon=True)
        guard.start()
    try:
        server.run()
    finally:
        stopped.set()
        if guard is not None:
            guard.join()
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

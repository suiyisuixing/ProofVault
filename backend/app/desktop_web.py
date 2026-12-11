import os
from pathlib import Path

from starlette.responses import Response
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

API_PREFIX = "/api/v1"


class DesktopStaticFiles(StaticFiles):
    def file_response(
        self, full_path: os.PathLike, stat_result: os.stat_result, scope: Scope, status_code: int = 200
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if Path(full_path).name == "index.html":
            response.headers["Cache-Control"] = "no-cache"
        return response


class DesktopWebMount(Mount):
    def __init__(self, web_dir: str | Path):
        directory = Path(web_dir).expanduser().resolve()
        if not (directory / "index.html").is_file():
            raise ValueError(f"前端资源目录缺少 index.html（{directory}）")
        super().__init__("/", app=DesktopStaticFiles(directory=directory, html=True), name="desktop-web")

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and (path == root or path.startswith(root + "/")):
            path = path[len(root):]
        if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            return Match.NONE, {}
        return super().matches(scope)

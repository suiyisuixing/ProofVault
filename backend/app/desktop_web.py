from pathlib import Path

from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

API_PREFIX = "/api/v1"


class DesktopWebMount(Mount):
    def __init__(self, web_dir: str | Path):
        directory = Path(web_dir).expanduser().resolve()
        if not (directory / "index.html").is_file():
            raise ValueError(f"前端资源目录缺少 index.html（{directory}）")
        super().__init__("/", app=StaticFiles(directory=directory, html=True), name="desktop-web")

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and (path == root or path.startswith(root + "/")):
            path = path[len(root):]
        if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            return Match.NONE, {}
        return super().matches(scope)

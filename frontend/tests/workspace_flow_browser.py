"""Browser regression for project reports and private notes with offline sources.

Build frontend/dist and run this script from the repository root with a Python
that has Playwright installed. The backend interpreter defaults to backend/.venv.
"""

from argparse import ArgumentParser
from datetime import datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import re
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright

ENGINE = """
import os
from pathlib import Path
import sys
from time import monotonic, sleep

import httpx
import uvicorn
from app.main import create_app
sys.path.insert(0, "tests")
sys.path.insert(0, "tests/phase16")
from batch_fixtures import BlackboxReplay

data = Path(os.environ["PROOFVAULT_DATA_DIR"])
replay = BlackboxReplay()

def external(request):
    host, path = request.url.host, request.url.path
    prefix = "/repos/phase16-fixture/"
    if host == "api.github.com" and path.startswith(prefix):
        name = path.removeprefix(prefix)
        if name in {"slow-project", "fast-project", "third-project"}:
            if name == "slow-project":
                (data / "slow-started").touch()
                deadline = monotonic() + 10
                while not (data / "release-slow").exists() and monotonic() < deadline:
                    sleep(.025)
            return httpx.Response(200, json={
                "html_url": "https://github.com/phase16-fixture/" + name,
                "name": name,
                "private": False,
                "description": "Synthetic project for an out-of-order request trace.",
                "stargazers_count": 7,
                "license": {"spdx_id": "MIT"},
            })
        if name.endswith(("/commits", "/releases", "/contributors")):
            return httpx.Response(200, json=[])
    return replay(request)

engine = create_app(
    ui_ticket="a" * 64,
    offline=True,
    enable_scheduler=False,
    web_dir=sys.argv[1],
    outbound_transport=httpx.MockTransport(external),
    schedule_clock=lambda: replay.observed_at,
)
with replay.frozen_clock():
    uvicorn.run(engine, host="127.0.0.1", port=int(sys.argv[2]), access_log=False)
"""

PROJECT = "https://devpost.com/software/project-blackbox"
SYNTHETIC = "https://github.com/phase16-fixture/"
ANNOUNCEMENT = "https://example.org/event/announcements"


def wait_until(check, description: str, seconds: float = 10) -> None:
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if check():
            return
        sleep(.05)
    raise AssertionError(description)


def browser_flow(base: str, data: Path, evidence: Path | None, executable: Path | None, args: list[str]) -> None:
    with sync_playwright() as playwright:
        chromium = playwright.chromium
        browser = chromium.launch(executable_path=executable or chromium.executable_path, args=args)
        context = browser.new_context(viewport={"width": 1440, "height": 1050})
        context.route("**/*", lambda route: route.continue_()
                      if urlsplit(route.request.url).netloc == urlsplit(base).netloc else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        nav = page.get_by_role("navigation", name="主导航", exact=True)

        def open_diligence_from_discovery():
            expect(nav.get_by_role("button")).to_have_text(["线索发现流", "项目与名单尽调", "盯盘与异动"])
            expect(nav.locator("button[aria-current='page']")).to_have_text("线索发现流")
            discovery = page.get_by_role("navigation", name="线索发现视图", exact=True)
            expect(discovery.locator("button[aria-pressed='true']")).to_have_text("每日内容")
            page.wait_for_function("localStorage.getItem('pv_layout_v3') === 'daily'")
            nav.get_by_role("button", name="项目与名单尽调", exact=True).click()
            expect(nav.locator("button[aria-current='page']")).to_have_text("项目与名单尽调")
            expect(page.get_by_role("heading", name="项目与名单穿透尽调")).to_be_visible()
            expect(page.get_by_role("button", name="单项目尽调")).to_have_attribute("aria-pressed", "true")
            expect(page.get_by_role("button", name="获奖名单批量尽调")).to_be_visible()

        page.goto(base + "/#pv-ticket=" + "a" * 64)
        page.wait_for_function("!location.hash && !!sessionStorage.getItem('pv_write_session')")
        expect(nav.locator("button[aria-current='page']")).to_have_text("线索发现流")
        expect(page.get_by_role("button", name="采集今日线索")).to_be_disabled()  # offline
        page.get_by_role("button", name="查看 Project Blackbox 真实范例").click()
        expect(page.get_by_role("heading", name="Project Blackbox", exact=True)).to_be_visible()
        page.reload()
        expect(nav.locator("button[aria-current='page']")).to_have_text("项目与名单尽调")
        expect(page.get_by_role("button", name="单项目尽调")).to_have_attribute("aria-pressed", "true")
        nav.get_by_role("button", name="线索发现流", exact=True).click()
        page.get_by_role("button", name="导入获奖名单", exact=True).click()
        expect(page.get_by_role("textbox", name="粘贴获奖名单")).to_be_visible()
        page.reload()
        expect(page.get_by_role("button", name="获奖名单批量尽调")).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("textbox", name="粘贴获奖名单")).to_be_visible()
        nav.get_by_role("button", name="线索发现流", exact=True).click()
        open_diligence_from_discovery()
        query = page.get_by_role("searchbox", name="项目名称或公开链接")
        start = page.get_by_role("button", name="开始尽调", exact=True)
        brief = page.get_by_role("button", name="导出调查简报 .html")
        memo = page.get_by_role("button", name="导出尽调底稿 .md")
        query.fill(PROJECT)
        start.click()
        expect(brief).to_be_enabled()
        with page.expect_download() as downloaded:
            brief.click()
        public_html = downloaded.value.path().read_text()
        assert "Project Blackbox" in public_html and "私人尽调笔记" not in public_html

        page.locator("summary").filter(has_text="跟进与笔记").click()
        note = page.get_by_role("textbox", name="私人尽调笔记")
        save = page.get_by_role("button", name="保存跟进")
        include_notes = page.get_by_role("checkbox", name="Markdown 附带私人笔记")
        expect(include_notes).not_to_be_checked()
        note.fill("测试私记：要删除的合成敏感文字")
        save.click()
        expect(page.get_by_text("跟进记录已保存。")).to_be_visible()
        note.fill("测试私记：已清理")
        include_notes.check()
        expect(page.get_by_text("请保存私人笔记后再附带导出，或取消勾选后导出。")).to_be_visible()
        expect(memo).to_be_disabled()
        include_notes.uncheck()
        with page.expect_download() as downloaded:
            memo.click()
        assert "测试私记" not in downloaded.value.path().read_text()
        include_notes.check()
        save.click()
        expect(memo).to_be_enabled()
        with page.expect_download() as downloaded:
            memo.click()
        contents = downloaded.value.path().read_text()
        assert "已清理" in contents and "要删除的合成敏感文字" not in contents

        query.fill(ANNOUNCEMENT)
        expect(brief).to_be_disabled()
        with page.expect_response(lambda response: response.url == base + "/api/v1/workspace/diligence") as rejected:
            start.click()
        assert rejected.value.status == 422
        expect(page.get_by_text(re.compile(r"上一次成功报告 · Project Blackbox"))).to_be_visible()
        expect(brief).to_be_disabled()
        expect(memo).to_be_disabled()
        if evidence:
            evidence.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=evidence / "workspace-stale-report.png", full_page=True)

        query.fill(SYNTHETIC + "slow-project")
        start.click()
        try:
            wait_until(lambda: (data / "slow-started").exists(), "The delayed source request did not begin")
            query.fill(SYNTHETIC + "fast-project")
            start.click()
            expect(page.get_by_role("heading", name="fast-project", exact=True)).to_be_visible()
            expect(brief).to_be_enabled()
        finally:
            (data / "release-slow").touch()
        old_id = "due-" + sha256(b"github.com/phase16-fixture/slow-project").hexdigest()[:32]
        wait_until(lambda: page.request.get(f"{base}/api/v1/workspace/projects/{old_id}").ok,
                   "The older API response did not complete after the newer report")
        expect(page.get_by_role("heading", name="fast-project", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="slow-project", exact=True)).to_have_count(0)

        query.fill(SYNTHETIC + "third-project")
        expect(brief).to_be_disabled()
        with page.expect_response(lambda res: res.url == base + "/api/v1/workspace/diligence") as third:
            start.click()
        checked = datetime.fromisoformat(third.value.json()["lastCheckedAt"])
        expect(page.get_by_role("heading", name="third-project", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="fast-project", exact=True)).to_have_count(0)
        with page.expect_download() as downloaded:
            brief.click()
        final_html = downloaded.value.path().read_text()
        assert "third-project" in final_html and "fast-project" not in final_html

        page.get_by_role("combobox", name="跟进状态").select_option("watching")
        toolbar = page.get_by_role("region", name="项目盯盘和跟进")
        expect(toolbar.get_by_role("status").filter(has_text="仅手动复测")).to_be_visible()
        page.locator("summary").filter(has_text="跟进与笔记").click()
        page.get_by_role("combobox", name="自动复测间隔").select_option("24")
        save.click()
        next_check = toolbar.locator("time").filter(has_text=re.compile(r"\d{2}:\d{2}"))
        expect(next_check).to_be_visible()
        assert datetime.fromisoformat(next_check.get_attribute("datetime")) == checked + timedelta(hours=24)
        pause = page.get_by_role("button", name="暂停复测", exact=True)
        resume = page.get_by_role("button", name="恢复复测", exact=True)
        pause.click()
        expect(toolbar.get_by_role("status").filter(has_text="已暂停复测")).to_be_visible()
        page.get_by_role("button", name="盯盘与异动", exact=True).click()
        tracked = page.get_by_role("list", name="盯盘池项目")
        expect(tracked.get_by_role("button", name=re.compile(r"third-project.*已暂停复测"))).to_be_visible()
        resume.click()
        expect(pause).to_be_visible()
        page.get_by_role("button", name="移出盯盘池", exact=True).click()
        expect(page.get_by_text(re.compile(r"盯盘池暂无项目"))).to_be_visible()
        page.reload()
        expect(nav.locator("button[aria-current='page']")).to_have_text("盯盘与异动")
        expect(page.get_by_role("heading", name="盯盘与异动台", exact=True)).to_be_visible()
        # A fresh navigation ignores both the prior session tab and legacy preferences.
        for previous in ("diligence", "folio"):
            page.evaluate("value => localStorage.setItem('pv_layout_v3', value)", previous)
            page.goto(base)
            open_diligence_from_discovery()
        page.evaluate("sessionStorage.setItem('pv_current_tab', 'unknown')")
        page.reload()
        open_diligence_from_discovery()
        assert not errors, errors
        browser.close()


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    backend = root / "backend"
    default_python = backend / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--backend-python", type=Path, default=default_python)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--chromium-arg", action="append", default=[])
    parser.add_argument("--dist", type=Path, default=root / "frontend" / "dist")
    args = parser.parse_args()
    dist = args.dist.absolute()
    if not (dist / "index.html").is_file():
        parser.error("Build frontend/dist before running this test.")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with TemporaryDirectory(prefix="proofvault-activity-ui-") as temp, subprocess.Popen(
        [str(args.backend_python.absolute()), "-c", ENGINE, str(dist), str(port)],
        cwd=backend,
        env={
            **os.environ, "PROOFVAULT_DATA_DIR": temp, "PROOFVAULT_WECHAT_EXPORTER_URL": "",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    ) as engine:
        try:
            localhost = build_opener(ProxyHandler({}))

            def ready():
                if engine.poll() is not None:
                    raise RuntimeError("Isolated engine exited before startup")
                try:
                    with localhost.open(base + "/api/v1/health", timeout=1) as response:
                        return response.status == 200
                except OSError:
                    return False

            wait_until(ready, "Isolated engine did not become ready")
            browser_flow(base, Path(temp), args.evidence, args.chromium, args.chromium_arg)
        finally:
            if engine.poll() is None:
                engine.terminate()
                engine.wait(timeout=5)
    print("Workspace browser passed: watch scheduling, guarded exports, dirty notes, unsupported link, reversed responses.")


if __name__ == "__main__":
    main()

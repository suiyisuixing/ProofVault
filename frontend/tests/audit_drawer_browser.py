"""Optional Chromium test. Run pnpm run build in frontend first.

Run from the repository root with a Python that has Playwright installed:
    python frontend/tests/audit_drawer_browser.py
The isolated engine uses backend/.venv, or pass --backend-python.
"""

import argparse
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
import httpx
import sys
import uvicorn
from app.main import create_app

def deny_external(request):
    raise AssertionError("Audit browser test attempted an external engine request")

app = create_app(ui_ticket="a" * 64, offline=True, enable_scheduler=False, web_dir=sys.argv[1],
                 outbound_transport=httpx.MockTransport(deny_external))
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), access_log=False)
"""


def browser_checks(base: str) -> None:
    with sync_playwright() as playwright:
        chromium = playwright.chromium
        override = os.environ.get("PROOFVAULT_TEST_CHROMIUM")
        args = ["--single-process", "--no-zygote", "--disable-gpu"] if override else []
        browser = chromium.launch(executable_path=override or chromium.executable_path, args=args)
        context = browser.new_context(viewport={"width": 1440, "height": 1000},
                                      permissions=["clipboard-read", "clipboard-write"])
        context.route("**/*", lambda route: route.continue_()
                      if urlsplit(route.request.url).netloc == urlsplit(base).netloc else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/#pv-ticket=" + "a" * 64)
        page.wait_for_function("!location.hash && !!sessionStorage.getItem('pv_write_session')")
        nav = page.get_by_role("navigation", name="主导航", exact=True)
        expect(nav.locator("button[aria-current='page']")).to_have_text("线索发现流")
        nav.get_by_role("button", name="项目与名单尽调", exact=True).click()
        expect(nav.locator("button[aria-current='page']")).to_have_text("项目与名单尽调")
        expect(page.get_by_role("heading", name="项目与名单穿透尽调")).to_be_visible()
        card = page.locator("article").filter(has=page.get_by_role("heading", name="Project Blackbox"))
        expect(card).to_be_visible()
        text = page.locator("main").inner_text()
        assert text.count("Project Blackbox") == 1 and text.count("Grand Prize") == 1
        assert "Autonomous data incident repair" in text
        page.get_by_role("button", name="设置与信源状态").click()
        expect(page.get_by_role("region", name="本机连接")).not_to_contain_text("实时库")
        page.get_by_role("button", name="关闭设置窗口").click()
        assert not re.search(r"\d{2}:\d{2}:\d{2}\.\d{6}|\b[a-f0-9]{64}\b|api\.github\.com|HTTP 200", card.inner_text())
        badge = card.get_by_role("button", name=re.compile(r"证据 .*本地快照"))
        badge.click()
        drawer = page.get_by_role("dialog", name="证据核对")
        expect(drawer).to_be_visible()
        sources = drawer.get_by_role("tab", name="采集凭证")
        claims = drawer.get_by_role("tab", name="声明对账")
        expect(drawer.get_by_role("row").filter(has_text="公开获奖发现")).to_be_focused()
        page.keyboard.press("Shift+Tab")
        panel = drawer.get_by_role("tabpanel")
        expect(panel).to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(claims).to_be_focused()
        claims.press("End")
        snapshot = drawer.get_by_role("tab", name="本地快照")
        expect(snapshot).to_be_focused()
        snapshot.press("Home")
        expect(claims).to_be_focused()
        expect(drawer.get_by_role("table")).to_be_visible()
        claims.press("ArrowRight")
        expect(sources).to_be_focused()
        sources.press("Tab")
        expect(panel).to_be_focused()
        page.set_viewport_size({"width": 375, "height": 720})
        for region in (drawer, panel):
            assert region.evaluate("element => element.scrollWidth <= element.clientWidth")
        proof = drawer.locator("li.pv-audit-card").first
        proof.get_by_role("button", name="复制 SHA-256").click()
        expect(proof.get_by_role("status")).to_have_text("已复制完整 SHA-256")
        assert re.fullmatch(r"[0-9a-f]{64}", page.evaluate("navigator.clipboard.readText()"))
        with page.expect_response(lambda response: response.url.startswith(base + "/api/v1/research/snapshots/")
                                  and "/preview?" in response.url) as request:
            proof.get_by_role("button", name="查看本地快照").click()
        assert request.value.ok
        expect(drawer.get_by_test_id("audit-snapshot-text")).to_contain_text("Project Blackbox")
        expect(snapshot).to_be_focused()
        assert panel.evaluate("element => element.scrollTop === 0 && element.scrollWidth <= element.clientWidth")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.keyboard.press("Escape")
        expect(drawer).not_to_be_visible()
        expect(badge).to_be_focused()
        assert not errors, errors
        browser.close()


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    backend = root / "backend"
    default_python = backend / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    parser = argparse.ArgumentParser(description="Test the audit drawer locally without external requests.")
    parser.add_argument("--backend-python", type=Path, default=default_python)
    args = parser.parse_args()
    dist = root / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        parser.error("Build frontend/dist with pnpm run build first.")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with TemporaryDirectory(prefix="proofvault-audit-browser-") as data, subprocess.Popen(
        [str(args.backend_python.absolute()), "-c", ENGINE, str(dist), str(port)],
        cwd=backend, env={**os.environ, "PROOFVAULT_DATA_DIR": data, "PROOFVAULT_WECHAT_EXPORTER_URL": "",
                          "PYTHONDONTWRITEBYTECODE": "1"},
    ) as engine:
        try:
            localhost = build_opener(ProxyHandler({}))
            deadline = monotonic() + 12
            while monotonic() < deadline and engine.poll() is None:
                try:
                    with localhost.open(base + "/api/v1/health", timeout=1) as health:
                        if health.status == 200:
                            break
                except OSError:
                    sleep(.1)
            else:
                raise RuntimeError("The isolated engine did not become ready.")
            browser_checks(base)
        finally:
            engine.terminate()
            engine.wait(timeout=5)
    print("Audit drawer browser test passed: evidence badge, keyboard, clipboard and loopback-only snapshot.")


if __name__ == "__main__":
    main()

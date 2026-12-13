"""Verify discovery, scoped Markdown and watch enrollment against an isolated engine.

Run frontend/tests/discovery_flow_browser.py after building frontend/dist.
Use --seed-only to check real ingest, archive and tracking APIs without a browser.
"""

from argparse import ArgumentParser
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


EARLIER = "2026-12-08"
LATEST = "2026-12-09"
TOOL = "验证记录器软件"
OTHER = "传统手工艺竹编作品"
NEW_TOOL = "证据分析台软件"

ENGINE = """
import sys

import httpx
import uvicorn
from fastapi.testclient import TestClient
from app.main import create_app

sys.path.insert(0, "tests")
sys.path.insert(0, "tests/phase05")
from test_archives_audit import MAIN, SECOND, html, local

dist, port, earlier, latest, tool, other, new_tool = sys.argv[1:]
crafts = "https://www.pku.edu.cn/projects/handicrafts"
pages = {
    SECOND: (tool, "验证记录器软件公开记录原文索引，逐句校对技术文档中的来源和引文。"),
    crafts: (other, "传统手工艺竹编作品记录竹材挑选、编织工序和手工成品展示。"),
    MAIN: (new_tool, "证据分析台软件展示数据分析流程，按文档来源归类并标注可核实的原句。"),
}

def replay(request):
    assert request.method == "GET" and str(request.url) in pages, request.url
    return html(*pages[str(request.url)])

now = local(earlier + "T12:00:00")
options = dict(offline=True, enable_scheduler=False, outbound_transport=httpx.MockTransport(replay),
               schedule_clock=lambda: now)
api = "/api/v1"
with TestClient(create_app(**options), base_url="http://127.0.0.1") as seed:
    seed.headers["X-ProofVault-Session"] = seed.app.state.write_token
    # The last run of the mixed day is hidden by the software filter.
    for stamp, url in [(earlier + "T12:00:00", SECOND), (earlier + "T12:07:00", crafts),
                       (latest + "T12:00:00", MAIN)]:
        now = local(stamp)
        saved = seed.post(api + "/projects/manual", json={"url": url})
        assert saved.status_code == 200, (url, saved.text)
    daily = api + "/archives/daily"
    listing = seed.get(daily).json()["items"]
    assert [(item["date"], item["projectCount"]) for item in listing] == [(latest, 1), (earlier, 2)], listing
    mixed = seed.get(daily + "/" + earlier).json()
    assert {card["softwareTrack"] for card in mixed["articles"]} == {"software", "other"}
    assert other in mixed["markdown"] and crafts in mixed["markdown"]
    filtered = seed.get(daily + "/" + earlier, params={"softwareOnly": "true"}).json()
    assert len(filtered["articles"]) == 1 and tool in filtered["articles"][0]["title"]
    assert tool in filtered["markdown"] and other not in filtered["markdown"] and crafts not in filtered["markdown"]
    project = api + "/workspace/projects/" + filtered["articles"][0]["id"]
    entry = seed.get(project).json()
    assert entry["title"] == tool and not entry["watching"], entry
    # Keep a different project in the pool so merely opening its default row cannot pass.
    existing_id = listing[0]["projectIds"][0]
    existing = seed.patch(api + "/workspace/projects/" + existing_id + "/tracking", json={"watching": True})
    assert existing.status_code == 200 and existing.json()["title"] == new_tool and existing.json()["watching"]
    if not dist:
        added = seed.patch(project + "/tracking", json={"watching": True})
        assert added.status_code == 200 and added.json()["watching"] and seed.get(project).json()["watching"]
        assert {item["id"] for item in seed.get(api + "/workspace/watchlist").json()["items"]} == {entry["id"], existing_id}
        print("Discovery fixtures passed: two dates, mixed disciplines, filtered Markdown, project GET and PATCH.")

if dist:
    uvicorn.run(create_app(web_dir=dist, ui_ticket="a" * 64, **options), host="127.0.0.1", port=int(port), access_log=False)
"""


def browser_flow(base: str, evidence: Path | None, executable: Path | None, args: list[str]) -> None:
    with sync_playwright() as playwright:
        chromium = playwright.chromium
        browser = chromium.launch(executable_path=executable or chromium.executable_path, args=args)
        context = browser.new_context(viewport={"width": 1440, "height": 1050})
        external = []

        def local_only(route):
            url = urlsplit(route.request.url)
            if url.scheme == "http" and url.netloc == urlsplit(base).netloc:
                route.continue_()
            else:
                external.append(route.request.url)
                route.abort()

        context.route("**/*", local_only)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        api = base + "/api/v1"
        daily = api + "/archives/daily"
        mixed = page.request.get(daily + "/" + EARLIER).json()
        tech = next(card for card in mixed["articles"] if card["softwareTrack"] == "software")
        hidden = next(card for card in mixed["articles"] if card["softwareTrack"] == "other")
        project = api + "/workspace/projects/" + tech["id"]
        entry = page.request.get(project).json()
        assert entry["title"] == TOOL and not entry["watching"]
        page.goto(base + "/#pv-ticket=" + "a" * 64)
        page.wait_for_function("!location.hash && !!sessionStorage.getItem('pv_write_session')")
        nav = page.get_by_role("navigation", name="主导航", exact=True)
        expect(nav.get_by_role("button")).to_have_text(["线索发现流", "项目与名单尽调", "盯盘与异动"])
        discovery = page.get_by_role("navigation", name="线索发现视图", exact=True)
        expect(discovery.get_by_role("button")).to_have_text(["每日内容", "全网与库内搜索", "GitHub 实时排行榜"])
        expect(discovery.locator("button[aria-pressed='true']")).to_have_text("每日内容")
        more = page.get_by_role("button", name="更多筛选")
        more.click()
        expect(page.get_by_text("早期投研模式", exact=True)).to_be_visible()
        page.get_by_role("button", name="收起筛选").click()
        expect(nav.locator("button[aria-current='page']")).to_have_text("线索发现流")
        cards = page.locator("main article")
        expect(page.get_by_role("heading", name=re.compile(LATEST + r".*每日内容"))).to_be_visible()
        expect(cards.first).to_contain_text(NEW_TOOL)
        # A local lookup never submits an online query, even from the shared input.
        expect(page.get_by_role("searchbox")).to_have_count(1)
        purpose = page.get_by_role("combobox", name="搜索用途")
        expect(purpose).to_have_value("local")
        expect(purpose.locator('option[value="combined"]')).to_be_disabled()
        search = page.get_by_role("searchbox", name="库内搜索关键词")
        search.fill(TOOL)
        search.press("Enter")
        expect(page.get_by_role("searchbox", name="关键词")).to_have_value(TOOL)
        expect(page.get_by_text(TOOL, exact=True).first).to_be_visible()
        discovery.get_by_role("button", name="每日内容").click()
        purpose.select_option("diligence")
        query = page.get_by_role("searchbox", name="快速尽调项目名称或链接")
        query.fill(NEW_TOOL)
        query.press("Enter")
        expect(page.get_by_role("searchbox", name="项目名称或公开链接")).to_have_value(NEW_TOOL)
        nav.get_by_role("button", name="线索发现流", exact=True).click()
        expect(cards.first).to_contain_text(NEW_TOOL)
        for width in (320, 375):
            page.set_viewport_size({"width": width, "height": 812})
            expect(page.get_by_role("button", name="历史日期")).to_be_visible()
            for button in nav.get_by_role("button").all():
                expect(button).to_be_in_viewport(ratio=0.99)
        page.set_viewport_size({"width": 1440, "height": 1050})

        page.get_by_role("button", name=re.compile(EARLIER)).click()
        daily_heading = page.get_by_role("heading", name=re.compile(EARLIER + r".*每日内容"))
        expect(daily_heading).to_be_visible()
        expect(cards).to_have_count(1)
        expect(cards.first).to_contain_text(TOOL)
        expect(cards.first).not_to_contain_text(OTHER)
        more.click()
        page.get_by_role("checkbox", name="显示全学科原始记录").check()
        expect(cards).to_have_count(2)
        page.get_by_role("button", name="收起筛选").click()
        page.get_by_role("button", name="清除筛选").click()
        expect(cards).to_have_count(1)
        expect(cards.first).not_to_contain_text(OTHER)
        with page.expect_response(lambda res: res.url == project + "/tracking" and res.request.method == "PATCH") as patch:
            cards.first.get_by_role("button", name="加入盯盘池", exact=True).click()
        assert patch.value.ok and patch.value.json()["watching"]
        watched = cards.first.get_by_role("button", name="已在盯盘池", exact=True)
        expect(watched).to_be_visible()
        assert page.request.get(project).json()["watching"]
        watchlist = page.request.get(api + "/workspace/watchlist").json()["items"]
        assert {item["title"] for item in watchlist} == {TOOL, NEW_TOOL}
        if evidence:
            evidence.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=evidence / "discovery-watched.png", full_page=True)

        with page.expect_response(lambda res: res.url == project and res.request.method == "GET") as opened:
            cards.first.get_by_role("button", name="项目尽调", exact=True).click()
        assert opened.value.ok and opened.value.json()["id"] == tech["id"]
        expect(nav.locator("button[aria-current='page']")).to_have_text("项目与名单尽调")
        expect(page.get_by_role("searchbox", name="项目名称或公开链接")).to_have_value(entry["query"])
        nav.get_by_role("button", name="线索发现流", exact=True).click()
        expect(daily_heading).to_be_visible()
        expect(cards).to_have_count(1)
        expect(cards.first).to_contain_text(TOOL)
        with page.expect_download(timeout=8000) as download:
            page.get_by_role("button", name="保存 .md", exact=True).click()
        markdown = download.value.path().read_text(encoding="utf-8-sig")
        assert EARLIER in markdown and TOOL in markdown and tech["primaryUrl"] in markdown
        assert OTHER not in markdown and NEW_TOOL not in markdown
        assert hidden["primaryUrl"] and hidden["primaryUrl"] not in markdown
        expect(watched).to_be_visible()
        if evidence:
            page.screenshot(path=evidence / "discovery-return.png", full_page=True)
        watched.click()
        expect(nav.locator("button[aria-current='page']")).to_have_text("盯盘与异动")
        pool = page.get_by_role("list", name="盯盘池项目")
        expect(pool.get_by_role("button")).to_have_count(2)
        expect(pool.locator("button[aria-pressed='true']")).to_contain_text(TOOL)
        expect(page.get_by_role("heading", name=TOOL, exact=True)).to_be_visible()
        nav.get_by_role("button", name="线索发现流", exact=True).click()
        expect(daily_heading).to_be_visible()
        expect(cards.first).to_contain_text(TOOL)
        # Only the desktop host sends these events. Use the isolated engine here.
        page.add_init_script("window.__PROOFVAULT_MACOS__ = true")
        page.emulate_media(color_scheme="dark", reduced_motion="reduce")
        page.reload()
        root = page.locator("html")
        expect(root).to_have_attribute("data-theme", "abyssal-emerald")
        expect(cards.first).to_contain_text(NEW_TOOL)
        assert page.evaluate("localStorage.getItem('pv_theme')") == "system"

        def menu(command: str):
            page.evaluate("action => window.dispatchEvent(new CustomEvent('proofvault:command', {detail:action}))", command)

        menu("search")
        expect(search).to_be_focused()
        search.fill("尚未提交")
        dates = page.get_by_role("complementary", name="历史归档")
        menu("sidebar")
        expect(dates).to_be_hidden()
        menu("sidebar")
        expect(dates).to_be_visible()
        latest = dates.get_by_role("button", name=re.compile(LATEST))
        latest.focus()
        latest.press("ArrowDown")
        earlier = dates.get_by_role("button", name=re.compile(EARLIER))
        expect(earlier).to_be_focused()
        expect(latest).to_have_attribute("aria-pressed", "true")
        earlier.press("Enter")
        expect(daily_heading).to_be_visible()
        with page.expect_response(lambda res: res.url.startswith(daily) and res.request.method == "GET"):
            menu("refresh")
        expect(search).to_have_value("尚未提交")
        expect(cards.first).to_contain_text(TOOL)
        expect(daily_heading).to_be_visible()
        if evidence:
            page.screenshot(path=evidence / "discovery-dark.png")
        menu("settings")
        appearance = page.get_by_role("combobox", name="外观")
        expect(appearance).to_have_value("system")
        menu("sidebar")
        assert page.locator("#daily-dates").count() == 1
        appearance.select_option("obsidian-cobalt")
        page.emulate_media(color_scheme="light")
        expect(root).to_have_attribute("data-theme", "obsidian-cobalt")
        appearance.select_option("system")
        expect(root).to_have_attribute("data-theme", "daylight-archival")
        page.keyboard.press("Escape")
        expect(appearance).to_be_hidden()
        expect(search).to_have_value("尚未提交")
        for width in (980, 1141, 1280):
            page.set_viewport_size({"width": width, "height": 730})
            expect(page.get_by_role("button", name="设置与信源状态")).to_be_in_viewport(ratio=0.99)
            assert page.locator("header.executive-header").evaluate("el => el.scrollWidth <= el.clientWidth")
            assert page.locator("main").evaluate("el => el.scrollWidth <= el.clientWidth")
        assert not errors, errors
        assert not external, external
        browser.close()


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    backend = root / "backend"
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--backend-python", type=Path, default=backend / ".venv" /
                        ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    parser.add_argument("--dist", type=Path, default=root / "frontend/dist")
    parser.add_argument("--seed-only", action="store_true")
    parser.add_argument("--evidence", type=Path, default=os.environ.get("PROOFVAULT_TEST_EVIDENCE") or None)
    parser.add_argument("--chromium", type=Path, default=os.environ.get("PROOFVAULT_TEST_CHROMIUM") or None)
    parser.add_argument("--chromium-arg", action="append", default=[])
    args = parser.parse_args()
    if not args.seed_only and not (args.dist / "index.html").is_file():
        parser.error("Build frontend/dist before running the browser flow.")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    command = [str(args.backend_python.absolute()), "-c", ENGINE, "" if args.seed_only else str(args.dist.absolute()),
               str(port), EARLIER, LATEST, TOOL, OTHER, NEW_TOOL]
    with TemporaryDirectory(prefix="proofvault-discovery-ui-") as temp:
        env = {**os.environ, "PROOFVAULT_DATA_DIR": temp, "PROOFVAULT_WECHAT_EXPORTER_URL": "",
               "PYTHONDONTWRITEBYTECODE": "1", "TZ": "Asia/Shanghai"}
        if args.seed_only:
            subprocess.run(command, cwd=backend, env=env, check=True)
            return
        with subprocess.Popen(command, cwd=backend, env=env) as engine:
            try:
                localhost = build_opener(ProxyHandler({}))
                deadline = monotonic() + 20
                while monotonic() < deadline and engine.poll() is None:
                    try:
                        with localhost.open(base + "/api/v1/health", timeout=1) as response:
                            if response.status == 200:
                                break
                    except OSError:
                        sleep(.1)
                else:
                    raise RuntimeError("The isolated discovery engine did not become ready.")
                browser_flow(base, args.evidence, args.chromium, args.chromium_arg)
            finally:
                if engine.poll() is None:
                    engine.terminate()
                    engine.wait(timeout=5)
    print("Discovery browser passed: daily archives, watch enrollment, project handoff, return and scoped Markdown.")


if __name__ == "__main__":
    main()

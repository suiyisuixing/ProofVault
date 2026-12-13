"""Exercise batch decisions, retries, watch enrollment and offline export in Chromium."""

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

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = ["ProofVault", "ClassNote", "校园二手交易小程序", "开源代码审查工具"]

ENGINE = """
import sys

import httpx
import uvicorn
from app.main import create_app

sys.path.insert(0, 'tests')
sys.path.insert(0, 'tests/phase16')
from batch_fixtures import BlackboxReplay


replay = BlackboxReplay()
app = create_app(
    ui_ticket="a" * 64,
    offline=True, enable_scheduler=False, web_dir=sys.argv[1],
    outbound_transport=httpx.MockTransport(replay),
    schedule_clock=lambda: replay.observed_at,
)

@app.get('/api/v1/_test/replay')
def replay_state():
    return {'rows': replay.award_rows,
            'requests': sum(n for (_, path), n in replay.hits.items() if path.startswith('/software/'))}

@app.post('/api/v1/_test/replay')
def set_replay(offline: bool):
    replay.offline = offline
    return {}

with replay.frozen_clock():
    uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[2]), access_log=False)
"""


def checks(base: str, folder: Path) -> None:
    with sync_playwright() as playwright:
        override = os.environ.get("PROOFVAULT_TEST_CHROMIUM")
        args = ["--single-process", "--no-zygote", "--disable-gpu"] if override else []
        browser = playwright.chromium.launch(
            executable_path=override or playwright.chromium.executable_path,
            args=args,
        )
        context = browser.new_context(viewport={"width": 1440, "height": 1050})
        def isolated_request(route):
            target = urlsplit(route.request.url)
            if target.scheme == "file" or target.netloc == urlsplit(base).netloc:
                route.continue_()
            else:
                route.abort()

        context.route("**/*", isolated_request)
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
        page.get_by_role("button", name="获奖名单批量尽调").click()
        input_box = page.get_by_role("textbox", name="粘贴获奖名单")
        go = page.get_by_role("button", name="开始批量穿透尽调")
        table = page.get_by_role("table", name="名单穿透核验总表")
        replay = page.request.get(base + "/api/v1/_test/replay").json()
        batch_api = base + "/api/v1/workspace/batches"

        input_box.fill("\n".join(UNKNOWN))
        page.get_by_role("button", name="单项目尽调", exact=True).click()
        expect(input_box).not_to_be_visible()
        page.get_by_role("button", name="获奖名单批量尽调").click()
        expect(input_box).to_have_value("\n".join(UNKNOWN))
        with page.expect_response(lambda response: response.url == batch_api and response.request.method == "POST") as submitted:
            go.click()
        unknown_id = submitted.value.json()["id"]
        for label in UNKNOWN:
            expect(table.get_by_role("button", name=label, exact=True)).to_be_visible()
        expect(page.get_by_role("button", name=re.compile(r"分类未知\s*4"))).to_be_visible()
        expect(table.get_by_text("奖项 · 未检查").first).to_be_visible()
        table.get_by_role("button", name=UNKNOWN[0], exact=True).click()
        page.get_by_label("项目分类").select_option("software")
        with page.expect_response(lambda response: response.url.endswith(f"/{unknown_id}/retry")) as rechecked:
            page.get_by_role("button", name="重新核验此行").click()
        row_retry = rechecked.value.json()
        assert row_retry["rows"][0]["softwareTrack"] == "software"
        expect(go).to_be_enabled(timeout=12_000)
        assert page.request.get(batch_api + "/" + unknown_id).json()["rows"][0]["softwareTrack"] == "unknown"

        on = page.request.post(base + "/api/v1/_test/replay?offline=true")
        assert on.ok, (on.status, on.text())
        input_box.fill("\n".join(replay["rows"]))
        with page.expect_response(lambda response: response.url == batch_api and response.request.method == "POST") as submitted:
            go.click()
        failed_id = submitted.value.json()["id"]
        retry = page.get_by_role("button", name="仅重试失败项")
        expect(retry).to_be_enabled(timeout=12_000)
        failed = page.request.get(batch_api + "/" + failed_id).json()
        assert failed["status"] == "done" and failed["totals"]["failed"] == 2
        # A new click from the same history item must not reuse its failed child.
        history = page.get_by_role("combobox", name="批次历史")
        with page.expect_response(lambda response: response.url.endswith(f"/{failed_id}/retry")) as first_retry:
            retry.click()
        failed_child = first_retry.value.json()["id"]
        expect(history).to_have_value(failed_child)
        expect(retry).to_be_enabled(timeout=12_000)
        assert page.request.get(batch_api + "/" + failed_child).json()["totals"]["failed"] == 2
        history.select_option(failed_id)
        expect(history).to_have_value(failed_id)
        expect(retry).to_be_enabled()
        assert page.request.post(base + "/api/v1/_test/replay?offline=false").ok
        before = page.request.get(base + "/api/v1/_test/replay").json()["requests"]
        with page.expect_response(lambda response: response.url.endswith(f"/{failed_id}/retry")) as retried:
            retry.click()
        fixed_id = retried.value.json()["id"]
        assert fixed_id not in {failed_id, failed_child}
        expect(table.get_by_text("奖项 · 匹配", exact=True)).to_be_visible(timeout=12_000)
        assert page.request.get(base + "/api/v1/_test/replay").json()["requests"] > before
        fixed = page.request.get(batch_api + "/" + fixed_id).json()
        totals = fixed["totals"]
        assert (totals["independentProjects"], totals["verifiedRepositories"], totals["awardMatches"],
                totals["awaitingReview"]) == (1, 1, 1, 1), totals
        assert page.request.get(batch_api + "/" + failed_id).json()["totals"]["failed"] == 2
        wrong = table.get_by_role("row").filter(has_text="测试赛事甲")
        correct = table.get_by_role("row").filter(has_text="Grand Prize")
        expect(wrong.get_by_text("奖项 · 证据不足", exact=True)).to_be_visible()
        expect(wrong).to_contain_text(fixed["rows"][0]["awardClaim"]["reason"])
        expect(wrong).to_contain_text("赛后活动 · 未检查")
        expect(wrong).not_to_contain_text(re.compile("赛后曾有开发记录|赛后近期有多周提交|仅观测到赛前"))
        expect(correct).to_contain_text("赛后曾有开发记录")
        wrong.get_by_role("button", name="Project Blackbox", exact=True).click()
        details = page.get_by_role("region", name="项目核验结论")
        expect(details).to_contain_text("赛后活动 · 未检查")
        discovery = details.get_by_role("region", name="独立发现")
        expect(discovery.get_by_role("heading", name=re.compile("独立发现.*Grand Prize"))).to_be_visible()
        expect(discovery).to_contain_text("赛后曾有开发记录")
        wrong.get_by_role("button", name="Project Blackbox", exact=True).click()
        wrong.get_by_role("button", name=re.compile("证据")).click()
        drawer = page.get_by_role("dialog", name="审计与溯源铁证")
        claim = drawer.get_by_role("row").filter(has_text="输入奖项")
        expect(claim.get_by_text("证据不足", exact=True)).to_be_visible()
        expect(claim).to_contain_text("测试赛事甲")
        assert claim.locator(".pv-audit-verified").count() == 0
        activity = drawer.get_by_role("row").filter(has=page.get_by_text("赛后开发活动", exact=True))
        expect(activity.get_by_text("未检查", exact=True)).to_be_visible()
        expect(drawer.get_by_text(re.compile("^独立发现.*Grand Prize.*赛后开发活动$"))).to_be_visible()
        page.keyboard.press("Escape")
        expect(drawer).not_to_be_visible()

        with page.expect_download() as downloaded:
            page.get_by_role("button", name="导出批量简报").click()
        html_file = folder / "batch.html"
        downloaded.value.save_as(html_file)
        html_api = page.request.get(batch_api + "/" + fixed_id + "/brief").json()
        assert html_file.read_text() == html_api["content"]
        context.set_offline(True)
        local = context.new_page()
        outbound = []
        local.on("request", lambda request: outbound.append(request.url)
                 if urlsplit(request.url).scheme in {"http", "https"} else None)
        local.goto(html_file.as_uri())
        expect(local.get_by_text("测试赛事甲", exact=False).first).to_be_visible()
        first_row = local.locator("tbody").first.locator("tr").first
        expect(first_row).to_contain_text("测试赛事甲")
        expect(first_row).not_to_contain_text("赛后曾有开发记录")
        expect(local.get_by_role("heading", name="执行摘要")).to_be_visible()
        assert not outbound, outbound
        local.close()
        context.set_offline(False)

        correct.get_by_role("checkbox").check()
        expect(page.get_by_role("button", name=re.compile("将所选"))).to_be_visible()
        correct.get_by_role("button", name="Project Blackbox", exact=True).click()
        page.get_by_label("官方来源（可选）").fill("https://devpost.com/software/synthetic-change")
        assert page.request.post(base + "/api/v1/_test/replay?offline=true").ok
        page.get_by_role("button", name="重新核验此行").click()
        expect(correct).to_contain_text("奖项 · 采集失败", timeout=12_000)
        expect(correct.get_by_role("checkbox")).to_have_count(0)
        expect(correct.get_by_role("combobox")).to_have_count(0)
        expect(page.get_by_role("button", name=re.compile("将所选"))).to_have_count(0)
        assert page.request.post(base + "/api/v1/_test/replay?offline=false").ok
        history.select_option(fixed_id)
        expect(correct).to_contain_text("赛后曾有开发记录")
        expect(wrong).to_contain_text("赛后活动 · 未检查")
        expect(wrong).not_to_contain_text("赛后曾有开发记录")
        row = table.get_by_role("row").filter(has_text="奖项 · 匹配")
        follow = row.get_by_role("combobox", name=re.compile("跟进状态"))
        follow.select_option("watching")
        expect(follow).to_have_value("watching")
        expect(history.locator(f'option[value="{unknown_id}"]')).to_have_count(1)
        expect(history.locator(f'option[value="{failed_id}"]')).to_have_count(1)
        page.get_by_role("button", name="盯盘与异动", exact=True).click()
        my_watch = page.get_by_role("list", name="盯盘池项目")
        expect(my_watch.get_by_text("Project Blackbox", exact=True)).to_be_visible()
        expect(my_watch.get_by_text("仅手动复测", exact=True)).to_be_visible()
        assert not errors, errors
        browser.close()


def main() -> None:
    backend = ROOT / "backend"
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with TemporaryDirectory(prefix="pv16-batch-ui-") as temporary:
        folder = Path(temporary)
        environment = {**os.environ, "PROOFVAULT_DATA_DIR": str(folder / "data"),
                       "PYTHONDONTWRITEBYTECODE": "1", "PROOFVAULT_WECHAT_EXPORTER_URL": ""}
        process = subprocess.Popen(
            [str(backend / ".venv/bin/python"), "-c", ENGINE, str(ROOT / "frontend/dist"), str(port)],
            cwd=backend, env=environment,
        )
        try:
            opener = build_opener(ProxyHandler({}))
            deadline = monotonic() + 12
            while monotonic() < deadline and process.poll() is None:
                try:
                    with opener.open(base + "/api/v1/health", timeout=1) as result:
                        if result.status == 200:
                            break
                except OSError:
                    sleep(.1)
            else:
                raise RuntimeError("isolated ProofVault server did not start")
            checks(base, folder)
        finally:
            process.terminate()
            process.wait(timeout=8)
    print("Chromium batch checks passed: wrong award, unknown rows, retry, history, watch and offline HTML.")


if __name__ == "__main__":
    main()

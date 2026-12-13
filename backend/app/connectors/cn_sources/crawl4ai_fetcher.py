"""Bounded rendering for public pages that are empty without JavaScript."""

import asyncio
import base64
import json
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from app.config import Settings, validate_http_endpoint
from app.fetching import (
    MAX_BYTES, RENDER_POLICY_HEADERS, USER_AGENT, FetchError, FetchedDocument, PublicFetcher,
    open_fetcher, validate_fetch_target,
)
from app.provenance_gate import ProvenanceError, iso_utc

RENDERER_MODULE = "app.connectors.cn_sources.crawl4ai_fetcher"
HTML_TYPES = {"text/html", "application/xhtml+xml"}
RENDER_SLOTS = BoundedSemaphore(2)
RESOURCE_TYPES = {"document", "script", "stylesheet", "xhr", "fetch"}
PUBLIC_RENDER_SITES = {
    "tianchi.aliyun.com": ("aliyun.com", "alicdn.com", "aliyuncs.com", "alibabacloud.com"),
    "datafountain.cn": ("datafountain.cn", "cdn.bootcdn.net", "cdn.jsdelivr.net"),
    "aistudio.baidu.com": ("baidu.com", "bdstatic.com", "bcebos.com"),
    "challenge.xfyun.cn": ("xfyun.cn", "iflytek.com"),
    "mp.weixin.qq.com": ("weixin.qq.com", "qpic.cn", "weixinbridge.com"),
    "juejin.cn": ("juejin.cn", "juejin.im", "byteimg.com", "bytecdn.cn"),
    "zhihu.com": ("zhihu.com", "zhimg.com"),
    "saikr.com": ("saikr.com",),
}
BLOCKED_TITLES = ("安全验证", "访问受限", "请在微信客户端打开", "access denied", "just a moment", "captcha")


@dataclass(frozen=True)
class RenderedDocument:
    document: FetchedDocument
    markdown: str
    elapsed_ms: int


def matches_host(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def render_site(url: str) -> tuple[str, ...]:
    try:
        parts = validate_fetch_target(url)
        if parts.port not in {None, 80, 443}:
            return ()
        return next((resources for host, resources in PUBLIC_RENDER_SITES.items()
                     if matches_host(parts.hostname, host)), ())
    except (FetchError, ProvenanceError):
        return ()


def page_content(document: FetchedDocument) -> tuple[str, bool, bool]:
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    blocked = any(marker in title for marker in BLOCKED_TITLES)
    scripts = soup.select_one("script[src],script[type=module]") is not None
    for element in soup.select("head,script,style,noscript,template,header,nav,footer"):
        element.decompose()
    mount = soup.select_one("#app, #root, #__next, #__nuxt, #app-root")
    content = mount if mount is not None else soup.select_one("main, article") or soup.body or soup
    return content.get_text(" ", strip=True), scripts, blocked


def should_render(document: FetchedDocument) -> bool:
    if document.http_code != 200 or document.content_type not in HTML_TYPES or not render_site(document.url):
        return False
    visible, scripts, blocked = page_content(document)
    return scripts and not blocked and len(visible) < 180


def renderer_python() -> Path | None:
    if getattr(sys, "frozen", False):
        configured = os.environ.get("PROOFVAULT_CRAWL4AI_PYTHON")
        if not configured:
            return None
        candidate = Path(configured).expanduser()
    else:
        candidate = Path(sys.executable)
    return candidate if candidate.is_absolute() and os.access(candidate, os.X_OK) else None


def renderer_available() -> bool:
    executable = renderer_python()
    if executable is None:
        return False
    installed = executable.parent.parent / "lib"
    package_dirs = ([installed / "site-packages"] if os.name == "nt" else
                    list(installed.glob("python*/site-packages")))
    if not any((directory / "crawl4ai" / "__init__.py").is_file() for directory in package_dirs):
        return False
    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if browsers == "0":
        directories = [directory / "playwright/driver/package/.local-browsers" for directory in package_dirs]
    elif browsers:
        directories = [Path(browsers).expanduser()]
    elif os.name == "nt":
        profile = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        directories = [profile / "ms-playwright"]
    else:
        directories = [Path.home() / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "ms-playwright"]
    return any(any(directory.glob("chromium-*/INSTALLATION_COMPLETE"))
               or any(directory.glob("chromium_headless_shell-*/INSTALLATION_COMPLETE")) for directory in directories)


def worker_env(cache_dir: str) -> dict[str, str]:
    allowed = ("HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "TZ", "PLAYWRIGHT_BROWSERS_PATH",
               "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP")
    return {**{key: os.environ[key] for key in allowed if key in os.environ},
            "CRAWL4AI_CHROMIUM_SANDBOX": "true", "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "CRAWL4_AI_BASE_DIRECTORY": cache_dir, "PYTHON_DOTENV_DISABLED": "1",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def stop_renderer(process: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            system_root = Path(os.environ["SYSTEMROOT"])
            subprocess.run(
                [system_root / "System32" / "taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=True,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except (OSError, subprocess.SubprocessError):
        if process.poll() is None:
            process.kill()


def render_public_page(url: str, *, timeout: float = 12, initial: FetchedDocument | None = None,
                       fetcher: PublicFetcher | None = None) -> RenderedDocument:
    if not render_site(url):
        raise FetchError("该地址不在公开赛事与社区的动态渲染范围内")
    executable = renderer_python()
    if executable is None:
        raise FetchError("未配置 Crawl4AI 后端环境")
    if initial is not None and (initial.url != url or not should_render(initial)):
        raise FetchError("来源已能用轻量抓取处理")
    if not RENDER_SLOTS.acquire(blocking=False):
        raise FetchError("动态渲染达到并发上限")
    try:
        proxy = ""
        if fetcher is not None:
            proxy = validate_http_endpoint(fetcher.outbound_proxy, proxy=True)
            if fetcher.check_proxy_targets and not proxy:
                raise FetchError("渲染器未取得已配置的代理地址")
            timeout = min(timeout, fetcher.timeout, fetcher.deadline - monotonic())
        if timeout < 1:
            raise FetchError("Crawl4AI 动态渲染超时")
        timeout = min(45, timeout)
        initial_data = ({**asdict(initial), "body": base64.b64encode(initial.body).decode("ascii")}
                        if initial is not None else None)
        # Only forward the effective, credential-free network parameters over stdin.
        request = json.dumps({
            "url": url, "timeout": timeout, "outbound_proxy": proxy, "initial": initial_data,
        }).encode("utf-8")
        backend = Path(__file__).resolve().parents[3]
        if getattr(sys, "frozen", False):
            backend = executable.parent.parent.parent
        with tempfile.TemporaryDirectory(prefix="proofvault-render-") as cache_dir, subprocess.Popen(
            [str(executable), "-B", "-m", RENDERER_MODULE], cwd=backend, env=worker_env(cache_dir),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        ) as process:
            try:
                stdout, _ = process.communicate(request, timeout=timeout)
            except subprocess.TimeoutExpired:
                stop_renderer(process)
                try:
                    process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    # An independently closed browser child may keep the output pipe open.
                    pass
                raise FetchError("Crawl4AI 动态渲染超时") from None
        data = json.loads(stdout)
        if "error" in data:
            raise FetchError(data["error"], status_code=data.get("status"))
        document = decode_document(data["document"])
        return RenderedDocument(document, data["markdown"], data["elapsed_ms"])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, FetchError):
            raise
        raise FetchError("Crawl4AI 渲染进程不可用") from None
    finally:
        RENDER_SLOTS.release()


def decode_document(fields: dict) -> FetchedDocument:
    headers = tuple((name, value) for name, value in fields.get("response_headers", ())
                    if name in RENDER_POLICY_HEADERS)
    return FetchedDocument(**{**fields, "body": base64.b64decode(fields["body"], validate=True),
                              "response_headers": headers})


def check_robots(fetcher: PublicFetcher, url: str) -> None:
    parts = urlsplit(url)
    robot_url = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    try:
        rules = fetcher.fast_requests(connect=1, read=1).limited(1.5).get(robot_url)
    except FetchError as error:
        if error.status_code in {401, 403, 429}:
            raise FetchError("来源拒绝自动抓取", status_code=error.status_code) from None
        return
    if len(rules.body) > 256 * 1024:
        raise FetchError("来源 robots.txt 超出安全大小限制")
    parser = RobotFileParser()
    parser.parse(rules.body.decode("utf-8", "replace").splitlines())
    if not parser.can_fetch(USER_AGENT, url):
        raise FetchError("来源 robots.txt 不允许自动抓取")


async def crawl_with_intercept(url: str, initial: FetchedDocument,
                               fetcher: PublicFetcher, seconds: float) -> RenderedDocument:
    # Import the renderer only in its venv subprocess. PyInstaller keeps the primary engine lightweight.
    # Local skills and user secrets are never passed to the independent renderer process.
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        from importlib import import_module
        kit = import_module("crawl4ai")
    scope = render_site(url)
    started = monotonic()
    parsed = urlsplit(url)
    primary_url = urlunsplit(parsed._replace(fragment=""))
    docs = 0
    total_bytes = 0
    route_slots = asyncio.Semaphore(5)

    async def guarded_fetch(route) -> None:
        nonlocal docs, total_bytes
        request = route.request
        try:
            parts = validate_fetch_target(request.url)
            permitted = any(matches_host(parts.hostname, domain) for domain in scope)
            if (not permitted or parts.port not in {None, 80, 443} or request.method != "GET"
                or request.resource_type not in RESOURCE_TYPES or docs >= 55):
                await route.abort()
                return
            docs += 1
            if request.url == primary_url:
                response = initial
            else:
                def same_origin(target: str) -> bool:
                    candidate = urlsplit(target)
                    return (candidate.scheme, candidate.netloc) == (parts.scheme, parts.netloc)

                async with route_slots:
                    response = await asyncio.to_thread(fetcher.scoped(same_origin).get, request.url)
            total_bytes += len(response.body)
            if total_bytes > 18 * 1024 * 1024:
                await route.abort()
                return
            content_type = response.content_type
            if response.encoding:
                content_type += f"; charset={response.encoding}"
            headers = {**dict(response.response_headers), "content-type": content_type, "cache-control": "no-store"}
            await route.fulfill(status=response.http_code, headers=headers, body=response.body)
        except (FetchError, ProvenanceError):
            await route.abort()

    async def setup(page, context, **_):
        await context.route("**/*", guarded_fetch)
        await context.route_web_socket("**/*", lambda websocket: websocket.close())
        return page

    browser = kit.BrowserConfig(
        browser_type="chromium", headless=True, verbose=False, ignore_https_errors=False,
        user_agent=USER_AGENT, enable_stealth=False, accept_downloads=False,
        extra_args=[
            "--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>", "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--dns-prefetch-disable",
            "--enable-blink-features=AutomationControlled",
        ],
    )
    config = kit.CrawlerRunConfig(
        cache_mode=kit.CacheMode.BYPASS, wait_until="domcontentloaded", verbose=False,
        page_timeout=max(500, int(seconds * 1000)), wait_for_timeout=max(400, min(4_500, int(seconds * 600))),
        wait_for="js:() => (document.querySelector('#app,#root,#__next,#__nuxt,main,article') || document.body).innerText.trim().length >= 180",
        delay_before_return_html=0.2, word_count_threshold=0, simulate_user=False,
        override_navigator=False, magic=False, check_robots_txt=False,
    )
    with redirect_stdout(sys.stderr):
        async with kit.AsyncWebCrawler(config=browser) as crawler:
            crawler.crawler_strategy.set_hook("on_page_context_created", setup)
            try:
                result = await crawler.arun(url, config=config)
            except Exception:
                raise FetchError("Crawl4AI 无法完成公开页面渲染") from None
    if not result.success or not result.html or result.status_code != 200:
        raise FetchError("Crawl4AI 未获取可用页面", status_code=result.status_code)
    final_url = result.redirected_url or url
    redirected = urlsplit(final_url)
    if not render_site(final_url) or (redirected.scheme, redirected.netloc) != (parsed.scheme, parsed.netloc):
        raise FetchError("渲染页面跳到了其他来源")
    body = result.html.encode("utf-8")
    if len(body) > MAX_BYTES:
        raise FetchError("渲染后正文超过大小限制")
    rendered = FetchedDocument(final_url, body, "text/html", "utf-8", result.status_code,
                               "Crawl4AI 已渲染", iso_utc(datetime.now(UTC)))
    before, _, _ = page_content(initial)
    after, _, blocked = page_content(rendered)
    if blocked or len(after) < max(120, len(before) + 50):
        raise FetchError("渲染后仍未取得可用正文", status_code=result.status_code)
    markdown = str(result.markdown or "")[:250_000]
    return RenderedDocument(rendered, markdown, round((monotonic() - started) * 1000))


def run_worker() -> None:
    try:
        request = json.load(sys.stdin)
        url = request["url"]
        timeout = min(45.0, max(1.0, float(request["timeout"])))
        if not render_site(url):
            raise FetchError("该地址不在公开赛事与社区的动态渲染范围内")
        settings = Settings(outbound_proxy=request["outbound_proxy"], request_timeout_sec=ceil(timeout))
        with open_fetcher(settings) as network:
            fetcher = network.limited(timeout).fast_requests(connect=2.5, read=4.5)
            initial = decode_document(request["initial"]) if request["initial"] is not None else fetcher.get(url)
            if initial.url != url or not should_render(initial):
                raise FetchError("来源已能用轻量抓取处理")
            check_robots(fetcher, url)
            rendered = asyncio.run(crawl_with_intercept(url, initial, fetcher, timeout))
        result = asdict(rendered)
        result["document"]["body"] = base64.b64encode(rendered.document.body).decode("ascii")
    except FetchError as error:
        result = {"error": str(error), "status": error.status_code}
    except ImportError:
        result = {"error": "后端虚拟环境未安装 Crawl4AI"}
    except Exception:
        result = {"error": "Crawl4AI 渲染进程不可用"}
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    run_worker()

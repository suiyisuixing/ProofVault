#!/usr/bin/env python3
"""在已登录的 macOS 图形会话中验证可信的 ProofVault 解压副本。需要 Python 3.9+。"""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time
import uuid

BUNDLE_ID = "com.yuwei.proofvault"
HOST = "MacOS/ProofVault"
ENGINE = "Resources/engine/proofvault-engine"
INDEX = "Resources/web/index.html"
API = "/api/v1/"
PORT = re.compile(r"Uvicorn running on http://127\.0\.0\.1:(\d+)\b")
GET_OK = re.compile(r'127\.0\.0\.1:\d+ - "GET (\S+) HTTP/1\.[01]" 200\b')
PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class Failure(Exception):
    pass


def verify_bundle(path):
    if not path.is_absolute() or path.suffix != ".app" or path.is_symlink():
        raise Failure("请指定解压后 .app 副本的本地绝对路径，不要使用符号链接。")
    app = path.resolve(strict=True)
    if not app.is_dir() or "Applications" in app.parts or "Volumes" in app.parts:
        raise Failure("请把候选包解压到本机普通目录。不能使用安装目录或挂载卷。")
    contents = app / "Contents"
    manifest = app.parent / "BUILD_INFO.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise Failure("请保留解压目录中与 .app 同级的 BUILD_INFO.json。")
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "--deep",
         f'-R=identifier "{BUNDLE_ID}"', str(app)],
        check=True, timeout=60, env={"PATH": PATH},
    )
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    build = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(info, dict) or not isinstance(build, dict):
        raise Failure("Info.plist 或 BUILD_INFO.json 格式错误。")
    expected = {
        "CFBundleIdentifier": BUNDLE_ID, "CFBundleExecutable": "ProofVault",
        "CFBundlePackageType": "APPL", "ProofVaultBuildID": build.get("buildId"),
        "CFBundleShortVersionString": build.get("version"),
        "ProofVaultReleaseChannel": build.get("channel"),
    }
    if (not all(v and info.get(k) == v for k, v in expected.items())
            or not re.fullmatch(r"bundle-[a-f0-9]{64}", str(build["buildId"]))):
        raise Failure("候选包身份、版本、频道或构建 ID 与清单不符。")
    html = (contents / INDEX).read_text(encoding="utf-8")
    assets = set(re.findall(r'(?:src|href)="\.(/assets/index-[\w-]+\.(?:js|css))"', html))
    if {Path(a).suffix for a in assets} != {".js", ".css"}:
        raise Failure("未能确定当前构建的入口 JS 和 CSS。")
    required = {HOST, ENGINE, "Info.plist", INDEX, "Helpers/proofvault-update"}
    required.update("Resources/web" + name for name in assets)
    hashes = build.get("artifactsSha256")
    if not isinstance(hashes, dict) or not required.issubset(hashes):
        raise Failure("构建清单缺少关键文件的 SHA-256。")
    for name, expected_hash in hashes.items():
        file = contents / name
        if (file.resolve(strict=True) != file or contents not in file.parents
                or not file.is_file() or Path(name).is_absolute()):
            raise Failure("构建清单中的文件路径无效。")
        digest = hashlib.sha256()
        with file.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected_hash:
            raise Failure(f"文件与清单不符，已停止。{name}")
    print(f"签名完整性及 {len(hashes)} 项 SHA-256 通过。{build['version']}  {build['buildId']}", flush=True)
    return contents / HOST, build, assets


def check_running():
    result = subprocess.run(
        ["/usr/bin/lsappinfo", "find", f"bundleid={BUNDLE_ID}"],
        capture_output=True, timeout=5, env={"PATH": PATH}, check=True,
    )
    if result.stdout.strip():
        raise Failure("系统已登记运行中的 ProofVault。请正常退出它再验收。脚本不会关闭已有实例。")


def evidence(log, assets, preferences):
    # Swift 的 waitForHealth 在创建 WKWebView 之前完成。React 的 refreshFromBackend
    # 在第二次 health 成功后才设置 __PROOFVAULT_APP_READY__ 并请求五个首屏接口。
    requests = GET_OK.findall(log)
    required = {API + key for key in ("projects", "schedules", "settings", "updater/status", "archives/daily")}
    if "/?desktop=1" not in requests:
        return "WKWebView 桌面入口"
    if not re.search(r'"POST /api/v1/session HTTP/1\.[01]" 200\b', log):
        return "本轮桌面写入会话"
    entry = requests.index("/?desktop=1")
    if API + "health" not in requests[:entry]:
        return "宿主启动时的 health"
    page = [url.split("?", 1)[0] for url in requests[entry + 1:]]
    if not assets.issubset(page):
        return "本构建的入口 JS 和 CSS"
    after_js = page[min(page.index(a) for a in assets if a.endswith(".js")) + 1:]
    if API + "health" not in after_js:
        return "加载 JS 后的前端 health"
    missing = required.difference(after_js[after_js.index(API + "health") + 1:])
    if missing:
        return "首屏 API " + ", ".join(sorted(missing))
    if not preferences.exists():
        return "WKWebView → Swift 偏好写入"
    prefs = json.loads(preferences.read_text(encoding="utf-8"))
    if not isinstance(prefs, dict) or not all(
        isinstance(prefs.get(k), str) and prefs[k] for k in ("pv_theme", "pv_layout_v3")
    ):
        return "主题及布局偏好"
    if prefs["pv_layout_v3"] != "daily":
        return "启动页未进入线索发现流"
    return None


def independent_health(port, build):
    # 仅在上述证据齐全后访问本轮回环端口。请求带独立标记，不走代理、不跟随重定向。
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", API + "health?source=native_verifier")
        response = conn.getresponse()
        launch_id = response.getheader("X-ProofVault-Launch-ID")
        if response.status != 200 or not launch_id:
            raise Failure("独立健康检查失败，或响应缺少启动标识。")
        health = json.loads(response.read(65536))
    finally:
        conn.close()
    expected = {
        "status": "ok", "offline": True, "version": build["version"], "buildId": build["buildId"],
        "dbProjectsCount": 0, "activeSchedulesCount": 0, "llmConfigured": False,
        "githubTokenConfigured": False,
    }
    if not isinstance(health, dict) or any(
        type(health.get(k)) is not type(v) or health[k] != v for k, v in expected.items()
    ):
        raise Failure("健康响应的版本、构建 ID 或空库隔离状态不符。")
    return uuid.UUID(launch_id)


def stop_own_session(process):
    # 仅向 Popen 持有的宿主发信号。内置引擎通过 --parent-pid 自行结束。
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    until = time.monotonic() + 6
    while time.monotonic() < until:
        try:
            os.killpg(process.pid, 0)  # 仅查询本轮新建进程组是否仍存在
        except ProcessLookupError:
            return
        time.sleep(0.15)
    raise Failure("宿主已退出，仍未确认本轮子进程全部退出。已停止后续验收。")


def check_alive(process):
    status = process.poll()
    if status is not None:
        reason = signal.Signals(-status).name if status < 0 else f"退出码 {status}"
        raise Failure(f"候选宿主提前退出（{reason}）。请在已登录的 macOS 图形会话中运行。")


def run_once(executable, build, assets, timeout):
    check_running()
    with tempfile.TemporaryDirectory(prefix="proofvault-native-", dir="/tmp") as temp:
        root = Path(temp).resolve()
        data = root / "data"
        data.mkdir(mode=0o700)
        env = {
            "PATH": PATH, "HOME": str(root), "TMPDIR": str(root) + "/",
            "LANG": "en_US.UTF-8", "PROOFVAULT_DATA_DIR": str(data), "PROOFVAULT_OFFLINE": "1",
        }
        log = data / "engine.log"
        deadline = time.monotonic() + timeout
        process = subprocess.Popen(
            [str(executable)], cwd=root, env=env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            pending = "内置引擎启动"
            while time.monotonic() < deadline:
                check_alive(process)
                text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
                matches = list(PORT.finditer(text))
                if matches:
                    listening = matches[-1]
                    pending = evidence(text[listening.end():], assets, data / "ui-preferences.json")
                    if pending is None:
                        launch = independent_health(int(listening[1]), build)
                        time.sleep(1)
                        check_alive(process)
                        return launch
                time.sleep(0.15)
            raise Failure(f"等待 {timeout} 秒后仍缺少证据，当前步骤为{pending}。")
        finally:
            stop_own_session(process)


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="本机解压后的 ProofVault.app 绝对路径，旁边需有 BUILD_INFO.json")
    parser.add_argument("--timeout", type=int, default=20, help="每轮启动等待秒数，默认 20，可选 5 至 60")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise Failure("请在普通 macOS 用户的前台图形会话中运行，不要使用 sudo。")
    if not 5 <= args.timeout <= 60:
        parser.error("--timeout 须介于 5 和 60 秒之间。")
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    with Path(__file__).open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("已有验收脚本在运行，未重复启动。")
        executable, build, assets = verify_bundle(args.app)
        previous = None
        for index in (1, 2):
            print(f"第 {index} 轮独立冷启动，请暂时不要操作验收窗口。", flush=True)
            launch = run_once(executable, build, assets, args.timeout)
            if launch == previous:
                raise Failure("两轮启动标识重复，无法确认独立启动。")
            previous = launch
            print(f"第 {index} 轮通过。桌面页、JS/CSS、前端 health、每日归档等 5 个首屏 API、"
                  f"Swift 偏好桥、独立空库健康检查及进程组退出均已确认。启动标识 {str(launch)[:8]}。")
    print("两轮冷启动验收通过。此结果不覆盖实际绘制、保存对话框、正常菜单退出或应用更新。")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("验收中断，未判定通过。")
    except (Failure, OSError, ValueError, TypeError, plistlib.InvalidFileException,
            http.client.HTTPException, subprocess.SubprocessError) as error:
        sys.exit(f"验收未通过。{error}")

import os
import signal
import socket
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

import httpx
import pytest
from authorized_client import AuthorizedClient as TestClient

from app.main import create_app

ENTRY = Path(__file__).resolve().parents[2] / "run_server.py"


def process_exists(pid):
    if os.name == "nt":
        from app.windows_native import ProcessHandle

        try:
            with ProcessHandle(pid) as handle:
                return handle.alive()
        except ProcessLookupError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def web(tmp_path):
    root = tmp_path / "web"
    root.mkdir()
    (root / "index.html").write_text('<title>App live</title><script src="/assets/app.js"></script>')
    assets = root / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("window.engineReady = true;")
    (assets / "app.css").write_text("body { background: white; }")
    trap = root / "api" / "v1"
    trap.mkdir(parents=True)
    (trap / "fake.json").write_text('{"served": "from the wrong place"}')
    (root / "404.html").write_text("<html>static file missing</html>")
    return root


def test_web_mount_serves_index_and_assets_but_keeps_api_routing(web, monkeypatch):
    monkeypatch.setenv("PROOFVAULT_LAUNCH_ID", "fixture-local-launch")
    with TestClient(create_app(web_dir=web, enable_scheduler=False)) as client:
        index = client.get("/?desktop=1")
        assert index.status_code == 200 and "<title>App live</title>" in index.text
        assert index.headers["content-type"].startswith("text/html")
        for entry in (index, client.head("/?desktop=1"), client.get("/index.html")):
            assert entry.headers["cache-control"] == "no-cache"
        revalidated = client.get("/?desktop=1", headers={"If-None-Match": index.headers["etag"]})
        assert revalidated.status_code == 304
        assert revalidated.headers["cache-control"] == "no-cache"
        assert client.get("/assets/app.js").text == "window.engineReady = true;"
        assert "text/css" in client.get("/assets/app.css").headers["content-type"]
        health = client.get("/api/v1/health")
        assert health.json()["status"] == "ok"
        assert health.headers["X-ProofVault-Launch-ID"] == "fixture-local-launch"
        assert client.post("/api/v1/health").status_code == 405
        assert client.get("/api/v1/fake.json").json() == {"detail": "Not Found"}
        assert client.post("/api/v1/nonexistent", json={}).status_code == 404
        assert client.get("/api/v1").json() == {"detail": "Not Found"}
        assert client.get("/assets/404.css").status_code == 404


def test_missing_web_index_fails_at_configuration(tmp_path):
    with pytest.raises(ValueError, match="缺少 index.html"):
        create_app(web_dir=tmp_path)


def test_static_mount_keeps_prefixed_api_paths(web):
    with TestClient(create_app(web_dir=web, enable_scheduler=False), root_path="/pv") as client:
        assert client.get("/pv/").status_code == 200
        assert client.get("/pv/api/v1/fake.json").json() == {"detail": "Not Found"}


def test_cli_web_dir_override_and_parent_loss(web, tmp_path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    state = tmp_path / "child.pid"
    log_path = state.with_suffix(".log")
    launcher = """
import os, subprocess, sys
from pathlib import Path
entry, port, web, state = sys.argv[1:]
with open(Path(state).with_suffix(".log"), "w") as log:
    child = subprocess.Popen([sys.executable, entry, "--port", port, "--web-dir", web,
                              "--parent-pid", str(os.getpid())], stdout=log, stderr=log)
    Path(state).write_text(str(child.pid))
    child.wait()
"""
    env = os.environ | {
        "PROOFVAULT_WEB_DIR": str(tmp_path / "invalid-env-path"),
        "PROOFVAULT_PORT": "12",
        "PYTHONIOENCODING": "utf-8",
    }
    owner = subprocess.Popen([sys.executable, "-c", launcher, str(ENTRY), str(port), str(web), str(state)],
                             cwd=tmp_path, env=env)
    child = None
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=0.25, trust_env=False) as client:
            deadline = monotonic() + 12
            while owner.poll() is None and monotonic() < deadline:
                try:
                    health = client.get("/api/v1/health")
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
                    sleep(0.025)
            else:
                output = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
                pytest.fail(f"engine failed to start (launcher exit code {owner.poll()}):\n{output}")
            child = int(state.read_text())
            assert health.status_code == 200
            assert health.json()["activeSchedulesCount"] == 1
            # The short polling timeout is only for startup. A loaded Windows
            # runner may take longer to serve the first static file.
            assert "<title>App live</title>" in client.get("/", timeout=3).text
            started = monotonic()
            owner.kill()
            owner.wait(timeout=2)
            while monotonic() - started < 3:
                if not process_exists(child):
                    break
                sleep(0.015)
            else:
                pytest.fail("orphan engine still exists after 3 seconds")
            with pytest.raises((httpx.ConnectError, httpx.ConnectTimeout)):
                client.get("/api/v1/health")
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=3)
        if child is None and state.is_file():
            child = int(state.read_text())
        if child is not None and process_exists(child):
            try:
                os.kill(child, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
            except ProcessLookupError:
                pass

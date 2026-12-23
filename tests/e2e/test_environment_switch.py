"""真实监督进程 + Chrome 的网页环境切换、隔离与重启保持 E2E。"""

from __future__ import annotations

import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
CHROME_BIN = "/usr/bin/google-chrome"


def _free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("无可用端口")


class ServerHandle:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.db = root / "db" / "board.sqlite3"
        self.runtime = root / "runtime"
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        log = open(self.root / "supervisor.log", "ab")
        env = os.environ.copy()
        env.pop("TM_BOARD2_VECTOR_PYTHON", None)
        self.proc = subprocess.Popen(
            [
                sys.executable, "-B", str(ROOT / "start_board2.py"),
                "--python", sys.executable, "--db", str(self.db),
                "--port", str(self.port), "--runtime-dir", str(self.runtime),
                "--lock-file", str(self.runtime / "locks/service.lock"),
                "--log-file", str(self.runtime / "logs/service.log"),
            ],
            cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/readyz", timeout=1) as r:
                    if r.status == 200:
                        return
            except Exception:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError(f"监督进程提前退出 rc={self.proc.returncode}\n{(self.root / 'supervisor.log').read_text()[-2000:]}")
            time.sleep(0.2)
        raise RuntimeError("服务就绪超时")

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=12)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3)
            except Exception:
                pass

    def api(self) -> httpx.Client:
        client = httpx.Client(base_url=self.base, trust_env=False, timeout=20.0)
        sess = client.get("/api/v2/session").json()["data"]
        client.headers.update({
            "X-CSRF-Token": sess["csrf_token"],
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self.base,
        })
        return client


@pytest.fixture
def env_server(tmp_path):
    srv = ServerHandle(tmp_path)
    try:
        srv.start()
        yield srv
    finally:
        srv.stop()


def test_web_switch_test_clone_isolation_and_restart_persistence(env_server, browser) -> None:
    srv = env_server
    api = srv.api()
    tag = uuid.uuid4().hex[:5]
    prod_title = f"网页生产任务{tag}"

    csrf = api.get("/api/v2/session").json()["data"]["csrf_token"]
    write_headers = {"Idempotency-Key": uuid.uuid4().hex}
    mod = api.post("/api/v2/modules", json={"name": f"环境模块{tag}"}, headers=write_headers).json()["data"]
    stg = api.post("/api/v2/stages", json={
        "module_id": mod["id"], "stage_key": "dev", "name": "环境开发阶段",
        "plan_start": "2026-12-20", "plan_end": "2026-12-31",
    }, headers={**write_headers, "Idempotency-Key": uuid.uuid4().hex}).json()["data"]
    r = api.post("/api/v2/records", json={"kind": "task", "data": {
        "title": prod_title, "detail": "生产详情", "owner": "张三", "status": "todo",
        "module_id": mod["id"], "stage_id": stg["id"], "due_date": "2026-12-30", "plan_start": "2026-12-20",
    }}, headers={**write_headers, "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code in (200, 201), r.text
    assert csrf

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{srv.base}/settings?tab=data")
        expect(page.get_by_test_id("env-switch-card")).to_be_visible()
        expect(page.get_by_test_id("env-current-badge")).to_have_text("生产环境")
        expect(page.get_by_test_id("env-btn-production")).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_test_id("env-btn-test")).to_have_attribute("aria-pressed", "false")

        page.get_by_test_id("env-btn-test").click()
        with page.expect_response("**/api/v2/environment", timeout=20000) as resp0:
            page.get_by_test_id("settings-env-confirm-btn").click()
        assert resp0.value.status == 200, resp0.value.text()
        expect(page.get_by_test_id("env-current-badge")).to_have_text("测试环境", timeout=10000)
        expect(page.get_by_test_id("global-test-banner")).to_be_visible()
        expect(page.get_by_test_id("env-btn-test")).to_have_attribute("aria-pressed", "true")

        env_now = api.get("/api/v2/environment").json()["data"]
        assert env_now["environment"] == "test" and env_now["active_db"].endswith("test-env/db/board.sqlite3")
        titles_test = [t["title"] for t in api.get("/api/v2/records?kind=task&limit=20").json()["data"]["items"]]
        assert titles_test == [f"T{prod_title}"]

        # 在测试环境新增记录并确认生产库未受影响
        t_only = api.post("/api/v2/records", json={"kind": "task", "data": {
            "title": f"仅测试新增{tag}", "detail": "测试详情", "owner": "张三", "status": "todo",
            "module_id": mod["id"], "stage_id": stg["id"], "due_date": "2026-12-30",
        }}, headers={"Idempotency-Key": uuid.uuid4().hex})
        assert t_only.status_code in (200, 201), t_only.text
        with sqlite3.connect(f"file:{srv.db}?mode=ro", uri=True) as conn:
            prod_titles = [row[0] for row in conn.execute("SELECT title FROM records WHERE kind='task'").fetchall()]
        assert prod_titles == [prod_title]

        # 切回生产再切回测试，重启监督进程后仍保持测试环境
        page.goto(f"{srv.base}/settings?tab=data")
        page.get_by_test_id("env-btn-production").click()
        with page.expect_response("**/api/v2/environment", timeout=20000) as resp_info:
            page.get_by_test_id("settings-env-confirm-btn").click()
        switch_resp = resp_info.value
        assert switch_resp.status == 200, f"切回生产失败 {switch_resp.status}: {switch_resp.text()}"
        expect(page.get_by_test_id("env-btn-production")).to_have_attribute("aria-pressed", "true", timeout=10000)
        expect(page.get_by_test_id("global-test-banner")).to_have_count(0)

        page.get_by_test_id("env-switch-to-test-btn").click()
        with page.expect_response("**/api/v2/environment", timeout=20000) as resp1:
            page.get_by_test_id("env-confirm-btn").click()
        assert resp1.value.status == 200, resp1.value.text()
        expect(page.get_by_test_id("global-test-banner")).to_be_visible(timeout=10000)

        srv.stop()
        srv.start()
        env_after = api.get("/api/v2/environment").json()["data"]
        assert env_after["environment"] == "test"
        page.reload()
        expect(page.get_by_test_id("global-test-banner")).to_be_visible()
        assert errors == [], f"pageerror: {errors}"
    finally:
        context.close()

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

from app.modules.records.application.handlers import create_record
from app.modules.workspace.application.handlers import create_module, create_stage
from app.platform.db import engine
from app.platform.db.migrate import migrate
from app.platform.db.uow import UnitOfWork
from app.platform.sandbox import clean_env

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
CHROME_BIN = Path("/usr/bin/google-chrome")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not CHROME_BIN.exists(), reason="Chrome 未安装")
def test_xss_vectors_render_safe_in_real_browser_dom(tmp_path):
    from playwright.sync_api import sync_playwright

    db = tmp_path / "db" / "board.sqlite3"
    migrate(db)
    marker_mod = "XSS模块标记"
    marker_task = "XSSTaskMarker"
    payload_mod = f"{marker_mod}<script>alert(1)</script><img src=x onerror=alert(1)>"
    payload_task = f"{marker_task}<script>alert('xss2')</script><svg onload=alert(3)></svg><a href='javascript:alert(4)'>x</a>"

    with UnitOfWork(db) as uow:
        m = create_module(uow, {"name": payload_mod, "code": "XSS"})
        s = create_stage(uow, {
            "module_id": m["id"], "stage_key": "dev", "name": "开发实施",
            "plan_start": "2026-12-01", "plan_end": "2026-12-20",
        })
        create_record(uow, "task", {
            "module_id": m["id"], "stage_id": s["id"], "title": payload_task,
            "detail": payload_task, "owner": "测试人", "due_date": "2026-12-20", "status": "todo",
        })

    port = _free_port()
    log_path = tmp_path / "server.log"
    env = clean_env(runtime_dir=tmp_path / "rt")
    env["PYTHONPATH"] = str(ROOT)
    env["TM_BOARD2_DB"] = str(db)

    with open(log_path, "wb") as logf:
        proc = subprocess.Popen(
            [str(VENV_PY), "-B", "-m", "app", "--db", str(db), "serve", "--host", "127.0.0.1", "--port", str(port), "--no-jobs"],
            cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(base_url + "/readyz", timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("测试服务未就绪: " + log_path.read_text()[-2000:])

            dialogs: list[str] = []
            prev_tmp = os.environ.get("TMPDIR")
            os.environ["TMPDIR"] = "/tmp"
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(
                        executable_path=str(CHROME_BIN),
                        headless=True,
                        args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"],
                    )
                    try:
                        for route in ("/", "/board", "/table", "/graph"):
                            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                            page = ctx.new_page()
                            page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
                            page.goto(base_url + route, wait_until="networkidle", timeout=20000)
                            page.wait_for_timeout(400)
                            body_text = page.inner_text("body")
                            # On workbench / board / table markers render as text (or drawer after click).
                            if route in ("/", "/board", "/table"):
                                assert marker_mod in body_text or marker_task in body_text, (route, body_text[:500])
                            assert page.evaluate(
                                "Array.from(document.querySelectorAll('script')).filter(s => (s.textContent || '').includes('XSSTaskMarker') || (s.textContent || '').includes('XSS模块标记')).length"
                            ) == 0
                            assert page.locator("img[src='x']").count() == 0
                            bad_attrs = page.evaluate(
                                """() => {
                                  const bad = [];
                                  for (const el of document.querySelectorAll('*')) {
                                    for (const a of (el.attributes || [])) {
                                      const name = a.name.toLowerCase();
                                      const val = (a.value || '').trim().toLowerCase();
                                      if (/^on[a-z]+$/.test(name) || ((name === 'href' || name === 'src' || name === 'xlink:href') && val.startsWith('javascript:'))) {
                                        bad.push(el.outerHTML.slice(0, 160));
                                      }
                                    }
                                  }
                                  return bad;
                                }"""
                            )
                            assert bad_attrs == [], (route, bad_attrs)
                            ctx.close()
                    finally:
                        browser.close()
            finally:
                if prev_tmp is None:
                    os.environ.pop("TMPDIR", None)
                else:
                    os.environ["TMPDIR"] = prev_tmp

            assert dialogs == [], f"XSS 弹窗被触发: {dialogs}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

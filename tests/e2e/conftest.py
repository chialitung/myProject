from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
VENV_DIR = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv"))
CHROME_BIN = "/usr/bin/google-chrome"

os.environ.setdefault("TMPDIR", str(ROOT / ".runtime" / "tmp"))
Path(os.environ["TMPDIR"]).mkdir(parents=True, exist_ok=True)


def _free_port() -> int:
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("未能分配非保留空闲端口")


@pytest.fixture(scope="session")
def server():
    yield from _test_server()


@pytest.fixture(scope="module")
def isolated_server():
    """A fresh database for geometry tests whose content must be deterministic."""
    yield from _test_server()


def _test_server():
    state_root = ROOT / ".runtime" / "e2e-state" / uuid.uuid4().hex
    tmp_dir = state_root / "tmp"
    db_path = state_root / "db" / "board.sqlite3"
    for sub in ("state", "config", "cache"):
        (state_root / sub).mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_STATE_HOME": str(state_root / "state"),
            "XDG_CONFIG_HOME": str(state_root / "config"),
            "XDG_CACHE_HOME": str(state_root / "cache"),
            "TMPDIR": str(tmp_dir),
            "TMP": str(tmp_dir),
            "TEMP": str(tmp_dir),
        }
    )
    env.pop("TM_BOARD_DB", None)
    env.pop("DEEPSEEK_API_KEY", None)

    port = _free_port()
    venv_python = str(VENV_DIR / "bin" / "python") if (VENV_DIR / "bin" / "python").is_file() else sys.executable
    log_path = state_root / "server.log"
    cmd = [venv_python, "-m", "app", "--db", str(db_path), "serve", "--port", str(port)]

    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log_file, stderr=subprocess.STDOUT)
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 45
        ready = False
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f"{base_url}/readyz", timeout=1) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except (urllib.error.URLError, TimeoutError, OSError):
                    time.sleep(0.2)
            if not ready:
                log_file.flush()
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise RuntimeError(f"E2E 后端未就绪，退出码={proc.poll()}\n{tail}")
            yield {"base_url": base_url, "port": port, "proc": proc, "db_path": db_path}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    shutil.rmtree(state_root, ignore_errors=True)


@pytest.fixture(scope="session")
def browser():
    short_tmp = tempfile.mkdtemp(prefix="tm2pw-", dir="/tmp")
    saved_tmp = {k: os.environ.get(k) for k in ("TMPDIR", "TMP", "TEMP")}
    for key in saved_tmp:
        os.environ[key] = short_tmp
    try:
        with sync_playwright() as p:
            instance = p.chromium.launch(
                executable_path=CHROME_BIN,
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
            )
            try:
                yield instance
            finally:
                instance.close()
    finally:
        for key, value in saved_tmp.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(short_tmp, ignore_errors=True)


@pytest.fixture
def runtime_errors() -> dict[str, list[str]]:
    return {"pageerror": [], "console": []}


@pytest.fixture
def page(browser, runtime_errors):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    page.on("pageerror", lambda err: runtime_errors["pageerror"].append(str(err)))
    page.on("console", lambda msg: runtime_errors["console"].append(msg.text) if msg.type == "error" else None)
    _install_api_mocks(page)
    try:
        yield page
    finally:
        context.close()


def ensure_v1_edit_mode(page: Page) -> None:
    base = page.locator("#workspace section.record-base:visible").last
    base.wait_for(state="visible", timeout=15000)
    edit_btn = page.locator("#workspace [data-ws-edit]:visible")
    if base.get_attribute("data-mode") != "edit" and edit_btn.count():
        edit_btn.last.click()
    expect(base).to_have_attribute("data-mode", "edit")
    expect(base.locator("textarea:visible, input:visible, select:visible, .ProseMirror:visible").first).to_be_visible(timeout=15000)


def _bootstrap_payload() -> dict:
    return {
        "data": {
            "project": {"id": 1, "name": "星河研发项目", "status": "active"},
            "modules": [
                {
                    "id": 1,
                    "name": "核心研发",
                    "order_no": 1,
                    "total_count": 8,
                    "stages": [
                        {
                            "id": 10,
                            "module_id": 1,
                            "stage_key": "dev",
                            "name": "开发阶段",
                            "status": "in_progress",
                            "progress": 30,
                            "order_no": 1,
                            "total_count": 5,
                        },
                        {
                            "id": 11,
                            "module_id": 1,
                            "stage_key": "st",
                            "name": "测试阶段",
                            "status": "not_started",
                            "progress": 0,
                            "order_no": 2,
                            "total_count": 3,
                        },
                    ],
                },
                {"id": 2, "name": "交付保障", "order_no": 2, "total_count": 3, "stages": []},
            ],
            "stakeholders": [],
            "preferences": {"theme": "jade"},
            "revision": 7,
        },
        "revision": 7,
    }


_RECORDS = {
    ("task", "1"): {
        "id": 1,
        "kind": "task",
        "title": "开发任务看板壳层",
        "status": "doing",
        "owner": "林工",
        "module_id": 1,
        "module_name": "核心研发",
        "stage_id": 10,
        "stage_name": "开发阶段",
        "plan_start": "2026-12-20",
        "due_date": "2026-12-30",
        "progress": [{"id": "p1", "entry_date": "2026-12-22", "body": "完成应用壳与命令面板搭建"}],
        "links": [{"type": "related", "src_kind": "task", "src_id": 1, "dst_kind": "risk", "dst_id": 2}],
        "revision": 7,
    },
    ("risk", "2"): {
        "id": 2,
        "kind": "risk",
        "title": "供应链延期风险",
        "status": "open",
        "owner": "王工",
        "module_id": 1,
        "module_name": "核心研发",
        "plan_start": "2026-12-21",
        "due_date": "2027-01-05",
        "progress": [],
        "links": [{"type": "related", "src_kind": "risk", "src_id": 2, "dst_kind": "task", "dst_id": 3}],
        "revision": 7,
    },
    ("task", "3"): {
        "id": 3,
        "kind": "task",
        "title": "供应商替代方案",
        "status": "todo",
        "owner": "赵工",
        "module_id": 2,
        "progress": [],
        "links": [],
        "revision": 7,
    },
}


def _install_api_mocks(page: Page) -> None:
    def fulfill(route, data):
        route.fulfill(
            status=200,
            json=data,
            headers={"ETag": '"rev-7"', "Cache-Control": "no-store"},
        )

    page.route(
        "**/api/v2/bootstrap",
        lambda route: fulfill(route, _bootstrap_payload()),
    )

    def handle_search(route):
        parsed = urllib.parse.urlparse(route.request.url)
        q = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
        records = []
        if "开发" in q:
            records = [
                {"id": 1, "kind": "task", "title": "开发任务看板壳层", "status": "doing", "revision": 7},
            ]
        fulfill(route, {"data": {"records": records, "modules": [], "stages": [], "requirements": []}, "revision": 7})

    page.route(re.compile(r".*/api/v2/search(\?.*)?$"), handle_search)

    def handle_record(route):
        match = re.search(r"/api/v2/records/([^/?]+)/(\d+)", route.request.url)
        key = (match.group(1), match.group(2)) if match else ("", "")
        item = _RECORDS.get(key)
        if item is None:
            route.fulfill(
                status=404,
                json={"error": {"code": "not_found", "message": "记录不存在", "details": None}},
            )
            return
        fulfill(route, {"data": item, "revision": 7})

    page.route("**/api/v2/records/*/*", handle_record)

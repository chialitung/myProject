"""Real-backend, real-Chrome E2E for the restored 1.0 home board on 2.0 architecture (no API mocks)."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import ensure_v1_edit_mode
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
VENV_DIR = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv"))
CHROME_BIN = "/usr/bin/google-chrome"
TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def wait_for_cond(page: Page, fn, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fn():
            return
        page.wait_for_timeout(150)
    raise AssertionError("condition not met within timeout")


def _free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("无法分配非保留空闲端口")


@pytest.fixture(scope="module")
def v1_server():
    root_dir = Path("/tmp") / f"tm2-v1home-e2e-{uuid.uuid4().hex}"
    db_path = root_dir / "db" / "board.sqlite3"
    tmp_dir = root_dir / "tmp"
    for sub in ("db", "tmp", "state", "config", "cache"):
        (root_dir / sub).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "XDG_STATE_HOME": str(root_dir / "state"),
        "XDG_CONFIG_HOME": str(root_dir / "config"),
        "XDG_CACHE_HOME": str(root_dir / "cache"),
        "TMPDIR": str(tmp_dir),
        "TMP": str(tmp_dir),
        "TEMP": str(tmp_dir),
    })
    for key in ("TM_BOARD_DB", "DEEPSEEK_API_KEY", "TM_BOARD2_DEEPSEEK_API_KEY"):
        env.pop(key, None)
    port = _free_port()
    py_bin = VENV_DIR / "bin" / "python"
    cmd = [str(py_bin), "-m", "app", "--db", str(db_path), "serve", "--port", str(port)]
    log_path = root_dir / "server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT)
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
                except Exception:
                    time.sleep(0.2)
            if not ready:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise RuntimeError(f"v1 home E2E server not ready\n{tail}")
            yield {"base_url": base_url, "db_path": db_path}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    shutil.rmtree(root_dir, ignore_errors=True)


class V1Api:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.get("/api/v2/session")
        self.csrf = sess["data"]["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": self.csrf,
            "Origin": self.base,
        })

    def req(self, method: str, path: str, body=None, if_match: bool = False, ok=(200, 201)) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex} if method not in ("GET", "HEAD", "OPTIONS") else {}
        if if_match or method in ("PATCH", "DELETE") or path in ("/api/v2/commands", "/api/v2/links"):
            headers["If-Match"] = f'"rev-{self.rev}"'
        resp = self.client.request(method, path, json=body, headers=headers)
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
        return payload

    def get(self, path: str) -> dict:
        resp = self.client.get(path)
        assert resp.status_code == 200, f"GET {path}: {resp.text[:200]}"
        payload = resp.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        return payload

    def create_module(self, name: str | None = None) -> dict:
        return self.req("POST", "/api/v2/modules", {"name": name or f"V1模块{uuid.uuid4().hex[:6]}"}, ok=(201,))["data"]

    def create_stage(self, module_id: int, name: str, stage_key: str, **kw) -> dict:
        body = {
            "module_id": module_id,
            "stage_key": stage_key,
            "name": name,
            "plan_start": kw.pop("plan_start", iso(-10)),
            "plan_end": kw.pop("plan_end", iso(20)),
        }
        body.update(kw)
        return self.req("POST", "/api/v2/stages", body, ok=(201,))["data"]

    def create_task(self, module_id: int, stage_id: int, title: str, **kw) -> dict:
        data = {
            "module_id": module_id,
            "stage_id": stage_id,
            "title": title,
            "owner": kw.pop("owner", "张三"),
            "detail": kw.pop("detail", "详情内容"),
            "due_date": kw.pop("due_date", iso(3)),
            "plan_start": kw.pop("plan_start", iso(-1)),
            "status": kw.pop("status", "todo"),
        }
        if data["status"] == "done":
            data["actual_date"] = kw.pop("actual_date", data["due_date"])
            data["result"] = kw.pop("result", "已完成交付")
        data.update(kw)
        return self.req("POST", "/api/v2/records", {"kind": "task", "data": data}, ok=(201,))["data"]

    def detail(self, kind: str, rid: int) -> dict:
        return self.get(f"/api/v2/records/{kind}/{rid}")["data"]


@pytest.fixture(scope="module")
def api(v1_server):
    return V1Api(v1_server["base_url"])


@pytest.fixture
def real_page(browser, v1_server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"


def seed_board(api: V1Api) -> dict:
    tag = uuid.uuid4().hex[:5]
    m1 = api.create_module(f"V1看板模块甲{tag}")
    m2 = api.create_module(f"V1看板模块乙{tag}")
    s_done = api.create_stage(m1["id"], "已完成产品阶段", "product", plan_start=iso(-40), plan_end=iso(-15), status="done")
    s_dev = api.create_stage(m1["id"], "开发推进阶段", "dev", plan_start=iso(-2), plan_end=iso(5), status="in_progress")
    s_est = api.create_stage(m2["id"], "推算UI阶段", "ui", plan_start=iso(3), plan_end=iso(12), status="not_started", is_estimated=1)
    s_over = api.create_stage(m2["id"], "逾期测试阶段", "st", plan_start=iso(-12), plan_end=iso(-3), status="in_progress")
    t_kw = api.create_task(m1["id"], s_dev["id"], f"V1下周关键工作项{tag}", due_date=iso(2), plan_start=iso(-1))
    t_late = api.create_task(m1["id"], s_dev["id"], f"V1逾期工作项{tag}", due_date=iso(-1), plan_start=iso(-4))
    long_desc = "定义开发进度已落后整体计划，可能影响后续联调与验收排期，需要各方负责人协同确认资源投入并跟踪每日进展直到恢复。"
    risk_long = api.req("POST", "/api/v2/records", {
        "kind": "risk",
        "data": {
            "title": f"V1长描述风险{tag}", "desc": long_desc, "status": "open",
            "owner": "王工", "module_id": m1["id"], "stage_id": s_dev["id"], "due": iso(3), "due_date": iso(3),
        },
    }, ok=(201,))["data"]
    agenda = api.req("POST", "/api/v2/records", {
        "kind": "agenda",
        "data": {
            "title": f"V1关联决策事项{tag}", "type": "decide", "status": "open",
            "owner": "陈工", "module_id": m1["id"], "due_date": iso(2), "task_ids": [t_kw["id"]],
        },
    }, ok=(201,))["data"]
    return {"m1": m1, "m2": m2, "s_done": s_done, "s_dev": s_dev, "s_est": s_est, "s_over": s_over, "t_kw": t_kw, "t_late": t_late, "risk_long": risk_long, "agenda": agenda}


def test_v1_stats_gantt_and_three_columns(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)
    labels = page.locator("button.stat .k").all_inner_texts()
    assert labels == ["整体进度", "已完成阶段", "逾期阶段", "7 天内到期", "待解决风险"]
    expect(page.locator("button.stat").first.locator(".stat-bar")).to_be_visible()
    assert page.locator(".sidebar-nav, .app-shell").count() == 0

    hb = api.get("/api/v2/home-board")["data"]
    active_mods = [m for m in hb["modules"] if not m["archived"]]
    assert page.locator(".g-row.mod").count() == len(active_mods)

    row_mod = page.locator(f'.g-row.mod[data-mod="{seed["m1"]["id"]}"]')
    row_mod.locator("button.g-label[data-toggle]").click()
    expect(row_mod.locator("button.g-label[data-toggle]")).to_have_attribute("aria-expanded", "true")
    expect(page.locator(f'#children-{seed["m1"]["id"]} .g-row.stg')).not_to_have_count(0)

    # Color, estimated stripe and done mark checks
    dev_bar = page.locator(f'.g-row.mod .bar[data-stage="{seed["s_dev"]["id"]}"]').first
    expect(dev_bar).to_be_visible()
    assert dev_bar.evaluate("el => getComputedStyle(el).getPropertyValue('--color').trim()")
    bg = dev_bar.evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg and bg not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)", "rgb(0, 0, 0)")

    est_bar = page.locator(f'.g-row.mod .bar.est[data-stage="{seed["s_est"]["id"]}"]').first
    assert "repeating-linear-gradient" in est_bar.evaluate("el => getComputedStyle(el).backgroundImage")

    done_bar = page.locator(f'.g-row.mod .bar.done[data-stage="{seed["s_done"]["id"]}"]').first
    expect(done_bar.locator(".bar-mark")).to_be_visible()

    expect(page.locator("#kw-title")).to_have_text("工作")
    expect(page.locator("#risk-title")).to_have_text("风险")
    expect(page.locator("#agenda-title")).to_have_text("汇报 / 沟通 / 决策")
    for sel in ("#kw-period", "#risk-period", "#agenda-priority", "#agenda-count", "#kw-note"):
        expect(page.locator(sel)).to_have_count(0)

    late_row = page.locator(f'#keywork-list .mini-row[data-task="{seed["t_late"]["id"]}"]')
    expect(late_row).to_have_count(1)
    expect(late_row.locator(".mini-date")).to_have_text(iso(-1))
    expect(late_row.locator(".task-alert").first).to_contain_text("已逾期")

    # Risk description stays expanded without details/summary; agenda relation text
    risk_row = page.locator(f'#risk-list .mini-row[data-risk="{seed["risk_long"]["id"]}"]')
    expect(risk_row.locator("details, summary")).to_have_count(0)
    expect(risk_row.locator(".risk-description")).to_contain_text("恢复")
    expect(page.locator(f'#agenda-list .mini-row[data-agenda="{seed["agenda"]["id"]}"]')).to_contain_text("关联")


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_home_drawer_keeps_layout(api, browser, width, height):
    # Playwright normally hides the scrollbar that occupies space on desktop.
    with browser.browser_type.launch(
        executable_path=CHROME_BIN, ignore_default_args=["--hide-scrollbars"],
    ) as chrome:
        page = chrome.new_page(viewport={"width": width, "height": height})
        page.goto(f"{api.base}/")
        expect(page.locator("button.stat")).to_have_count(5)
        expect(page.locator(".appearance-switch")).to_have_count(0)
        expect(page.locator("html")).to_have_attribute("data-theme", "jade")
        opener = page.locator("#kw-add")
        opener.evaluate("el => el.scrollIntoView({block: 'center'})")
        stats = page.locator("#stats")
        before = stats.bounding_box()
        opener.click()
        expect(page.locator("#workspace")).to_be_visible()
        assert stats.bounding_box() == before
        page.keyboard.press("Escape")
        expect(page.locator("#workspace")).to_be_hidden()
        expect(opener).to_be_focused()
        assert stats.bounding_box() == before


def test_v1_metric_dialog_drawer_edit_progress_and_esc(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)

    page.locator('button.stat[data-metric="0"]').click()
    expect(page.locator("#metric-details[open]")).to_be_visible()
    expect(page.locator("#metric-title")).to_have_text("整体进度")
    first_metric = page.locator("#metric-list .metric-row").first
    expect(first_metric).to_be_visible()
    expected_title = first_metric.locator(".pk-t").inner_text()
    first_metric.click()
    expect(page.locator("#workspace")).to_be_visible()
    assert "show" in (page.locator("#drawer-mask").get_attribute("class") or "")
    expect(page.locator("#ws-title")).to_have_text(expected_title)
    # Close stage drawer via Esc; metric dialog returns per 1.0 behavior and is closed explicitly.
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    expect(page.locator("#workspace")).to_be_hidden()
    if page.locator("#metric-details[open]").count():
        page.locator("#metric-details .dr-x").click()

    kw_row = page.locator(f'#keywork-list .mini-row[data-task="{seed["t_kw"]["id"]}"]')
    kw_row.locator(".mini-title").click()
    expect(page.locator("#workspace")).to_be_visible()
    assert "show" in (page.locator("#drawer-mask").get_attribute("class") or "")
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_have_value(seed["t_kw"]["title"])

    new_title = seed["t_kw"]["title"] + "-已改"
    page.locator("#tk-title").fill(new_title)
    save_btn = page.locator("#tk-save")
    expect(save_btn).to_be_visible()
    save_btn.click()
    wait_for_cond(page, lambda: api.detail("task", seed["t_kw"]["id"])["title"] == new_title)
    expect(page.locator(f'#keywork-list .mini-row[data-task="{seed["t_kw"]["id"]}"] .mini-title')).to_have_text(new_title)
    expect(page.locator("#workspace")).to_be_hidden()

    kw_row.locator(".mini-title").click()
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_have_value(new_title)
    before_prog = len(api.detail("task", seed["t_kw"]["id"])["progress"])
    page.locator('[data-rel-add="progress"]').click()
    page.locator('form[data-rel-form] input[name="date"]').fill(iso(0))
    page.locator("#tk-progress-body").fill("新增进展：已完成首轮联调核对")
    page.locator('form[data-rel-form] button[type="submit"]').click()
    expect(page.locator(".progress-entry.rel-draft")).to_have_count(1)
    page.locator("#tk-save").click()
    expect(page.locator("#workspace")).to_be_hidden()
    wait_for_cond(page, lambda: len(api.detail("task", seed["t_kw"]["id"])["progress"]) == before_prog + 1)
    after_detail = api.detail("task", seed["t_kw"]["id"])
    assert len(after_detail["progress"]) == before_prog + 1
    assert any(p["body"] == "新增进展：已完成首轮联调核对" for p in after_detail["progress"])
    kw_row.locator(".mini-title").click()
    expect(page.locator("[data-progress-count]")).to_have_text(str(before_prog + 1))

    page.keyboard.press("Escape")
    expect(page.locator("#workspace")).to_be_hidden()
    assert "rec=" not in page.url


def test_v1_messages_popover_hover_filter_and_record_drawer(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)

    trigger = page.locator("#board-messages")
    expect(page.locator("#messages-dialog")).to_have_count(0)
    trigger.hover()
    popover = page.locator("#messages-dialog")
    expect(popover).to_be_visible()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.wait_for_timeout(200)
    trigger_box = trigger.bounding_box()
    popover_box = popover.bounding_box()
    gantt_box = page.locator(".gantt-wrap").bounding_box()
    assert trigger_box and popover_box and gantt_box
    assert abs(popover_box["width"] - 720) < 1
    assert abs(popover_box["height"] - 900 * 0.88) < 1
    assert abs(popover_box["y"] - (trigger_box["y"] + trigger_box["height"] + 8)) < 1
    assert abs(popover_box["x"] + popover_box["width"] - (gantt_box["x"] + gantt_box["width"])) < 1

    page.mouse.move(10, 500)
    page.wait_for_timeout(100)
    page.mouse.move(popover_box["x"] + 24, popover_box["y"] + 24)
    page.wait_for_timeout(250)
    expect(popover).to_be_visible()

    late_row = popover.locator(f'[data-message-task="{seed["t_late"]["id"]}"]')
    next_row = popover.locator(f'[data-message-task="{seed["t_kw"]["id"]}"]')
    popover.locator(".seg-btn").filter(has_text="已逾期").click()
    expect(late_row).to_be_visible()
    expect(next_row).to_have_count(0)
    page.mouse.move(10, 500)
    page.wait_for_timeout(100)
    expect(popover).to_be_visible()
    page.wait_for_timeout(150)
    expect(popover).to_have_count(0)

    trigger.hover()
    expect(popover).to_be_visible()
    expect(popover.locator(".seg-btn").filter(has_text="全部")).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")
    expect(popover).to_have_count(0)
    expect(trigger).to_be_focused()

    page.mouse.move(10, 500)
    trigger.hover()
    expect(popover).to_be_visible()
    late_row.click()
    expect(popover).to_have_count(0)
    expect(page.locator("#workspace")).to_be_visible()
    expect(page.locator('#workspace [data-read-field="title"] .read-value')).to_have_text(seed["t_late"]["title"])
    page.keyboard.press("Escape")
    expect(page.locator("#workspace")).to_be_hidden()
    expect(trigger).to_be_focused()

    page.set_viewport_size({"width": 390, "height": 844})
    trigger.hover()
    expect(popover).to_be_visible()
    mobile_box = popover.bounding_box()
    mobile_trigger_box = trigger.bounding_box()
    mobile_gantt_box = page.locator(".gantt-wrap").bounding_box()
    assert mobile_box and mobile_trigger_box and mobile_gantt_box
    expected_height = min(844 * 0.88, 844 - mobile_trigger_box["y"] - mobile_trigger_box["height"] - 20)
    assert abs(mobile_box["width"] - 366) < 1
    assert abs(mobile_box["height"] - expected_height) < 1
    assert abs(mobile_box["x"] + mobile_box["width"] - (mobile_gantt_box["x"] + mobile_gantt_box["width"])) < 1
    assert mobile_box["x"] >= -1
    assert mobile_box["x"] + mobile_box["width"] <= 379


def test_v1_sse_preserves_risk_view_and_unsaved_draft(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)

    risk_desc = page.locator(f'#risk-list .mini-row[data-risk="{seed["risk_long"]["id"]}"] .risk-description')
    expect(risk_desc).to_contain_text("恢复")
    expect(page.locator("#risk-list details, #risk-list summary")).to_have_count(0)

    kw_row = page.locator(f'#keywork-list .mini-row[data-task="{seed["t_late"]["id"]}"]')
    kw_row.locator(".mini-title").click()
    expect(page.locator("#workspace")).to_be_visible()
    ensure_v1_edit_mode(page)
    draft_title = f"SSE未保存草稿-{uuid.uuid4().hex[:4]}"
    page.locator("#tk-title").fill(draft_title)

    hb_requests = {"n": 0}
    page.on("response", lambda r: hb_requests.__setitem__("n", hb_requests["n"] + 1) if "/api/v2/home-board" in r.url and r.request.method == "GET" else None)
    before_count = hb_requests["n"]

    # External write on an unrelated new module advances workspace revision and emits SSE.
    ext_mod = api.create_module(f"SSE外部无关模块{uuid.uuid4().hex[:5]}")

    expect(page.locator(f'.g-row.mod[data-mod="{ext_mod["id"]}"]')).to_be_visible(timeout=12000)
    assert hb_requests["n"] > before_count

    expect(risk_desc).to_contain_text("恢复")
    expect(page.locator("#tk-title")).to_have_value(draft_title)


def test_v1_create_conflict_retry_and_name_delete(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)

    # Create new task via #kw-add empty form
    page.locator("#kw-add").click()
    expect(page.locator("#workspace")).to_be_visible()
    title = f"V1抽屉新建任务{uuid.uuid4().hex[:5]}"
    page.locator("#tk-title").fill(title)
    page.locator("#tk-module").select_option(str(seed["m1"]["id"]))
    page.locator("#tk-stage").select_option(str(seed["s_dev"]["id"]))
    page.locator("#tk-owner").fill("赵工")
    page.locator("#tk-due").fill(iso(3))
    page.locator("#tk-detail").fill("新建详情正文")
    page.locator("#tk-save").click()
    wait_for_cond(page, lambda: any(t["title"] == title for t in api.get("/api/v2/home-board")["data"]["tasks"]))
    created = [t for t in api.get("/api/v2/home-board")["data"]["tasks"] if t["title"] == title]
    assert len(created) == 1
    tid = created[0]["id"]
    expect(page.locator("#workspace")).to_be_hidden()

    page.goto(f"{api.base}/?rec=task:{tid}")
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_have_value(title)

    # 412 conflict -> dialog -> keep mine reload latest and retry
    mine_title = title + "-我的并发版本"
    page.locator("#tk-title").fill(mine_title)
    api.get("/api/v2/home-board")
    api.req("PATCH", f"/api/v2/records/task/{tid}", {"changes": {"owner": "外部改人"}}, if_match=True)
    # api.req already updated api.rev; advance server revision via external PATCH above.
    page.locator("#tk-save").click()
    dlg = page.get_by_test_id("conflict-dialog")
    expect(dlg).to_be_visible(timeout=8000)
    expect(dlg).to_contain_text("数据已被他人修改")
    page.get_by_test_id("conflict-keep-mine").click()
    expect(dlg).not_to_be_visible(timeout=10000)
    assert api.detail("task", tid)["title"] == mine_title

    # Drawer already closed by successful conflict retry save
    expect(page.locator("#workspace")).to_be_hidden()

    # Stage delete via name confirmation in gantt
    row_mod = page.locator(f'.g-row.mod[data-mod="{seed["m1"]["id"]}"]')
    if row_mod.locator("button.g-label").first.get_attribute("aria-expanded") != "true":
        row_mod.locator("button.g-label").first.click()
    stage_row_m2 = page.locator(f'.g-row.mod[data-mod="{seed["m2"]["id"]}"] button.g-label[data-toggle]')
    if stage_row_m2.get_attribute("aria-expanded") != "true":
        stage_row_m2.click()
    del_btn = page.locator(f'.stage-del[data-del-stage="{seed["s_est"]["id"]}"]')
    del_btn.click()
    ddlg = page.get_by_test_id("v1-delete-dialog")
    expect(ddlg).to_be_visible()
    confirm = page.get_by_test_id("v1-delete-confirm")
    expect(confirm).to_be_disabled()
    ddlg.locator("[data-delete-name-input]").fill("错误的名称")
    expect(confirm).to_be_disabled()
    ddlg.locator("[data-delete-name-input]").fill("推算UI阶段")
    expect(confirm).to_be_enabled()
    confirm.click()
    expect(ddlg).not_to_be_visible(timeout=10000)
    assert api.client.get(f"{api.base}/api/v2/stages").json()["data"]
    stages_now = api.get(f"/api/v2/stages?module_id={seed['m2']['id']}")["data"]
    assert all(s["id"] != seed["s_est"]["id"] for s in stages_now)


def test_v1_add_stage_module_manager_and_leave_guard(api, real_page) -> None:
    seed = seed_board(api)
    page = real_page
    page.goto(f"{api.base}/")
    expect(page.locator("button.stat")).to_have_count(5)

    # Gantt ＋ 新增阶段
    page.locator(f'.g-row.mod[data-mod="{seed["m1"]["id"]}"] button.g-label[data-toggle]').click()
    page.locator(f'[data-add-stage="{seed["m1"]["id"]}"]').click()
    expect(page.locator("#ns-type")).to_be_visible()
    ns_name = f"自定义阶段{uuid.uuid4().hex[:4]}"
    page.locator("#ns-name").fill(ns_name)
    page.locator("#ns-save").click()
    wait_for_cond(page, lambda: any(s.get("name") == ns_name for s in api.get(f"/api/v2/stages?module_id={seed['m1']['id']}")["data"]))
    expect(page.locator("#workspace")).to_be_hidden()

    # Module manager dialog add & rename
    page.locator("#gantt-toggle").click()
    expect(page.locator("#gantt-actions")).to_be_visible()
    page.locator("#manage-modules").click()
    mdialog = page.get_by_test_id("module-manager-dialog")
    expect(mdialog).to_be_visible()
    mod_name = f"弹窗新增模块{uuid.uuid4().hex[:4]}"
    page.locator("#module-name").fill(mod_name)
    mdialog.locator('#module-add-form button[type="submit"]').click()
    wait_for_cond(page, lambda: any(m["name"] == mod_name for m in api.get("/api/v2/home-board")["data"]["modules"]))
    created_mod = next(m for m in api.get("/api/v2/home-board")["data"]["modules"] if m["name"] == mod_name)

    new_name = mod_name + "改"
    mdialog.locator(f'[data-module-row="{created_mod["id"]}"] input[type="text"]').fill(new_name)
    mdialog.locator(f'[data-module-row="{created_mod["id"]}"] button[aria-label="保存名称 {mod_name}"]').click()
    wait_for_cond(page, lambda: any(m["name"] == new_name for m in api.get("/api/v2/home-board")["data"]["modules"]))
    mdialog.locator(".dr-x").click()
    expect(mdialog).not_to_be_visible()

    # Dirty Esc -> leave dialog -> discard
    page.locator(f'#keywork-list .mini-row[data-task="{seed["t_kw"]["id"]}"] .mini-title').click()
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_be_visible()
    orig_title = page.locator("#tk-title").input_value()
    page.locator("#tk-title").fill(orig_title + "-放弃测试")
    page.keyboard.press("Escape")
    expect(page.locator("#leave-dialog")).to_be_visible()
    page.locator("[data-leave-discard]").click()
    expect(page.locator("#workspace")).to_be_hidden()
    assert api.detail("task", seed["t_kw"]["id"])["title"] == orig_title


def test_v1_unfinished_dependencies_409_and_record_delete(api, real_page) -> None:
    page = real_page
    m = api.create_module(f"依赖确认模块{uuid.uuid4().hex[:4]}")
    st = api.create_stage(m["id"], "依赖阶段", "dev", plan_start=iso(-3), plan_end=iso(10))
    pre = api.create_task(m["id"], st["id"], "前置未完成项", status="todo")
    main = api.create_task(m["id"], st["id"], "主完成工作项", status="doing")
    api.req("POST", "/api/v2/links", {"from": f"task:{main['id']}", "to": f"task:{pre['id']}", "type": "depends"}, if_match=True)

    page.goto(f"{api.base}/?rec=task:{main['id']}")
    expect(page.locator("#workspace")).to_be_visible()
    ensure_v1_edit_mode(page)
    expect(page.locator("#tk-title")).to_have_value("主完成工作项")
    page.locator('.seg-btn[data-val="done"]').first.click()
    page.locator("#tk-result").fill("主项已完成结果")
    page.locator("#tk-save").click()

    dep_dlg = page.locator("#dep-dialog[open]")
    expect(dep_dlg).to_be_visible(timeout=8000)
    expect(dep_dlg).to_contain_text("以下前置依赖尚未完成")
    expect(dep_dlg).to_contain_text(f"task:{pre['id']}")
    dep_dlg.locator("button.btn.primary").click()
    wait_for_cond(page, lambda: api.detail("task", main["id"])["status"] == "done")
    assert api.detail("task", main["id"])["result"] == "主项已完成结果"
    expect(dep_dlg).not_to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()

    # Record delete from drawer footer with two-step confirmation
    page.goto(f"{api.base}/?rec=task:{main['id']}")
    footer_del = page.locator("#workspace .dr-footer [data-ws-delete]")
    footer_del.wait_for()
    expect(page.locator("#workspace .dr-head .more-menu")).to_have_count(0)
    assert footer_del.evaluate("el => el.closest('.dr-footer') !== null")

    footer_del.click()
    ddlg = page.get_by_test_id("v1-delete-dialog")
    expect(ddlg).to_be_visible()
    ddlg.locator("[data-delete-cancel]").click()
    expect(ddlg).not_to_be_visible()
    expect(page.locator("#workspace")).to_be_visible()
    assert api.client.get(f"{api.base}/api/v2/records/task/{main['id']}").status_code == 200

    footer_del.click()
    expect(ddlg).to_be_visible()
    page.get_by_test_id("v1-delete-confirm").click()
    expect(ddlg).not_to_be_visible(timeout=8000)
    expect(page.locator("#workspace")).to_be_hidden()
    assert api.client.get(f"{api.base}/api/v2/records/task/{main['id']}").status_code == 404


def test_v1_menus_hover_sync_and_table_removed(api, real_page) -> None:
    seed_board(api)
    page = real_page
    base = api.base
    page.goto(f"{base}/")
    page.locator("section.gantt-wrap").wait_for()

    expect(page.locator("#table-view-link, .board-state, #project-date, #sync-status")).to_have_count(0)
    for removed_selector in ("#menu-project-mgmt", "#menu-insights", "#project-mgmt-panel", "#insights-panel"):
        expect(page.locator(removed_selector)).to_have_count(0)

    actions = page.locator("nav.board-actions")
    expect(actions.locator(":scope > .action-direct")).to_have_count(4)
    expect(actions.locator(":scope > .home-search-zone")).to_have_count(1)
    for selector in ("#board-page-link", "#requirements-link", "#report-center"):
        loc = actions.locator(f":scope > {selector}")
        expect(loc).to_have_count(1)
        expect(loc).to_be_visible()
    expect(page.locator("#doc-management-trigger")).to_be_visible()
    expect(actions.locator("#home-search-trigger")).to_have_count(1)
    expect(actions.locator("#home-search-trigger")).to_be_visible()
    expect(page.locator("#report-center")).to_have_attribute("target", "_blank")
    expect(page.locator("#report-center")).to_have_attribute("href", "/reports")
    page.locator("#doc-management-trigger").hover()
    expect(page.locator("#ai-material")).to_be_visible()
    expect(page.locator("#ai-material")).to_have_text("资料导入")
    expect(page.locator("#archive-warehouse-link")).to_be_visible()
    expect(page.locator("#archive-warehouse-link")).to_have_text("档案仓库")
    page.mouse.move(0, 0)
    page.wait_for_timeout(350)
    expect(page.locator("#doc-management-menu")).to_have_count(0)
    expect(page.locator("#project-relations, #copilot-open, .appearance-switch")).to_have_count(0)

    for width in (1440, 1280, 1024, 390):
        page.set_viewport_size({"width": width, "height": 900})
        boxes = page.evaluate(
            """() => Array.from(document.querySelectorAll('nav.board-actions .action-toggle')).map((el) => {
                const r = el.getBoundingClientRect();
                return { x: r.x, y: r.y, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
            })"""
        )
        assert len(boxes) == 7
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        rows: list[float] = []
        for box in boxes:
            assert box["x"] >= -1 and box["right"] <= width + 1, f"out of viewport at {width}: {box}"
            assert box["width"] > 0 and box["height"] >= 24
            if not rows or abs(box["y"] - rows[-1]) > 4:
                rows.append(box["y"])
        assert len(rows) <= 2, f"too many toolbar rows at {width}: {rows}"
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                overlap_x = min(a["right"], b["right"]) - max(a["x"], b["x"])
                overlap_y = min(a["bottom"], b["bottom"]) - max(a["y"], b["y"])
                assert overlap_x <= 0 or overlap_y <= 0, f"overlapping controls at {width}: {a} {b}"

    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator("#board-page-link").click()
    page.wait_for_url("**/board")
    page.locator("h1", has_text="工作看板").first.wait_for()
    expect(page.locator(".sidebar-nav, .app-shell")).to_have_count(0)

    page.locator(".board-back").click()
    page.wait_for_url(f"{base}/")
    page.locator("section.gantt-wrap").wait_for()

    page.goto(f"{base}/board")
    page.locator(".kanban-card").first.click()
    page.locator(".record-drawer").first.wait_for()

    page.goto(f"{base}/")
    page.locator("#requirements-link").click()
    page.wait_for_url("**/requirements")
    expect(page.locator("h1", has_text="需求管理")).to_be_visible()

    for removed in ("/table", "/graph", "/dashboard"):
        page.goto(f"{base}{removed}")
        page.get_by_text("页面不存在").wait_for()
    page.goto(f"{base}/")
    expect(page.locator("#flow-open")).to_have_count(0)


def check_stationary_hover(page, label, tip):
    label.hover()
    page.wait_for_timeout(125)
    assert not tip.is_visible()
    box = label.bounding_box()
    page.mouse.move(box["x"] + 6, box["y"] + box["height"] / 2)
    page.wait_for_timeout(120)
    assert not tip.is_visible()
    page.mouse.move(1, 1)
    page.wait_for_timeout(220)
    assert not tip.is_visible()
    label.hover()
    expect(tip).to_be_visible()


def test_module_features_and_order(isolated_server, real_page):
    api = V1Api(isolated_server["base_url"])
    page = real_page
    a = api.create_module()
    b = api.create_module()
    api.create_stage(a["id"], "功能验收", "dev", plan_start=iso(-2), plan_end=iso(3))
    path = f'/api/v2/modules/{a["id"]}'
    for invalid in ("x", [1], ["x\ny"]):
        api.req("PATCH", path, {"changes": {"keyFeatures": invalid}}, ok=(422,))
    page.goto(api.base)
    page.locator("#gantt-toggle").click()
    page.locator("#manage-modules").click()
    manager = page.locator("#module-manager-dialog")
    first = manager.locator(f'[data-module-row="{a["id"]}"]')
    second = manager.locator(f'[data-module-row="{b["id"]}"]')
    expect(first).to_be_visible()
    expect(manager).to_have_css("width", "680px")
    first.locator(".grip").drag_to(second)
    expect(manager.locator('[draggable=true]').last).to_have_attribute("data-module-row", str(a["id"]))
    first.get_by_text("功能", exact=True).click()
    drawer = page.locator(".feature-drawer")
    editor = drawer.locator("textarea")
    expect(editor).to_be_visible()
    editor.fill("自助查询")
    editor.press("Enter")
    editor.press_sequentially("<test>")
    expect(drawer.locator(".markers > div")).to_have_count(2)
    drawer.evaluate("(el) => Promise.all(el.getAnimations().map(a => a.finished))")
    assert drawer.bounding_box()["x"] + drawer.bounding_box()["width"] == manager.bounding_box()["x"]
    drawer.get_by_text("保存", exact=True).click()
    expect(drawer).to_be_hidden()
    page.reload()
    name = page.locator(f'[data-toggle="{a["id"]}"] .name')
    check_stationary_hover(page, name, page.locator("#module-features"))
    expect(page.locator("#module-features li")).to_have_text(["自助查询", "<test>"])
    run = api.req("POST", "/api/v2/reports/runs", {"report_date": iso(0)})["data"]
    assert "自助查询" not in str(run["slots"])
    result = api.req("POST", f'/api/v2/reports/runs/{run["id"]}/finalize', {}, if_match=True)
    artifact = result["data"]["artifact"]
    report = api.client.get(f'/api/v2/reports/artifacts/{artifact["id"]}/download')
    assert report.status_code == 200
    page.goto("about:blank")
    page.set_content(report.content.decode())
    expect(page.locator(".chart")).to_be_visible()
    module = page.locator(".chart .module").filter(has_text=a["name"])
    expect(module).to_have_count(1)
    bar = page.locator(".chart .bar").first
    expect(bar).to_be_visible()
    bar.focus()
    expect(page.locator("#tip")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#tip")).to_be_hidden()
    page.goto(f'{api.base}/api/v2/reports/runs/{run["id"]}/html')
    expect(page.locator(".chart")).to_be_visible()
    expect(page.locator("#page")).to_have_text("1 / 2")

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(api.base)
    page.locator("#gantt-toggle").click()
    page.locator("#manage-modules").click()
    first.get_by_text("功能", exact=True).click()
    expect(editor).to_have_value("自助查询\n<test>")
    editor.fill("")
    drawer.get_by_text("保存", exact=True).click()
    expect(drawer).to_be_hidden()
    page.keyboard.press("Escape")
    expect(manager).to_be_hidden()
    if page.locator("#gantt-toggle").get_attribute("aria-expanded") == "true":
        page.locator("#gantt-toggle").click()
    name.hover()
    expect(page.locator("#module-features")).to_have_count(0)
    modules = api.get("/api/v2/home-board")["data"]["modules"]
    assert next(m for m in modules if m["id"] == a["id"])["keyFeatures"] == []

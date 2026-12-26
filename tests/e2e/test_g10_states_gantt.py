"""S-10 / G-10：页面状态矩阵与首页甘特键盘、中心缩放、原生表格替代。"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import date, timedelta

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect


def _iso(offset: int) -> str:
    return (date(2026, 12, 10) + timedelta(days=offset)).isoformat()


def _make_board(modules=None, stages=None, tasks=None, risks=None, agenda=None) -> dict:
    return {
        "today": "2026-12-10",
        "project": {"id": 1, "name": "G10测试项目"},
        "modules": modules if modules is not None else [
            {"id": 101, "name": "核心研发模块", "orderNo": 1, "archived": False},
            {"id": 102, "name": "交付保障模块", "orderNo": 2, "archived": False},
        ],
        "stages": stages if stages is not None else [
            {"id": 1001, "moduleId": 101, "seq": 1, "stageKey": "product", "name": "产品设计阶段", "status": "done", "planStart": _iso(-39), "planEnd": _iso(-20), "isEstimated": 0, "progress": 100},
            {"id": 1002, "moduleId": 101, "seq": 2, "stageKey": "dev", "name": "开发实施阶段", "status": "in_progress", "planStart": _iso(-9), "planEnd": _iso(15), "isEstimated": 0, "progress": 35},
            {"id": 1004, "moduleId": 101, "seq": 3, "stageKey": "ui", "name": "单日设计评审", "status": "not_started", "planStart": _iso(5), "planEnd": _iso(5), "isEstimated": 0, "progress": 0},
            {"id": 1003, "moduleId": 102, "seq": 1, "stageKey": "st", "name": "系统测试阶段", "status": "not_started", "planStart": _iso(29), "planEnd": _iso(48), "isEstimated": 1, "progress": 0},
            {"id": 1005, "moduleId": 102, "seq": 2, "stageKey": "product", "name": "前期预研阶段", "status": "done", "planStart": "2024-06-05", "planEnd": "2024-06-20", "isEstimated": 0, "progress": 100},
            {"id": 1006, "moduleId": 101, "seq": 4, "stageKey": "st", "name": "逾期回归阶段", "status": "in_progress", "planStart": "2026-11-25", "planEnd": "2026-12-05", "isEstimated": 0, "progress": 40},
        ],
        "tasks": tasks if tasks is not None else [
            {"id": 501, "moduleId": 101, "stageId": 1002, "title": "关键工作甲", "status": "todo", "owner": "林工", "dueDate": _iso(2), "planStart": _iso(-2), "detail": "详情", "progress": []},
        ],
        "risks": risks if risks is not None else [
            {"id": 601, "moduleId": 101, "stageId": 1002, "title": "进度风险甲", "desc": "风险描述", "status": "open", "owner": "王工", "due": _iso(4)},
        ],
        "agenda": agenda if agenda is not None else [
            {"id": 701, "moduleId": 101, "type": "report", "title": "周会汇报事项", "status": "open", "dueDate": _iso(1), "taskIds": [], "riskIds": []},
        ],
        "recordLinks": [],
        "stakeholders": [],
    }


def _raw_stages(board: dict) -> list[dict]:
    rows = []
    for s in board["stages"]:
        rows.append({
            "id": s["id"],
            "module_id": s["moduleId"],
            "seq": s.get("seq") or 0,
            "stage_key": s.get("stageKey") or "",
            "name": s.get("name") or "",
            "status": s.get("status") or "not_started",
            "plan_start": s.get("planStart"),
            "plan_end": s.get("planEnd"),
            "progress": s.get("progress") or 0,
            "is_estimated": s.get("isEstimated") or 0,
            "archived": 0,
            "order_no": s.get("seq") or 0,
        })
    return rows


class _HomeMock:
    def __init__(self, board: dict | None = None) -> None:
        self.board = board or _make_board()
        self.core_status = 200
        self.schedule_status = 200
        self.core_error = "模拟核心分区服务异常"
        self.schedule_error = "模拟排期分区服务异常"
        self.hold = False
        self.offline = False
        self.core_calls = 0
        self.schedule_calls = 0
        self.held_core: list = []
        self.held_schedule: list = []

    def install(self, page: Page) -> "_HomeMock":
        def handle_core(route):
            if route.request.method != "GET":
                route.fallback()
                return
            self.core_calls += 1
            if self.hold:
                self.held_core.append(route)
                return
            self.reply_core(route)

        def handle_schedule(route):
            if route.request.method != "GET":
                route.fallback()
                return
            self.schedule_calls += 1
            if self.hold:
                self.held_schedule.append(route)
                return
            self.reply_schedule(route)

        page.route(re.compile(r".*/api/v2/home-board(\?.*)?$"), handle_core)
        page.route(re.compile(r".*/api/v2/stages(\?.*)?$"), handle_schedule)
        return self

    def reply_core(self, route) -> None:
        self._reply(route, self.board, self.core_status, self.core_error)

    def reply_schedule(self, route) -> None:
        self._reply(route, _raw_stages(self.board), self.schedule_status, self.schedule_error)

    def _reply(self, route, data, status: int, message: str) -> None:
        try:
            if self.offline:
                route.abort("internetdisconnected")
                return
            if status != 200:
                route.fulfill(
                    status=status,
                    content_type="application/json",
                    body=json.dumps({"detail": message, "error": {"code": f"http_{status}", "message": message}}, ensure_ascii=False),
                )
                return
            route.fulfill(
                status=200,
                content_type="application/json",
                headers={"ETag": '"rev-7"', "Cache-Control": "no-store"},
                body=json.dumps({"data": data, "revision": 7}, ensure_ascii=False),
            )
        except Exception:
            pass

    def release_all(self) -> None:
        for r in self.held_core:
            self.reply_core(r)
        for r in self.held_schedule:
            self.reply_schedule(r)
        self.held_core.clear()
        self.held_schedule.clear()


@pytest.fixture
def clean_page(browser: Browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    yield page, context
    context.close()


def test_s10a_loading_and_empty_and_filter_recovery(clean_page, server) -> None:
    page, _ = clean_page
    mock = _HomeMock(_make_board(modules=[], stages=[], tasks=[], risks=[], agenda=[]))
    mock.hold = True
    mock.install(page)

    page.goto(server["base_url"] + "/")
    deadline = time.monotonic() + 10
    while (not mock.held_core or not mock.held_schedule) and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert mock.held_core and mock.held_schedule, "首页未同时发出核心与排期请求"

    expect(page.locator("#stats")).to_have_attribute("aria-busy", "true")
    vals = page.locator("#stats .stat .v").all_inner_texts()
    assert [v.strip() for v in vals] == ["—"] * 5, f"加载期指标不应闪现 0: {vals}"
    expect(page.locator(".ui-skeleton").first).to_be_visible()
    expect(page.locator("#gantt-scroll")).to_have_attribute("aria-busy", "true")
    expect(page.get_by_test_id("gantt-loading")).to_be_visible()

    page.wait_for_timeout(1500)
    expect(page.locator("#stats")).to_have_attribute("aria-busy", "true")

    mock.hold = False
    mock.release_all()
    expect(page.locator("#stats")).to_have_attribute("aria-busy", "false")
    expect(page.get_by_test_id("gantt-empty")).to_be_visible()

    add_mod = page.locator("#gantt-add-module")
    add_mod.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#module-manager-dialog")).to_be_visible()
    page.keyboard.press("Escape")

    add_task = page.locator('[data-empty-add="task"]')
    expect(add_task).to_be_visible()
    add_task.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("v1-workspace")).to_be_visible()
    page.keyboard.press("Escape")
    if page.locator("[data-leave-discard]").is_visible():
        page.locator("[data-leave-discard]").click()
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()

    # S-10a 后半段：筛选无匹配后清空搜索恢复列表，新建主按钮键盘可达
    req_item = {
        "id": "REQ-G10-1", "title": "已有筛选需求", "requester": "林工", "proposed_at": "2026-12-01",
        "description": "描述", "status": "review", "version": "", "reason": "", "module_id": 1,
    }

    def handle_req(route):
        if route.request.method == "GET":
            route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"data": {"items": [req_item], "links": []}, "revision": 7}, ensure_ascii=False),
            )
        else:
            route.fallback()

    page.route(re.compile(r".*/api/v2/requirements(\?.*)?$"), handle_req)
    page.goto(server["base_url"] + "/requirements")
    expect(page.locator(".req-item")).to_have_count(1)
    search = page.locator("#search")
    search.fill("zzz-不存在")
    expect(page.locator(".req-item")).to_have_count(0)
    search.fill("")
    expect(page.locator(".req-item")).to_have_count(1)

    new_btn = page.get_by_test_id("req-new-btn")
    new_btn.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("req-drawer")).to_be_visible()


def test_s10b_partial_gantt_failure_isolated_and_retry_only_gantt(clean_page, server) -> None:
    page, _ = clean_page
    mock = _HomeMock().install(page)
    base = server["base_url"]

    page.goto(base + "/")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()
    baseline_stats = [v.strip() for v in page.locator("#stats .stat .v").all_inner_texts()]
    baseline_risk_count = page.locator("#risk-list .mini-row").count()
    baseline_bar_count = page.locator(".g-row.mod .bar").count()
    assert baseline_bar_count >= 3
    assert baseline_stats[2] != "0" and baseline_stats[4] != "0"

    mock.schedule_status = 500
    mock.schedule_error = "甘特排期模拟 500"
    mock.core_calls = 0
    mock.schedule_calls = 0
    page.reload()

    expect(page.locator(".gantt-error-banner")).to_be_visible()
    err_box = page.get_by_test_id("gantt-error")
    expect(err_box).to_be_visible()
    assert err_box.get_attribute("role") == "alert"
    expect(err_box).to_contain_text("甘特排期模拟 500")
    retry = page.locator("#gantt-retry")
    expect(retry).to_be_visible()
    expect(retry).to_be_enabled()

    expect(page.locator(".g-row.mod .bar")).to_have_count(0)
    expect(page.get_by_test_id("gantt-error-placeholder")).to_be_visible()
    assert [v.strip() for v in page.locator("#stats .stat .v").all_inner_texts()] == baseline_stats
    assert page.locator("#risk-list .mini-row").count() == baseline_risk_count
    expect(page.locator("#stats")).to_have_attribute("aria-busy", "false")

    core_before = mock.core_calls
    schedule_before = mock.schedule_calls
    mock.schedule_status = 200
    retry.click()

    expect(page.get_by_test_id("gantt-error")).to_have_count(0, timeout=5000)
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()
    assert page.locator(".g-row.mod .bar").count() == baseline_bar_count
    assert mock.core_calls == core_before, f"重试甘特不应重发核心接口: core {core_before}->{mock.core_calls}"
    assert mock.schedule_calls == schedule_before + 1
    assert [v.strip() for v in page.locator("#stats .stat .v").all_inner_texts()] == baseline_stats


def test_s10c_offline_persistent_write_blocked_and_reconnect(clean_page, server) -> None:
    page, context = clean_page
    mock = _HomeMock().install(page)
    base = server["base_url"]

    page.goto(base + "/")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()
    expect(page.locator("#keywork-list .mini-row").first).to_be_visible()

    mock.offline = True
    context.set_offline(True)
    banner = page.get_by_test_id("offline-banner")
    expect(banner).to_be_visible(timeout=5000)
    expect(banner).to_contain_text("离线")
    expect(banner).to_contain_text("已加载")

    page.get_by_test_id("offline-reconnect").click()
    page.wait_for_timeout(800)
    expect(banner).to_be_visible()
    expect(page.locator(".g-row.mod").first).to_be_visible()

    page.wait_for_timeout(8000)
    expect(banner).to_be_visible()
    expect(page.locator("#keywork-list .mini-row").first).to_be_visible()

    # 离线写操作：不显示成功保存，未提交输入保留
    page.evaluate("document.querySelector('#module-manager-dialog').showModal()")
    expect(page.locator("#module-manager-dialog")).to_be_visible()
    page.locator("#module-name").fill("离线新增模块草稿")
    page.locator('#module-add-form button[type="submit"]').click()
    page.wait_for_timeout(800)

    expect(page.locator("#module-name")).to_have_value("离线新增模块草稿")
    expect(page.locator("#module-manager-dialog")).to_be_visible()
    expect(banner).to_be_visible()
    toast_text = page.locator("#toast").inner_text() if page.locator("#toast").count() else ""
    assert "已新增模块" not in toast_text and "已保存" not in toast_text
    assert "离线" in page.locator("#module-add-form").inner_text() or "离线" in toast_text

    page.evaluate("document.querySelector('#module-manager-dialog').close()")
    expect(page.locator("#module-manager-dialog")).to_be_hidden()

    # 恢复网络后点击重新连接：离线提示消失且重新拉取到新数据
    new_mod = {"id": 777, "name": "恢复后新增模块", "orderNo": 3, "archived": False}
    mock.board["modules"].append(new_mod)
    mock.offline = False
    context.set_offline(False)
    expect(banner).to_be_visible()
    page.get_by_test_id("offline-reconnect").click()
    expect(banner).to_have_count(0, timeout=8000)
    expect(page.locator('.g-row.mod[data-mod="777"]')).to_be_visible(timeout=8000)
    expect(page.get_by_test_id("core-error-banner")).to_have_count(0)


@pytest.mark.parametrize("status", [401, 403])
def test_s10d_401_and_403_auth_states_no_retry_loop(clean_page, server, status: int) -> None:
    page, _ = clean_page
    mock = _HomeMock()
    mock.core_status = status
    mock.schedule_status = status
    mock.core_error = "未认证，请登录" if status == 401 else "无权访问该资源"
    mock.schedule_error = mock.core_error
    mock.install(page)

    page.goto(server["base_url"] + "/")
    box = page.get_by_test_id("home-auth-error")
    expect(box).to_be_visible()
    assert box.get_attribute("role") == "alert"
    expect(box).to_contain_text("登录状态已失效" if status == 401 else "没有查看项目数据的权限")

    vals = [v.strip() for v in page.locator("#stats .stat .v").all_inner_texts()]
    assert vals == ["—"] * 5, f"无权限时指标不得显示 0: {vals}"
    expect(page.locator("#stats")).to_have_attribute("aria-busy", "false")

    safe_link = page.get_by_test_id("home-safe-link")
    safe_link.focus()
    assert page.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')") == "home-safe-link"
    focus_style = safe_link.evaluate("el => { const s = getComputedStyle(el); return { style: s.outlineStyle, width: parseFloat(s.outlineWidth) }; }")
    assert focus_style["style"] != "none" and focus_style["width"] >= 2

    if status == 401:
        reauth = page.get_by_test_id("home-reauth-link")
        expect(reauth).to_be_visible()
        assert "next=" in (reauth.get_attribute("href") or "")
    else:
        assert page.get_by_test_id("home-reauth-link").count() == 0

    calls_after_load = mock.core_calls
    page.wait_for_timeout(5000)
    assert mock.core_calls - calls_after_load == 0
    assert mock.core_calls <= 2


def _seed_real_task(server) -> dict:
    base = server["base_url"]
    client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    rev = int(sess.get("revision") or 0)
    client.headers.update({"X-CSRF-Token": sess["csrf_token"], "X-Requested-With": "XMLHttpRequest", "Origin": base})

    def post(path: str, body: dict) -> dict:
        nonlocal rev
        r = client.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": f'"rev-{rev}"'})
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            rev = payload["revision"]
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]

    mod = post("/api/v2/modules", {"name": f"G10冲突模块{uuid.uuid4().hex[:5]}"})
    stage = post("/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": "冲突开发阶段",
        "plan_start": _iso(0), "plan_end": _iso(20),
    })
    task = post("/api/v2/records", {
        "kind": "task",
        "data": {
            "module_id": mod["id"], "stage_id": stage["id"], "title": "冲突原始标题",
            "owner": "林工", "detail": "冲突测试详情", "plan_start": _iso(1), "due_date": _iso(10), "status": "doing",
        },
    })
    client.close()
    return {"base": base, "task_id": task["id"]}


def test_s10e_409_conflict_preserves_local_input_and_choices(clean_page, server) -> None:
    page, _ = clean_page
    seed = _seed_real_task(server)
    patch_bodies: list = []
    attempts = {"n": 0}

    def handle_patch(route):
        if route.request.method != "PATCH":
            route.fallback()
            return
        attempts["n"] += 1
        patch_bodies.append(route.request.post_data)
        if attempts["n"] <= 4:
            route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({"detail": "版本冲突：他人已修改"}, ensure_ascii=False),
            )
        else:
            route.continue_()

    page.route(re.compile(rf".*/api/v2/records/task/{seed['task_id']}$"), handle_patch)
    page.goto(f"{seed['base']}/?rec=task:{seed['task_id']}")
    expect(page.locator("#tk-title")).to_have_value("冲突原始标题")

    mine_title = "我的本地未保存冲突标题"
    page.locator("#tk-title").fill(mine_title)
    page.locator("[data-ws-save]").first.click()

    dlg = page.get_by_test_id("conflict-dialog")
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text("数据已被他人修改")
    expect(page.locator("#tk-title")).to_have_value(mine_title)
    assert "已保存" not in page.locator("#toast").inner_text()

    # 1) 关闭冲突框继续编辑：草稿不丢
    dlg.get_by_role("button", name="继续编辑", exact=True).click()
    expect(dlg).to_be_hidden()
    expect(page.locator("#tk-title")).to_have_value(mine_title)
    expect(page.get_by_test_id("v1-workspace")).to_be_visible()

    # 2) 再次冲突后点「放弃修改并查看最新」：回写服务端值
    page.locator("[data-ws-save]").first.click()
    expect(dlg).to_be_visible()
    page.get_by_test_id("conflict-take-latest").click()
    expect(dlg).to_be_hidden()
    expect(page.locator("#tk-title")).to_have_value("冲突原始标题")

    # 3) 再次冲突后 Escape 关闭：本地草稿仍保留
    page.locator("#tk-title").fill(mine_title)
    page.locator("[data-ws-save]").first.click()
    expect(dlg).to_be_visible()
    page.keyboard.press("Escape")
    expect(dlg).to_be_hidden()
    expect(page.locator("#tk-title")).to_have_value(mine_title)

    # 4) 保留我的修改并基于最新版本重试：真实保存成功
    page.locator("[data-ws-save]").first.click()
    expect(dlg).to_be_visible()
    page.get_by_test_id("conflict-keep-mine").click()
    expect(dlg).to_be_hidden(timeout=10000)
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden(timeout=10000)

    client = httpx.Client(base_url=seed["base"], trust_env=False, timeout=20.0)
    detail = client.get(f"/api/v2/records/task/{seed['task_id']}").json()["data"]
    client.close()
    assert detail["title"] == mine_title
    assert attempts["n"] == 5, f"四次冲突各 1 次 + 保留重试 1 次，共 5 次 PATCH，实际 {attempts['n']}"


def test_s10f_gantt_keyboard_help_navigation_activation_and_escape(clean_page, server) -> None:
    page, _ = clean_page
    page_errors: list[str] = []
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    _HomeMock().install(page)
    page.goto(server["base_url"] + "/")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()

    sc = page.locator("#gantt-scroll")
    assert sc.get_attribute("tabindex") == "0"
    assert sc.get_attribute("aria-label") == "甘特图，可滚动查看排期"
    sc.focus()
    outline = sc.evaluate("el => { const s = getComputedStyle(el); return { style: s.outlineStyle, width: parseFloat(s.outlineWidth) }; }")
    assert outline["style"] != "none" and outline["width"] == 2

    toggle = page.locator("#gantt-toggle")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    actions = page.locator("#gantt-actions")
    expect(actions).to_be_visible()
    help_box = page.get_by_test_id("gantt-keyboard-help")
    expect(help_box).to_be_visible()
    help_text = help_box.inner_text()
    for word in ("方向键", "平移", "放大", "缩小", "Enter", "Esc"):
        assert word in help_text, f"键盘提示缺少 {word}: {help_text}"

    page.wait_for_timeout(300)
    sc.focus()
    max_scroll = sc.evaluate("el => el.scrollWidth - el.clientWidth")
    assert max_scroll > 200, f"甘特时间轴应横向超宽以验证键盘平移: max={max_scroll}"
    sc.evaluate("el => { el.scrollLeft = 250; }")
    page.wait_for_timeout(80)
    s0 = sc.evaluate("el => el.scrollLeft")
    assert s0 > 0
    page.keyboard.press("ArrowRight")
    s1 = sc.evaluate("el => el.scrollLeft")
    assert s1 > s0, f"ArrowRight 未平移: {s0} -> {s1}"
    page.keyboard.press("ArrowLeft")
    s2 = sc.evaluate("el => el.scrollLeft")
    assert s2 < s1

    page.keyboard.press("+")
    expect(page.locator("#zoom-reset")).to_contain_text("125%")
    page.keyboard.press("-")
    expect(page.locator("#zoom-reset")).to_contain_text("100%")

    # 原生 button 条目 Tab 可达与 aria-label 完整
    bar = page.locator('.g-row.mod .bar[data-stage="1003"]')
    assert bar.evaluate("el => el.tagName") == "BUTTON"
    assert bar.evaluate("el => el.tabIndex") == 0
    aria = bar.get_attribute("aria-label") or ""
    for part in ("交付保障模块", "系统测试阶段", _iso(29), _iso(48), "未开始"):
        assert part in aria, f"bar aria-label 缺少 {part}: {aria}"

    bar.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("v1-workspace")).to_be_visible()
    expect(page.locator("#ws-current")).to_contain_text("系统测试阶段")
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()

    # 聚焦窄条出现提示框后按 Esc 关闭提示，且焦点条不被固定左栏遮挡
    compact = page.locator('.g-row.mod .bar[data-stage="1004"]').first
    compact.focus()
    page.wait_for_timeout(150)
    tip = page.locator("#gantt-tip")
    expect(tip).to_be_visible()
    page.keyboard.press("Escape")
    expect(tip).to_be_hidden()

    boxes = page.evaluate(
        """() => {
            const bar = document.querySelector('.g-row.mod .bar[data-stage="1004"]').getBoundingClientRect();
            const label = document.querySelector('.g-row.mod .g-label').getBoundingClientRect();
            const sc = document.querySelector('#gantt-scroll').getBoundingClientRect();
            return { barRight: bar.right, barLeft: bar.left, labelRight: label.right, scLeft: sc.left, scRight: sc.right };
        }"""
    )
    assert boxes["barRight"] > boxes["labelRight"], f"聚焦条目被左栏遮挡: {boxes}"

    # Esc 也可关闭已打开的工具面板并把焦点还给触发按钮
    page.locator("#gantt-scroll").focus()
    page.keyboard.press("Escape")
    expect(actions).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    assert page_errors == [], f"页面异常: {page_errors}"


def test_s10g_equivalent_native_table_matches_gantt_data(clean_page, server) -> None:
    page, _ = clean_page
    _HomeMock().install(page)
    page.goto(server["base_url"] + "/")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()

    toggle = page.locator("#gantt-table-toggle")
    expect(toggle).to_be_visible()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")

    table = page.locator(".gantt-wrap table").first
    expect(table).to_be_visible()
    caption = table.locator("caption")
    assert caption.count() == 1 and caption.inner_text().strip()

    headers = table.locator('th[scope="col"]').all_inner_texts()
    for col in ("模块名称", "阶段名称", "状态", "计划开始日期", "计划完成日期"):
        assert col in headers, f"表格缺少列头 {col}: {headers}"

    checks = [
        (1002, ["核心研发模块", "开发实施阶段", "进行中", _iso(-9), _iso(15)]),
        (1003, ["交付保障模块", "系统测试阶段", "未开始", _iso(29), _iso(48)]),
    ]
    for sid, expected in checks:
        row = table.locator(f'tr[data-table-stage="{sid}"]')
        expect(row).to_be_visible()
        cells = row.locator("td").all_inner_texts()
        assert [c.strip() for c in cells[:5]] == expected
        bar_aria = page.locator(f'.g-row.mod .bar[data-stage="{sid}"]').get_attribute("aria-label") or ""
        for val in expected:
            assert val in bar_aria, f"甘特条 aria-label 与表格不一致: {val} 不在 {bar_aria}"

    assert table.locator("tbody tr").count() == page.locator(".g-row.mod .bar").count()


def _wide_board() -> dict:
    stages = []
    for i in range(13):
        start = date(2025, 6, 5) + timedelta(days=i * 85)
        end = start + timedelta(days=25)
        stages.append({
            "id": 2000 + i, "moduleId": 101 if i % 2 == 0 else 102, "seq": i + 1,
            "stageKey": "dev", "name": f"跨度阶段{i + 1}", "status": "in_progress",
            "planStart": start.isoformat(), "planEnd": end.isoformat(), "isEstimated": 0, "progress": 20,
        })
    return _make_board(stages=stages)


def _center_date_ms(page: Page) -> float:
    return page.evaluate(
        """() => {
            const sc = document.querySelector('#gantt-scroll');
            const scRect = sc.getBoundingClientRect();
            const centerX = scRect.left + scRect.width / 2;
            const cells = Array.from(document.querySelectorAll('.axis-m > div'));
            const originScreenX = cells[0].getBoundingClientRect().left - parseFloat(cells[0].style.left);
            const trackX = centerX - originScreenX;
            const hit = cells.find(c => {
                const l = parseFloat(c.style.left), w = parseFloat(c.style.width);
                return trackX >= l && trackX <= l + w;
            }) || cells[0];
            const l = parseFloat(hit.style.left), w = parseFloat(hit.style.width);
            const mi = Number(hit.getAttribute('data-month-index'));
            const year = Math.floor(mi / 12), month = mi % 12;
            const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
            const frac = Math.max(0, Math.min(1, (trackX - l) / w));
            return Date.UTC(year, month, 1) + frac * days * 86400000;
        }"""
    )


def test_s10h_zoom_center_date_anchor_limits_and_stable_typography(clean_page, server) -> None:
    page, _ = clean_page
    _HomeMock(_wide_board()).install(page)
    page.goto(server["base_url"] + "/")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()
    page.locator("#gantt-toggle").click()
    expect(page.locator("#gantt-actions")).to_be_visible()

    dims = page.evaluate(
        """() => {
            const sc = document.querySelector('#gantt-scroll');
            sc.scrollLeft = Math.round((sc.scrollWidth - sc.clientWidth) / 2);
            const label = document.querySelector('.g-row.mod .g-label');
            return { scrollLeft: sc.scrollLeft, max: sc.scrollWidth - sc.clientWidth, fontSize: getComputedStyle(label).fontSize, labelW: label.getBoundingClientRect().width };
        }"""
    )
    page.wait_for_timeout(150)
    assert dims["max"] > 400, f"时间轴应可横向滚动以验证中心锚定: {dims}"
    assert 0 < dims["scrollLeft"] < dims["max"]

    d0 = _center_date_ms(page)
    page.locator("#zoom-in").click()
    expect(page.locator("#zoom-reset")).to_contain_text("125%")
    page.wait_for_timeout(120)
    d1 = _center_date_ms(page)
    diff_in = abs(d1 - d0) / 86400000
    assert diff_in <= 2.0, f"放大后中心日期偏移 {diff_in:.2f} 天"

    dims_after = page.evaluate(
        """() => {
            const label = document.querySelector('.g-row.mod .g-label');
            return { fontSize: getComputedStyle(label).fontSize, labelW: label.getBoundingClientRect().width };
        }"""
    )
    assert dims_after["fontSize"] == dims["fontSize"]
    assert abs(dims_after["labelW"] - dims["labelW"]) < 1.0

    page.locator("#zoom-reset").click()
    expect(page.locator("#zoom-reset")).to_contain_text("100%")
    page.wait_for_timeout(120)
    d2 = _center_date_ms(page)
    diff_reset = abs(d2 - d0) / 86400000
    assert diff_reset <= 2.0, f"重置后中心日期偏移 {diff_reset:.2f} 天"

    # 限幅检查：60% 与 300%
    for _ in range(10):
        if page.locator("#zoom-out").is_disabled():
            break
        page.locator("#zoom-out").click()
        page.wait_for_timeout(60)
    expect(page.locator("#zoom-reset")).to_contain_text("60%")
    expect(page.locator("#zoom-out")).to_be_disabled()

    for _ in range(16):
        if page.locator("#zoom-in").is_disabled():
            break
        page.locator("#zoom-in").click()
        page.wait_for_timeout(60)
    expect(page.locator("#zoom-reset")).to_contain_text("300%")
    expect(page.locator("#zoom-in")).to_be_disabled()


def _http_session(base: str) -> tuple[httpx.Client, dict]:
    client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    client.headers.update({"X-CSRF-Token": sess["csrf_token"], "X-Requested-With": "XMLHttpRequest", "Origin": base})
    hb = client.get("/api/v2/home-board").json()
    st = {"rev": int(hb["revision"])}
    return client, st


def _api_write(client: httpx.Client, st: dict, method: str, path: str, body: dict, ok=(200, 201)) -> httpx.Response:
    resp = client.request(
        method, path, json=body,
        headers={"If-Match": f'"rev-{st["rev"]}"', "Idempotency-Key": uuid.uuid4().hex},
    )
    payload = resp.json()
    if isinstance(payload, dict) and isinstance(payload.get("revision"), int):
        st["rev"] = payload["revision"]
    assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
    return resp


def test_g10_r1_gantt_waits_core_metadata_no_fake_empty(clean_page, server) -> None:
    page, _ = clean_page
    board = _make_board()
    mode = {"core_hold": True, "core_status": 200}
    held_core: list = []
    sched_done = {"n": 0}

    def handle_core(route):
        if route.request.method != "GET":
            route.fallback()
            return
        if mode["core_hold"]:
            held_core.append(route)
            return
        if mode["core_status"] != 200:
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "核心元数据模拟500"}, ensure_ascii=False))
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": board, "revision": 7}, ensure_ascii=False))

    def handle_stages(route):
        if route.request.method != "GET":
            route.fallback()
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": _raw_stages(board), "revision": 9}, ensure_ascii=False))
        sched_done["n"] += 1

    page.route(re.compile(r".*/api/v2/home-board(\?.*)?$"), handle_core)
    page.route(re.compile(r".*/api/v2/stages(\?.*)?$"), handle_stages)

    page.goto(server["base_url"] + "/")
    deadline = time.monotonic() + 10
    while sched_done["n"] == 0 and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert sched_done["n"] > 0 and held_core, "排期应先成功返回且核心请求仍挂起"

    expect(page.locator("#gantt-scroll")).to_have_attribute("aria-busy", "true")
    expect(page.get_by_test_id("gantt-loading")).to_be_visible()
    expect(page.get_by_test_id("gantt-empty")).to_have_count(0)
    expect(page.locator(".gantt-wrap")).not_to_contain_text("暂无模块")
    expect(page.locator(".g-row.mod")).to_have_count(0)

    mode["core_hold"] = False
    for r in held_core:
        r.fulfill(status=200, content_type="application/json", body=json.dumps({"data": board, "revision": 7}, ensure_ascii=False))
    held_core.clear()

    expect(page.locator("#gantt-scroll")).to_have_attribute("aria-busy", "false")
    expect(page.locator(".g-row.mod")).to_have_count(2)
    expect(page.get_by_test_id("gantt-empty")).to_have_count(0)

    # 反向场景：排期成功但核心模块元数据失败时也不显示“暂无模块”假空态
    mode["core_status"] = 500
    page.reload()
    expect(page.get_by_test_id("gantt-module-error")).to_be_visible()
    expect(page.get_by_test_id("gantt-empty")).to_have_count(0)
    expect(page.locator(".gantt-wrap")).not_to_contain_text("暂无模块")


@pytest.mark.parametrize("order", ["core_first", "schedule_first"])
def test_g10_r1_write_if_match_uses_core_snapshot_both_orders(clean_page, server, order: str) -> None:
    page, _ = clean_page
    board = _make_board()
    core_rev, sched_rev = 41, 57
    held_second: list = []
    first_done = {"done": False}

    def handle_core(route):
        if route.request.method != "GET":
            route.fallback()
            return
        if order == "schedule_first":
            held_second.append(route)
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": board, "revision": core_rev}, ensure_ascii=False))
        first_done["done"] = True

    def handle_stages(route):
        if route.request.method != "GET":
            route.fallback()
            return
        if order == "core_first":
            held_second.append(route)
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": _raw_stages(board), "revision": sched_rev}, ensure_ascii=False))
        first_done["done"] = True

    record_if_match: list[str] = []
    stage_if_match: list[str] = []

    def handle_rec_patch(route):
        if route.request.method != "PATCH":
            route.fallback()
            return
        record_if_match.append(route.request.headers.get("if-match") or "")
        route.fulfill(status=412, content_type="application/json", body=json.dumps({"detail": "版本冲突"}, ensure_ascii=False))

    def handle_stg_patch(route):
        if route.request.method != "PATCH":
            route.fallback()
            return
        stage_if_match.append(route.request.headers.get("if-match") or "")
        route.fulfill(status=412, content_type="application/json", body=json.dumps({"detail": "版本冲突"}, ensure_ascii=False))

    page.route(re.compile(r".*/api/v2/home-board(\?.*)?$"), handle_core)
    page.route(re.compile(r".*/api/v2/stages(\?.*)?$"), handle_stages)
    page.route(re.compile(r".*/api/v2/records/task/501$"), handle_rec_patch)
    page.route(re.compile(r".*/api/v2/stages/1003$"), handle_stg_patch)

    page.goto(server["base_url"] + "/")
    deadline = time.monotonic() + 10
    while (not first_done["done"] or not held_second) and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert first_done["done"] and held_second

    for r in held_second:
        body = {"data": _raw_stages(board), "revision": sched_rev} if order == "core_first" else {"data": board, "revision": core_rev}
        r.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))
    held_second.clear()

    expect(page.locator("#stats")).to_have_attribute("aria-busy", "false")
    expect(page.locator(".g-row.mod .bar").first).to_be_visible()

    # 记录写入 If-Match 必须为核心快照 rev41，而非排期快照 rev57
    page.locator('#keywork-list .mini-row[data-task="501"] .mini-title').click()
    expect(page.locator("#tk-title")).to_be_visible()
    page.locator("#tk-title").fill("快照IfMatch验证标题")
    page.locator("#workspace [data-ws-save]").first.click()
    deadline = time.monotonic() + 5
    while not record_if_match and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert record_if_match and record_if_match[0] == '"rev-41"', f"记录写入 If-Match 错配: {record_if_match}"
    expect(page.get_by_test_id("conflict-dialog")).to_be_visible()
    page.get_by_test_id("conflict-dialog").get_by_role("button", name="继续编辑", exact=True).click()
    page.keyboard.press("Escape")
    if page.locator("[data-leave-discard]").is_visible():
        page.locator("[data-leave-discard]").click()
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()

    # 阶段写入同样绑定核心快照 rev41
    mod_btn = page.locator('button.g-label[data-toggle="102"]')
    if mod_btn.get_attribute("aria-expanded") != "true":
        mod_btn.click()
    page.locator('.g-row.stg .g-label button.name[data-stage="1003"]').click()
    expect(page.locator("#st-end")).to_be_visible()
    page.locator("#st-end").fill(_iso(50))
    page.locator("#st-save").click()
    deadline = time.monotonic() + 5
    while not stage_if_match and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert stage_if_match and stage_if_match[0] == '"rev-41"', f"阶段写入 If-Match 错配: {stage_if_match}"


def test_g10_r1_stale_core_form_blocked_by_real_concurrent_server_rev(clean_page, server) -> None:
    page, _ = clean_page
    seed = _seed_real_task(server)
    base = seed["base"]
    tid = seed["task_id"]
    client, st = _http_session(base)

    snap = client.get("/api/v2/home-board").json()
    snap_rev = int(snap["revision"])
    _api_write(client, st, "PATCH", f"/api/v2/records/task/{tid}", {"changes": {"owner": "外部并发负责人"}})
    _api_write(client, st, "POST", "/api/v2/modules", {"name": f"推进版本模块{uuid.uuid4().hex[:5]}"})
    assert st["rev"] > snap_rev

    patch_if_match: list[str] = []

    def on_request(req):
        if req.method == "PATCH" and f"/api/v2/records/task/{tid}" in req.url:
            patch_if_match.append(req.headers.get("if-match") or "")

    page.on("request", on_request)
    page.route(
        re.compile(r".*/api/v2/home-board(\?.*)?$"),
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(snap, ensure_ascii=False)),
    )
    # /stages 走真实后端，响应 revision 为最新 server_rev（高于核心快照 rev_snap）
    page.goto(f"{base}/?rec=task:{tid}")
    expect(page.locator("#tk-title")).to_have_value("冲突原始标题")

    page.locator("#tk-title").fill("本地旧核心快照表单标题")
    page.locator("#workspace [data-ws-save]").first.click()

    expect(page.get_by_test_id("conflict-dialog")).to_be_visible(timeout=10000)
    assert patch_if_match and patch_if_match[0] == f'"rev-{snap_rev}"', f"旧核心表单不应使用新排期/服务端 revision: {patch_if_match}"

    detail = client.get(f"/api/v2/records/task/{tid}").json()["data"]
    client.close()
    assert detail["title"] == "冲突原始标题", "旧核心表单静默覆盖了并发修改"
    assert detail["owner"] == "外部并发负责人", "外部并发修改被旧表单覆盖"
    expect(page.locator("#tk-title")).to_have_value("本地旧核心快照表单标题")


def test_g10_r1_duplicate_explicit_id_real_envelope_keeps_business_flow(clean_page, server) -> None:
    page, _ = clean_page
    base = server["base_url"]
    client, st = _http_session(base)
    mod = _api_write(client, st, "POST", "/api/v2/modules", {"name": f"R1显式ID模块{uuid.uuid4().hex[:5]}"}).json()["data"]
    stage = _api_write(client, st, "POST", "/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": "R1显式ID开发阶段",
        "plan_start": _iso(0), "plan_end": _iso(15),
    }).json()["data"]

    r_dup_mod = _api_write(client, st, "POST", "/api/v2/modules", {"id": mod["id"], "name": "另一个同名ID模块"}, ok=(409,))
    mod_err_payload = json.loads(r_dup_mod.text)
    assert r_dup_mod.status_code == 409 and mod_err_payload["error"]["code"] == "conflict"

    r_dup_stg = _api_write(client, st, "POST", "/api/v2/stages", {
        "id": stage["id"], "module_id": mod["id"], "stage_key": "dev", "name": "另一个同ID阶段",
        "plan_start": _iso(0), "plan_end": _iso(15),
    }, ok=(409,))
    stg_err_payload = json.loads(r_dup_stg.text)
    assert r_dup_stg.status_code == 409 and stg_err_payload["error"]["code"] == "conflict"
    client.close()

    mod_hits: list = []
    stg_hits: list = []

    def handle_mod_post(route):
        if route.request.method != "POST":
            route.fallback()
            return
        mod_hits.append(1)
        route.fulfill(status=r_dup_mod.status_code, content_type="application/json", body=r_dup_mod.text)

    def handle_stg_patch(route):
        if route.request.method != "PATCH":
            route.fallback()
            return
        stg_hits.append(1)
        route.fulfill(status=r_dup_stg.status_code, content_type="application/json", body=r_dup_stg.text)

    page.route(re.compile(r".*/api/v2/modules$"), handle_mod_post)
    page.route(re.compile(rf".*/api/v2/stages/{stage['id']}$"), handle_stg_patch)

    page.goto(base + "/")
    page.locator("#gantt-toggle").click()
    page.locator("#manage-modules").click()
    expect(page.locator("#module-manager-dialog")).to_be_visible()

    page.locator("#module-name").fill("显式ID冲突模块草稿")
    page.locator('#module-add-form button[type="submit"]').click()
    expect(page.locator("#module-manager-dialog .field-err")).to_contain_text("该 ID 已存在")
    expect(page.locator("#module-name")).to_have_value("显式ID冲突模块草稿")
    expect(page.get_by_test_id("conflict-dialog")).not_to_be_visible()
    assert len(mod_hits) == 1

    page.evaluate("document.querySelector('#module-manager-dialog').close()")
    page.locator("#gantt-toggle").click()
    expect(page.locator("#gantt-actions")).to_be_hidden()
    mod_btn = page.locator(f'button.g-label[data-toggle="{mod["id"]}"]')
    if mod_btn.get_attribute("aria-expanded") != "true":
        mod_btn.click()
    page.locator(f'.g-row.stg .g-label button.name[data-stage="{stage["id"]}"]').click()
    expect(page.locator("#st-status")).to_be_visible()

    page.locator("#st-status").select_option("in_progress")
    page.locator("#st-save").click()
    expect(page.locator("#workspace .field-err")).to_contain_text("该 ID 已存在")
    expect(page.locator("#st-status")).to_have_value("in_progress")
    expect(page.get_by_test_id("v1-workspace")).to_be_visible()
    expect(page.get_by_test_id("conflict-dialog")).not_to_be_visible()
    assert len(stg_hits) == 1, f"ID 冲突不应自动重发或进入版本冲突重试: {stg_hits}"

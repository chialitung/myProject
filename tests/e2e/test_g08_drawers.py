"""G-08 / S-08：三类真实业务抽屉的统一关闭、焦点、dirty guard 与 axe 证据。"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "UI验收" / "G01-G11" / "G-08"
AXE_CANDIDATES = [
    ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js",
    Path.home() / ".cache" / "tm-board2-build" / "web" / "node_modules" / "axe-core" / "axe.min.js",
]
PANEL_RULES = ("label", "aria-valid-attr-value", "aria-allowed-attr", "label-content-name-mismatch")
TODAY = date.today()


def iso(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


class SeedApi:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
        sess = self.client.get("/api/v2/session").json()
        self.csrf = sess["data"]["csrf_token"]
        self.rev = int(sess.get("revision") or 0)
        self.client.headers.update({
            "X-CSRF-Token": self.csrf,
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self.base,
        })

    def req(self, method: str, path: str, body=None, ok=(200, 201)) -> dict:
        headers = {}
        if method not in ("GET", "HEAD"):
            headers["Idempotency-Key"] = uuid.uuid4().hex
            headers["If-Match"] = f'"rev-{self.rev}"'
        resp = self.client.request(method, path, json=body, headers=headers)
        payload = resp.json()
        if isinstance(payload.get("revision"), int):
            self.rev = payload["revision"]
        assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
        return payload.get("data", payload)

    def create_module(self, name: str) -> dict:
        return self.req("POST", "/api/v2/modules", {"name": name})

    def create_stage(self, module_id: int, name: str) -> dict:
        return self.req("POST", "/api/v2/stages", {
            "module_id": module_id, "stage_key": "dev", "name": name,
            "plan_start": iso(-10), "plan_end": iso(20),
        })

    def create_task(self, module_id: int, stage_id: int, title: str) -> dict:
        return self.req("POST", "/api/v2/records", {
            "kind": "task",
            "data": {
                "title": title, "status": "todo", "owner": "张三",
                "module_id": module_id, "stage_id": stage_id,
                "detail": "详情正文内容", "plan_start": iso(-2), "due_date": iso(7),
            },
        })

    def ensure_person(self) -> str:
        people = self.req("GET", "/api/v2/stakeholders")
        active = [p for p in people if p.get("enabled") and p.get("active") is not False]
        if active:
            return active[0]["name"]
        created = self.req("POST", "/api/v2/stakeholders", {
            "name": f"抽屉人{uuid.uuid4().hex[:4]}", "role": "研发",
            "email": f"{uuid.uuid4().hex[:6]}@example.com", "note": "", "enabled": True,
        })
        return created["name"]

    def create_requirement(self, module_id: int, person: str, title: str) -> dict:
        item = {
            "id": "R" + uuid.uuid4().hex[:10].upper(), "title": title,
            "requester": person, "proposed_at": iso(0),
            "description": "需求详情描述", "status": "review",
            "version": "", "reason": "", "module_id": module_id,
        }
        links = self.req("GET", "/api/v2/requirements").get("links", [])
        self.req("POST", "/api/v2/requirements/save", {
            "item": item, "links": links, "create": True,
        })
        return item


@pytest.fixture
def seed(server):
    api = SeedApi(server["base_url"])
    person = api.ensure_person()
    mod = api.create_module(f"G08模块{uuid.uuid4().hex[:4]}")
    stg = api.create_stage(mod["id"], f"G08阶段{uuid.uuid4().hex[:4]}")
    t1 = api.create_task(mod["id"], stg["id"], f"G08卡片任务{uuid.uuid4().hex[:4]}")
    t2 = api.create_task(mod["id"], stg["id"], f"G08备用任务{uuid.uuid4().hex[:4]}")
    req_item = api.create_requirement(mod["id"], person, f"G08已有需求{uuid.uuid4().hex[:4]}")
    return {"api": api, "base": server["base_url"], "module": mod, "stage": stg, "tasks": [t1, t2], "req": req_item, "person": person}


@pytest.fixture
def real_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        context.close()
        assert errors == [], f"pageerror: {errors}"



def expect_leave_open(page: Page) -> None:
    page.wait_for_function("() => document.getElementById('leave-dialog')?.open === true")


def expect_leave_closed(page: Page) -> None:
    page.wait_for_function("() => document.getElementById('leave-dialog')?.open === false")


def take_shot(page: Page, slug: str) -> str:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    theme = page.evaluate("() => document.documentElement.getAttribute('data-theme') || 'default'")
    safe_theme = re.sub(r"[^a-zA-Z0-9_-]", "", str(theme)) or "default"
    filename = f"{slug}-1440x900-{safe_theme}.png"
    page.screenshot(path=str(EVIDENCE_DIR / filename), full_page=False)
    return filename


def axe_for_scope(page: Page, scenario: str, scope_name: str, selector: str | None) -> dict:
    axe_path = next((p for p in AXE_CANDIDATES if p.is_file()), None)
    assert axe_path is not None, f"缺少 axe.min.js: {AXE_CANDIDATES}"
    if not page.evaluate("() => typeof window.axe !== 'undefined'"):
        origin = page.evaluate("() => location.origin")
        url = f"{origin}/__tm2_local_axe__.js"
        page.route(url, lambda route: route.fulfill(
            status=200, content_type="application/javascript", body=axe_path.read_bytes(),
        ))
        page.add_script_tag(url=url)
        page.unroute(url)
    raw = page.evaluate(
        """async ({ scopeName, selector }) => {
            let ctx = document;
            if (scopeName === 'header') {
                const shell = document.querySelector('.ui-page-header-shell');
                ctx = (shell && shell.getClientRects().length > 0) ? shell
                    : document.querySelector('main header, .kanban-topbar, header');
            } else if (scopeName === 'panel') {
                ctx = document.querySelector(selector);
            }
            if (!ctx) return { error: 'context-not-found', selector };
            const r = await window.axe.run(ctx, { resultTypes: ['violations'] });
            let usedSelector = 'document';
            if (scopeName === 'header') usedSelector = (ctx.classList && ctx.classList.contains('ui-page-header-shell')) ? '.ui-page-header-shell' : (ctx.className ? ('header.' + String(ctx.className).trim().split(/\\s+/).join('.')) : ctx.tagName.toLowerCase());
            else if (scopeName === 'panel') usedSelector = selector;
            return {
                usedSelector,
                violations: r.violations.map((v) => ({
                    id: v.id, impact: v.impact, help: v.help,
                    nodes: v.nodes.map((n) => ({ targets: n.target, summary: n.failureSummary })),
                })),
            };
        }""",
        {"scopeName": scope_name, "selector": selector},
    )
    assert "error" not in raw, f"axe 上下文失败: {raw}"
    by_impact: dict[str, int] = {}
    for v in raw["violations"]:
        key = str(v["impact"])
        by_impact[key] = by_impact.get(key, 0) + 1
    record = {
        "scenario": scenario,
        "scope": scope_name,
        "selector": raw["usedSelector"],
        "total_violations": len(raw["violations"]),
        "critical_serious_count": sum(by_impact.get(k, 0) for k in ("critical", "serious")),
        "by_impact": by_impact,
        "violations": raw["violations"],
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / f"axe-{scenario}-{scope_name}.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    return record


def assert_panel_axe_clean(record: dict) -> None:
    assert record["critical_serious_count"] == 0, f"panel critical/serious 违规: {record}"
    bad_ids = {"label", "aria-valid-attr-value", "aria-allowed-attr", "label-content-name-mismatch"}
    found = [v for v in record["violations"] if v["id"] in bad_ids]
    assert not found, f"panel 指定规则违规: {found}"


def assert_tab_cycles_in_panel(page: Page, panel_selector: str, steps: int = 28) -> None:
    outside = []
    for _ in range(steps):
        page.keyboard.press("Tab")
        info = page.evaluate(
            "(sel) => { const p = document.querySelector(sel); const a = document.activeElement; return { inside: Boolean(p && a && p.contains(a)), tag: a?.tagName, cls: a?.className || '' }; }",
            panel_selector,
        )
        if not info["inside"]:
            outside.append(info)
    assert not outside, f"Tab 焦点逃出抽屉面板: {outside[:3]}"


def test_s08a_record_drawer_card_entry_guard_focus_chain(seed, real_page) -> None:
    page = real_page
    task = seed["tasks"][0]
    card_key = f"task:{task['id']}"
    page.goto(f"{seed['base']}/board")
    card = page.locator(f'.kanban-card[data-card-key="{card_key}"]')
    card.wait_for(timeout=15000)
    card.locator(".card-open").click()

    drawer = page.locator(f'.record-drawer[data-endpoint="{card_key}"]')
    expect(drawer).to_be_visible()
    expect(drawer.locator("h2.drawer-title")).to_have_text(task["title"])
    assert drawer.get_attribute("role") == "dialog"
    assert drawer.get_attribute("aria-modal") == "true"
    assert page.evaluate("() => document.getElementById('app')?.hasAttribute('inert')") is True

    chrome = page.evaluate(
        """(sel) => {
            const d = document.querySelector(sel);
            const h = d.querySelector('.ui-drawer-header');
            const b = d.querySelector('.ui-drawer-body');
            const f = d.querySelector('.ui-drawer-footer');
            return {
                closeFirst: h.firstElementChild.classList.contains('ui-close-btn'),
                closeBeforeTitle: Boolean(h.querySelector('.ui-close-btn').compareDocumentPosition(h.querySelector('h2')) & Node.DOCUMENT_POSITION_FOLLOWING),
                editLast: f.lastElementChild.getAttribute('data-testid') === 'drawer-edit-btn',
                bodyOverflowY: getComputedStyle(b).overflowY,
                footerVisibleBottom: f.getBoundingClientRect().bottom <= window.innerHeight + 1,
            };
        }""",
        f'.record-drawer[data-endpoint="{card_key}"]',
    )
    assert chrome["closeFirst"] and chrome["closeBeforeTitle"] and chrome["editLast"], chrome
    assert chrome["bodyOverflowY"] in ("auto", "scroll") and chrome["footerVisibleBottom"], chrome
    take_shot(page, "s08a-board-card-record-detail")

    page.keyboard.press("Control+k")
    expect(page.get_by_test_id("command-palette")).to_have_count(0)

    drawer.get_by_test_id("drawer-edit-btn").click()
    drawer.get_by_test_id("form-title").locator("input").fill("记录抽屉脏草稿S08a")
    drawer.locator(".ui-drawer-header .ui-close-btn").click()
    guard = page.get_by_role("alertdialog", name="保存对当前记录的修改？")
    expect(guard).to_be_visible()
    expect(drawer).to_be_visible()
    guard.locator('[data-dirty-action="stay"]').click()
    expect(guard).to_have_count(0)
    expect(drawer.get_by_test_id("form-title").locator("input")).to_have_value("记录抽屉脏草稿S08a")

    page.keyboard.press("Escape")
    expect(guard).to_be_visible()
    page.keyboard.press("Escape")
    expect(guard).to_have_count(0)
    expect(drawer).to_be_visible()
    assert drawer.get_by_test_id("form-title").locator("input").input_value() == "记录抽屉脏草稿S08a"

    drawer.locator(".ui-drawer-header .ui-close-btn").click()
    expect(guard).to_be_visible()
    guard.locator('[data-dirty-action="discard"]').click()
    expect(drawer).to_have_count(0)
    page.wait_for_function("() => !new URLSearchParams(location.search).get('rec')")
    page.wait_for_function(
        "(key) => document.activeElement && document.activeElement.classList.contains('card-open') && document.activeElement.closest('[data-card-key]')?.getAttribute('data-card-key') === key",
        arg=card_key,
    )

    # 原卡片从 DOM 消失后，焦点回退到 kanban-new-btn 或 main
    card.locator(".card-open").click()
    expect(drawer).to_be_visible()
    page.evaluate(
        "(key) => document.querySelectorAll('[data-card-key]').forEach((el) => { if (el.getAttribute('data-card-key') === key) el.remove(); })",
        arg=card_key,
    )
    page.keyboard.press("Escape")
    expect(page.locator(f'.record-drawer[data-endpoint="{card_key}"]')).to_have_count(0)
    page.wait_for_function(
        "() => { const a = document.activeElement; return a && a !== document.body && (a.matches('[data-testid=\"kanban-new-btn\"]') || a.tagName === 'MAIN'); }"
    )


def test_s08b_board_create_real_entry_guard_overlay_and_save_retry(seed, real_page) -> None:
    page = real_page
    page.goto(f"{seed['base']}/board")
    page.get_by_test_id("kanban-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    drawer = page.get_by_test_id("v1-workspace")
    expect(drawer).to_be_visible()
    box = drawer.bounding_box()
    assert abs(box["width"] - 560) <= 1, box
    chrome = page.evaluate(
        """() => {
            const d = document.querySelector('[data-testid="v1-workspace"]');
            const h = d.querySelector('.ui-drawer-header');
            const f = d.querySelector('.ui-drawer-footer');
            return {
                closeFirst: h.firstElementChild.classList.contains('ui-close-btn'),
                lastText: f.lastElementChild.textContent.trim(),
                prevText: f.lastElementChild.previousElementSibling.textContent.trim(),
                appInert: document.getElementById('app')?.hasAttribute('inert'),
            };
        }"""
    )
    assert chrome == {"closeFirst": True, "lastText": chrome["lastText"], "prevText": "取消", "appInert": True}
    assert chrome["lastText"].startswith("创建")
    take_shot(page, "s08b-kanban-new-board-create-default")

    page.locator("#tk-title").fill("看板新建未保存标题")
    page.locator(".board-create-close").click()
    leave = page.locator("#leave-dialog")
    expect_leave_open(page)
    text = leave.inner_text()
    for word in ("继续编辑", "放弃修改", "保存并关闭"):
        assert word in text
    page.keyboard.press("Control+k")
    expect(page.get_by_test_id("command-palette")).to_have_count(0)
    assert drawer.is_visible()
    leave.locator("[data-leave-stay]").click()
    expect_leave_closed(page)
    assert page.locator("#tk-title").input_value() == "看板新建未保存标题"

    # Escape 第一次只开确认，第二次只关确认层；再次 Escape 后放弃才关闭抽屉
    page.keyboard.press("Escape")
    expect_leave_open(page)
    page.keyboard.press("Escape")
    expect_leave_closed(page)
    expect(drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect_leave_open(page)
    leave.locator("[data-leave-discard]").click()
    expect(drawer).to_be_hidden(timeout=8000)
    page.wait_for_function("() => document.activeElement && document.activeElement.getAttribute('data-testid') === 'kanban-new-btn'")

    # 遮罩关闭也进入三选守卫
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    expect(page.locator("#tk-title")).to_be_visible()
    page.locator("#tk-title").fill("遮罩关闭草稿")
    page.locator("#board-editor-mask").click(position={"x": 10, "y": 400})
    expect_leave_open(page)
    leave.locator("[data-leave-stay]").click()
    expect(page.locator("#tk-title")).to_have_value("遮罩关闭草稿")

    # 保存并关闭 500 保留抽屉与输入，重试 200 后真正关闭
    create_calls = {"n": 0}

    def handle_create(route):
        if route.request.method != "POST":
            return route.fallback()
        create_calls["n"] += 1
        if create_calls["n"] == 1:
            return route.fulfill(
                status=500, content_type="application/json",
                body=json.dumps({"detail": "看板新建注入500", "error": {"code": "internal", "message": "看板新建注入500"}}),
            )
        return route.fallback()

    page.route(re.compile(r".*/api/v2/records(\?.*)?$"), handle_create)
    page.locator("#tk-title").fill("看板新建500保护标题")
    page.locator("#tk-module").select_option(str(seed["module"]["id"]))
    page.locator("#tk-stage").select_option(str(seed["stage"]["id"]))
    page.locator("#tk-due").fill(iso(6))
    page.locator("#tk-owner").fill("周工")
    page.locator("#tk-detail").fill("保存失败保留的详情内容")

    page.keyboard.press("Escape")
    expect_leave_open(page)
    leave.locator("[data-leave-save]").click()
    expect_leave_open(page)
    expect(page.get_by_test_id("leave-save-error")).to_be_visible(timeout=10000)
    expect(drawer).to_be_visible()
    assert page.locator("#tk-title").input_value() == "看板新建500保护标题"
    assert create_calls["n"] == 1

    page.keyboard.press("Escape")
    expect_leave_closed(page)
    expect(drawer).to_be_visible()

    page.locator("#tk-save").click()
    expect(drawer).to_be_hidden(timeout=15000)
    assert create_calls["n"] == 2


def test_s08c_requirements_drawer_real_entry_contract(seed, real_page) -> None:
    page = real_page
    page.goto(f"{seed['base']}/requirements")
    page.get_by_test_id("req-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()

    metrics = page.evaluate(
        """() => {
            const d = document.querySelector('[data-testid="req-drawer"]');
            const h = d.querySelector('.ui-drawer-header');
            const btn = h.querySelector('.ui-close-btn');
            const r = btn.getBoundingClientRect();
            return {
                closeFirst: h.firstElementChild === btn,
                hasTestId: btn.getAttribute('data-testid') === 'req-drawer-close',
                w: r.width, h: r.height,
                beforeTitle: Boolean(btn.compareDocumentPosition(document.getElementById('dt')) & Node.DOCUMENT_POSITION_FOLLOWING),
                ariaModal: d.getAttribute('aria-modal'),
            };
        }"""
    )
    assert metrics["closeFirst"] and metrics["hasTestId"] and metrics["beforeTitle"], metrics
    assert abs(metrics["w"] - 28) <= 1 and abs(metrics["h"] - 28) <= 1, metrics
    assert metrics["ariaModal"] == "true"
    take_shot(page, "s08c-req-new-default")

    page.get_by_test_id("req-drawer-close").click()
    expect(drawer).to_have_count(0)
    expect(page.get_by_test_id("req-new-btn")).to_be_focused()

    page.get_by_test_id("req-new-btn").click()
    page.get_by_test_id("req-title").fill("需求脏草稿S08c")
    page.get_by_test_id("req-drawer-close").click()
    guard = page.get_by_role("alertdialog", name="保存对当前需求的修改？")
    expect(guard).to_be_visible()
    expect(drawer).to_be_visible()
    guard.locator('[data-dirty-action="stay"]').click()
    expect(guard).to_have_count(0)
    assert page.get_by_test_id("req-title").input_value() == "需求脏草稿S08c"

    page.keyboard.press("Escape")
    expect(guard).to_be_visible()
    guard.locator('[data-dirty-action="discard"]').click()
    expect(drawer).to_have_count(0)
    expect(page.get_by_test_id("req-new-btn")).to_be_focused()

    # 已有需求编辑：submit 类型保存按钮，pending 禁用显示保存中，500 抽屉保留且报错
    page.locator("tr.req-item button.req-title-btn").first.click()
    expect(drawer).to_be_visible()
    save_btn = page.get_by_test_id("req-save-btn")
    assert save_btn.get_attribute("type") == "submit"
    page.get_by_test_id("req-title").fill(f"{seed['req']['title']}改")

    held: list = []
    pattern = re.compile(r".*/api/v2/requirements/save(\?.*)?$")

    def hold_save(route):
        if route.request.method == "POST":
            held.append(route)
        else:
            route.fallback()

    page.route(pattern, hold_save)
    save_btn.click()
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert held, "保存请求未发出"
    expect(save_btn).to_be_disabled()
    assert save_btn.inner_text().strip() == "保存中…"
    held[0].fulfill(
        status=500, content_type="application/json",
        body=json.dumps({"detail": "需求保存500", "error": {"code": "internal", "message": "需求保存500"}}),
    )
    expect(page.get_by_test_id("req-error")).to_be_visible(timeout=10000)
    expect(drawer).to_be_visible()
    assert page.get_by_test_id("req-title").input_value() == f"{seed['req']['title']}改"
    take_shot(page, "s08c-req-edit-save500")


def test_s08d_real_entry_drawers_axe_three_scopes_and_focus_stack(seed, real_page) -> None:
    page = real_page
    summary: list[dict] = []

    page.goto(f"{seed['base']}/board")
    page.get_by_test_id("kanban-new-btn").wait_for(timeout=15000)
    axe_for_scope(page, "no-modal-board", "document", None)
    page.goto(f"{seed['base']}/requirements")
    page.get_by_test_id("req-new-btn").wait_for(timeout=15000)
    page.wait_for_timeout(300)
    axe_for_scope(page, "no-modal-requirements", "document", None)

    def scan_scenario(name: str, panel_selector: str, shot_slug: str) -> None:
        page.wait_for_function(
            "() => document.getAnimations().filter((a) => !a.effect || a.effect.getComputedTiming().iterations !== Infinity).every((a) => a.playState === 'finished' || a.playState === 'idle')"
        )
        records = [
            axe_for_scope(page, name, "document", None),
            axe_for_scope(page, name, "header", ".ui-page-header-shell"),
            axe_for_scope(page, name, "panel", panel_selector),
        ]
        assert records[0]["critical_serious_count"] == 0, f"{name} document axe: {records[0]}"
        assert records[1]["critical_serious_count"] == 0, f"{name} header axe: {records[1]}"
        assert_panel_axe_clean(records[2])
        shot = take_shot(page, shot_slug)
        assert_tab_cycles_in_panel(page, panel_selector, steps=24)
        summary.append({
            "scenario": name,
            "screenshot": shot,
            "document_critical_serious": records[0]["critical_serious_count"],
            "header_critical_serious": records[1]["critical_serious_count"],
            "panel_critical_serious": records[2]["critical_serious_count"],
        })

    # 1. 看板卡片记录抽屉：详情态 + 编辑错误态
    task = seed["tasks"][0]
    page.goto(f"{seed['base']}/board")
    page.locator(f'.kanban-card[data-card-key="task:{task["id"]}"] .card-open').wait_for(timeout=15000)
    page.locator(f'.kanban-card[data-card-key="task:{task["id"]}"] .card-open').click()
    record_sel = '.record-drawer[data-depth="0"]'
    expect(page.locator(record_sel)).to_be_visible()
    scan_scenario("record-detail", record_sel, "s08d-board-card-record-detail-axe")

    page.locator(record_sel).get_by_test_id("drawer-edit-btn").click()
    page.locator(record_sel).get_by_test_id("form-title").locator("input").fill("")
    page.locator(record_sel).get_by_test_id("form-save-btn").click()
    expect(page.locator(record_sel).get_by_test_id("form-error-banner")).to_be_visible()
    scan_scenario("record-edit-error", record_sel, "s08d-board-card-record-edit-error-axe")
    page.keyboard.press("Escape")
    expect(page.get_by_role("alertdialog", name="保存对当前记录的修改？")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("alertdialog", name="保存对当前记录的修改？")).to_have_count(0)
    expect(page.locator(record_sel)).to_be_visible()

    # 2. 看板新建抽屉：新建默认态 + 表单错误态
    page.goto(f"{seed['base']}/board")
    page.get_by_test_id("kanban-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    board_panel = '[data-testid="v1-workspace"]'
    expect(page.locator("#tk-title")).to_be_visible()
    scan_scenario("board-create-default", board_panel, "s08d-kanban-new-board-create-default-axe")

    page.locator("#tk-save").click()
    expect(page.locator("#tk-title")).to_have_attribute("aria-invalid", "true")
    scan_scenario("board-create-error", board_panel, "s08d-kanban-new-board-create-error-axe")

    # 3. 需求抽屉：已有需求默认详情态 + 编辑错误态（新建入口亦在 S-08c 覆盖）
    page.goto(f"{seed['base']}/requirements")
    page.locator("tr.req-item button.req-title-btn").first.wait_for(timeout=15000)
    page.locator("tr.req-item button.req-title-btn").first.click()
    req_panel = "#drawer"
    expect(page.locator(req_panel)).to_be_visible()
    scan_scenario("requirements-detail", req_panel, "s08d-req-row-requirements-detail-axe")

    page.get_by_test_id("req-title").fill("")
    page.get_by_test_id("req-save-btn").click()
    expect(page.locator("#title")).to_have_attribute("aria-invalid", "true")
    scan_scenario("requirements-edit-error", req_panel, "s08d-req-edit-error-axe")

    page.keyboard.press("Escape")
    guard = page.get_by_role("alertdialog", name="保存对当前需求的修改？")
    expect(guard).to_be_visible()
    page.keyboard.press("Escape")
    expect(guard).to_have_count(0)
    expect(page.locator(req_panel)).to_be_visible()

    (EVIDENCE_DIR / "s08d-axe-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8",
    )

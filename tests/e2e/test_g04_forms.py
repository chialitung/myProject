"""G-04 / S-04：真实业务入口的表单错误关联、首错焦点与保存失败草稿保护。"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from datetime import date, timedelta

import httpx
import pytest
from playwright.sync_api import Page, expect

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
                "detail": "初始详情内容", "result": "初始结果内容",
                "plan_start": iso(-2), "due_date": iso(7),
            },
        })

    def create_requirement(self, module_id: int, title: str) -> dict:
        item = {
            "id": "R" + uuid.uuid4().hex[:10].upper(), "title": title,
            "requester": self.person_name, "proposed_at": iso(0),
            "description": "已有需求描述内容", "status": "review",
            "version": "", "reason": "", "module_id": module_id,
        }
        links = self.req("GET", "/api/v2/requirements").get("links", [])
        self.req("POST", "/api/v2/requirements/save", {
            "item": item, "links": links, "create": True,
        })
        return item

    def ensure_person(self) -> str:
        people = self.req("GET", "/api/v2/stakeholders")
        active = [p for p in people if p.get("enabled") and p.get("active") is not False]
        if active:
            return active[0]["name"]
        created = self.req("POST", "/api/v2/stakeholders", {
            "name": f"测试人{uuid.uuid4().hex[:4]}", "role": "研发",
            "email": f"{uuid.uuid4().hex[:6]}@example.com", "note": "", "enabled": True,
        })
        return created["name"]



G04_EVIDENCE_DIR = Path(__file__).resolve().parents[2] / "UI验收" / "G01-G11" / "G-04"


def save_g04_shot(page: Page, slug: str) -> None:
    G04_EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    theme = page.evaluate("() => document.documentElement.getAttribute('data-theme') || 'default'")
    page.screenshot(path=str(G04_EVIDENCE_DIR / f"{slug}-1440x900-{theme}.png"), full_page=False)


@pytest.fixture
def seed(server):
    api = SeedApi(server["base_url"])
    person_name = api.ensure_person()
    api.person_name = person_name
    mod = api.create_module(f"G04模块{uuid.uuid4().hex[:4]}")
    stg = api.create_stage(mod["id"], f"G04阶段{uuid.uuid4().hex[:4]}")
    task = api.create_task(mod["id"], stg["id"], f"G04记录{uuid.uuid4().hex[:4]}")
    req_item = api.create_requirement(mod["id"], f"G04需求{uuid.uuid4().hex[:4]}")
    return {"api": api, "base": server["base_url"], "module": mod, "stage": stg, "task": task, "req": req_item, "person": person_name}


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


def assert_all_invalid_described_by(page: Page, scope_selector: str) -> int:
    report = page.evaluate(
        """(scopeSel) => {
            const scope = document.querySelector(scopeSel);
            if (!scope) return { error: 'scope-not-found:' + scopeSel };
            const invalids = Array.from(scope.querySelectorAll('[aria-invalid="true"]'));
            return {
                count: invalids.length,
                items: invalids.map((el) => {
                    const ids = (el.getAttribute('aria-describedby') || '').trim().split(/\\s+/).filter(Boolean);
                    const nodes = ids.map((id) => document.getElementById(id));
                    const visibleText = nodes.some((n) => n && n.getClientRects().length > 0 && (n.textContent || '').trim().length > 0);
                    return {
                        tag: el.tagName, id: el.id, role: el.getAttribute('role'),
                        describedby: el.getAttribute('aria-describedby') || '',
                        allIdsExist: ids.length > 0 && nodes.every(Boolean),
                        visibleText,
                    };
                }),
            };
        }""",
        scope_selector,
    )
    assert "error" not in report, report
    assert report["count"] > 0, f"{scope_selector} 未找到 aria-invalid=true 控件"
    for item in report["items"]:
        assert item["allIdsExist"] and item["visibleText"], f"错误关联不完整: {item}"
    return report["count"]


def assert_focus_unobscured(page: Page, panel_selector: str, expected_selector: str) -> None:
    info = page.evaluate(
        """(panelSel) => {
            const panel = document.querySelector(panelSel);
            const el = document.activeElement;
            if (!panel || !el || el === document.body) return { error: 'no-active-field' };
            const r = el.getBoundingClientRect();
            const h = panel.querySelector('.ui-drawer-header')?.getBoundingClientRect();
            const f = panel.querySelector('.ui-drawer-footer')?.getBoundingClientRect();
            const topBound = h ? h.bottom : 0;
            const bottomBound = f ? f.top : window.innerHeight;
            const pts = [
                [r.left + r.width / 2, r.top + Math.min(3, r.height / 2)],
                [r.left + r.width / 2, r.top + r.height / 2],
            ];
            const hits = pts.map(([x, y]) => {
                const target = document.elementFromPoint(x, y);
                return Boolean(target && (el.contains(target) || target.contains(el)));
            });
            return {
                tag: el.tagName, id: el.id, testid: el.getAttribute('data-testid'),
                rectTop: r.top, rectBottom: r.bottom, headerBottom: topBound, footerTop: bottomBound,
                hits,
            };
        }""",
        panel_selector,
    )
    assert "error" not in info, info
    matches = page.evaluate(
        "([panelSel, sel]) => { const el = document.activeElement; return Boolean(el && document.querySelector(panelSel)?.contains(el) && el.matches(sel)); }",
        [panel_selector, expected_selector],
    )
    assert matches, f"首错焦点不在预期控件: {info} expected {expected_selector}"
    assert info["rectTop"] >= info["headerBottom"] - 1, f"首错被抽屉标题栏遮挡: {info}"
    assert info["rectBottom"] <= info["footerTop"] + 1 and info["rectBottom"] <= 900 + 1, f"首错被底栏遮挡: {info}"
    assert all(info["hits"]), f"首错中心点被浮层遮挡: {info}"


def test_s04a_record_drawer_select_and_rich_first_focus(seed, real_page) -> None:
    page = real_page
    page.goto(f"{seed['base']}/board")
    card = page.locator(f'.kanban-card[data-card-key="task:{seed["task"]["id"]}"]')
    card.wait_for(timeout=15000)
    card.locator(".card-open").click()

    drawer = page.locator(".record-drawer").first
    expect(drawer).to_be_visible()
    drawer.get_by_test_id("drawer-edit-btn").click()
    expect(drawer.get_by_test_id("record-form")).to_be_visible()
    expect(drawer.locator(".ProseMirror").first).to_be_visible(timeout=15000)

    drawer.get_by_test_id("form-title").locator("input").fill("")
    page.locator("#record-stage-select").evaluate(
        "el => { el.selectedIndex = 0; el.dispatchEvent(new Event('change', { bubbles: true })); }"
    )
    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer.get_by_test_id("form-error-banner")).to_be_visible()
    expect(drawer.get_by_test_id("record-form")).to_be_visible()

    assert_all_invalid_described_by(page, ".record-drawer .record-form")
    expect(page.locator("#record-stage-select")).to_have_attribute("aria-invalid", "true")
    assert_focus_unobscured(page, ".record-drawer", '[data-testid="form-title"] input')
    save_g04_shot(page, "s04a-board-card-record-first-invalid")


def test_s04a_and_s04c_board_create_v1_first_error_and_date_association(seed, real_page) -> None:
    page = real_page
    page.goto(f"{seed['base']}/board")
    page.get_by_test_id("kanban-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-task").click()
    drawer = page.get_by_test_id("v1-workspace")
    expect(drawer).to_be_visible()
    expect(page.locator("#tk-title")).to_be_visible()

    page.locator("#tk-save").click()
    expect(page.locator("#tk-title")).to_have_attribute("aria-invalid", "true")
    assert_all_invalid_described_by(page, '[data-testid="v1-workspace"]')
    assert_focus_unobscured(page, '[data-testid="v1-workspace"]', "#tk-title")
    save_g04_shot(page, "s04c-board-create-v1-first-invalid")

    page.locator("#tk-title").fill("已修正标题G04")
    expect(page.locator("#tk-title")).not_to_have_attribute("aria-invalid", "true")

    page.locator("#tk-module").select_option(str(seed["module"]["id"]))
    page.locator("#tk-stage").select_option(str(seed["stage"]["id"]))
    page.locator("#tk-owner").fill("林工")
    page.locator("#tk-due").fill(iso(5))
    page.locator("#tk-detail").fill("计划日期冲突验证描述")
    page.locator("#tk-plan-start").fill(iso(10))
    page.locator("#tk-save").click()
    expect(page.locator("#tk-plan-start")).to_have_attribute("aria-invalid", "true")
    desc_id = page.locator("#tk-plan-start").get_attribute("aria-describedby")
    assert desc_id and page.locator(f"#{desc_id}").inner_text().strip()
    assert_all_invalid_described_by(page, '[data-testid="v1-workspace"]')
    assert_focus_unobscured(page, '[data-testid="v1-workspace"]', "#tk-plan-start")

    page.locator("#tk-plan-start").fill("")
    expect(page.locator("#tk-plan-start")).not_to_have_attribute("aria-invalid", "true")
    assert page.locator("#tk-plan-start").get_attribute("aria-describedby") is None

    page.locator("#board-editor-mask").click(position={"x": 10, "y": 400})
    if page.evaluate("() => document.getElementById('leave-dialog')?.open"):
        page.locator('[data-leave-discard]').click()
    expect(drawer).to_be_hidden(timeout=8000)

    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-agenda").click()
    expect(page.locator("#ag-title")).to_be_visible()
    page.locator("#ag-title").fill("事项完成日期校验")
    page.locator('[data-seg="ag-status"] [data-val="done"]').click()
    page.locator("#ag-date").fill("")
    page.locator("#ag-save").click()
    expect(page.locator("#ag-date")).to_have_attribute("aria-invalid", "true")
    ag_desc = page.locator("#ag-date").get_attribute("aria-describedby")
    assert ag_desc and page.locator(f"#{ag_desc}").inner_text().strip()
    assert_focus_unobscured(page, '[data-testid="v1-workspace"]', "#ag-date")


def test_s04b_requirements_field_errors_child_dialog_and_item_clear(seed, real_page) -> None:
    page = real_page
    page.goto(f"{seed['base']}/requirements")
    page.get_by_test_id("req-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    expect(page.locator("#req-description.ProseMirror")).to_be_visible(timeout=15000)

    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-error")).to_be_visible()
    expect(page.locator("#title")).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_test_id("req-requester")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#req-description.ProseMirror")).to_have_attribute("aria-invalid", "true")
    assert_all_invalid_described_by(page, "#edit")
    assert_focus_unobscured(page, '[data-testid="req-drawer"]', "#title")

    page.get_by_test_id("req-title").fill("补齐后的需求标题")
    expect(page.locator("#title")).not_to_have_attribute("aria-invalid", "true")
    page.get_by_test_id("req-requester").select_option(seed["person"])
    expect(page.get_by_test_id("req-requester")).not_to_have_attribute("aria-invalid", "true")
    page.locator("#req-description.ProseMirror").click()
    page.keyboard.insert_text("补齐后的需求描述正文")
    page.get_by_test_id("req-save-btn").click()
    expect(drawer).to_have_count(0, timeout=15000)

    page.get_by_test_id("req-new-btn").click()
    expect(drawer).to_be_visible()
    page.get_by_test_id("req-link-new-open").click()
    child_title = page.get_by_test_id("req-new-link-title")
    expect(child_title).to_be_visible()
    child_title.fill("")
    page.get_by_test_id("req-new-link-requester").fill("")
    page.get_by_test_id("req-link-new-confirm").click()

    expect(child_title).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_test_id("req-new-link-requester")).to_have_attribute("aria-invalid", "true")
    child_desc = page.locator("#req-link-child-desc.ProseMirror")
    expect(child_desc).to_have_attribute("aria-invalid", "true")
    title_desc = child_title.get_attribute("aria-describedby")
    assert title_desc and page.locator(f"#{title_desc}").inner_text().strip()
    assert_all_invalid_described_by(page, ".req-link-child-dialog")
    expect(child_title).to_be_focused()

    child_title.fill("子需求标题已填")
    expect(child_title).not_to_have_attribute("aria-invalid", "true")
    expect(page.get_by_role("dialog", name="新建需求并关联")).to_be_visible()


def test_s04d_save_500_preserves_record_fields_rich_text_and_dirty_guard(seed, real_page) -> None:
    page = real_page
    patch_calls = {"n": 0}
    pattern = re.compile(r".*/api/v2/records/task/\d+(\?.*)?$")

    def handle_patch(route):
        if route.request.method != "PATCH":
            return route.fallback()
        patch_calls["n"] += 1
        if patch_calls["n"] == 1:
            return route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "注入保存500错误", "error": {"code": "internal", "message": "注入保存500错误"}}),
            )
        return route.fallback()

    page.route(pattern, handle_patch)
    page.goto(f"{seed['base']}/board")
    card = page.locator(f'.kanban-card[data-card-key="task:{seed["task"]["id"]}"]')
    card.wait_for(timeout=15000)
    card.locator(".card-open").click()
    drawer = page.locator(".record-drawer").first
    drawer.get_by_test_id("drawer-edit-btn").click()
    expect(drawer.get_by_test_id("record-form")).to_be_visible()

    detail_rt = drawer.locator('[data-testid="form-detail"] .ProseMirror')
    result_rt = drawer.locator('[data-testid="form-result"] .ProseMirror')
    expect(detail_rt).to_be_visible(timeout=15000)
    expect(result_rt).to_be_visible(timeout=15000)

    drawer.get_by_test_id("form-title").locator("input").fill("500保护记录标题")
    drawer.get_by_test_id("form-owner").locator("input").fill("保护负责人")
    detail_rt.click()
    page.keyboard.press("End")
    page.keyboard.insert_text("补充详情草稿ABC")
    result_rt.click()
    page.keyboard.insert_text("结果草稿XYZ")
    page.locator("#record-stage-select").select_option(str(seed["stage"]["id"]))

    snapshot = {
        "title": drawer.get_by_test_id("form-title").locator("input").input_value(),
        "owner": drawer.get_by_test_id("form-owner").locator("input").input_value(),
        "detail": detail_rt.inner_html(),
        "result": result_rt.inner_html(),
        "stage": page.locator("#record-stage-select").input_value(),
    }

    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer.get_by_test_id("form-error-banner")).to_contain_text("保存", timeout=10000)
    expect(drawer.get_by_test_id("record-form")).to_be_visible()
    assert patch_calls["n"] == 1
    assert drawer.get_by_test_id("form-title").locator("input").input_value() == snapshot["title"]
    assert drawer.get_by_test_id("form-owner").locator("input").input_value() == snapshot["owner"]
    assert detail_rt.inner_html() == snapshot["detail"]
    assert result_rt.inner_html() == snapshot["result"]
    assert page.locator("#record-stage-select").input_value() == snapshot["stage"]
    assert drawer.locator("[data-testid='form-saved-flag']:visible").count() == 0

    page.keyboard.press("Escape")
    guard = page.get_by_role("alertdialog", name="保存对当前记录的修改？")
    expect(guard).to_be_visible()
    expect(drawer).to_be_visible()
    save_g04_shot(page, "s04d-record-save500-dirty-guard")
    guard.locator('[data-dirty-action="stay"]').click()
    expect(guard).to_have_count(0)
    assert drawer.get_by_test_id("form-title").locator("input").input_value() == snapshot["title"]
    assert detail_rt.inner_html() == snapshot["detail"]

    drawer.get_by_test_id("form-save-btn").click()
    expect(drawer).to_have_count(0, timeout=15000)
    assert patch_calls["n"] == 2


def test_s04d_requirements_save_500_keeps_rich_draft_and_guard(seed, real_page) -> None:
    page = real_page
    posts = {"n": 0}
    pattern = re.compile(r".*/api/v2/requirements/save(\?.*)?$")

    def handle_save(route):
        if route.request.method != "POST":
            return route.fallback()
        posts["n"] += 1
        if posts["n"] == 1:
            return route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "需求保存注入500", "error": {"code": "internal", "message": "需求保存注入500"}}),
            )
        return route.fallback()

    page.route(pattern, handle_save)
    page.goto(f"{seed['base']}/requirements")
    page.get_by_test_id("req-new-btn").wait_for(timeout=15000)
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(page.locator("#req-description.ProseMirror")).to_be_visible(timeout=15000)

    page.get_by_test_id("req-title").fill("需求500保护标题")
    page.get_by_test_id("req-requester").select_option(seed["person"])
    desc = page.locator("#req-description.ProseMirror")
    desc.click()
    page.keyboard.insert_text("**富文本草稿**正文内容")

    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-retry-btn")).to_be_visible(timeout=10000)
    expect(drawer).to_be_visible()
    before_html = desc.inner_html()
    assert page.get_by_test_id("req-title").input_value() == "需求500保护标题"
    assert "富文本草稿" in desc.inner_text()
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    page.get_by_test_id("req-drawer-close").click()
    guard = page.get_by_role("alertdialog", name="保存对当前需求的修改？")
    expect(guard).to_be_visible()
    expect(drawer).to_be_visible()
    guard.locator('[data-dirty-action="stay"]').click()
    expect(guard).to_have_count(0)
    assert desc.inner_html() == before_html

    page.get_by_test_id("req-retry-btn").click()
    expect(drawer).to_have_count(0, timeout=15000)
    assert posts["n"] == 2

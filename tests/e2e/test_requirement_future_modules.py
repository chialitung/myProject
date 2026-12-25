"""未来模块下拉：分组、下拉内增改删、软删除不影响已绑定需求（隔离临时库真实后端）。"""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
from playwright.sync_api import expect

from tests.e2e.test_requirements_ui import ReqSeedApi


def _save_req(api: ReqSeedApi, title: str, mid: int) -> dict:
    links = api.client.get("/api/v2/requirements").json()["data"]["links"]
    item = {
        "id": "R" + uuid.uuid4().hex[:10].upper(),
        "title": title,
        "requester": "测试员",
        "proposed_at": "2026-12-23",
        "description": "未来模块示例需求描述",
        "status": "review",
        "version": "",
        "reason": "",
        "module_id": mid,
    }
    return api.post("/api/v2/requirements/save", {"item": item, "links": links, "create": True}, match=True)["item"]


def test_future_module_dropdown_crud_and_soft_delete_binding(server, browser) -> None:
    base = server["base_url"]
    api = ReqSeedApi(base)
    formal = api.post("/api/v2/modules", {"name": f"正式模块{uuid.uuid4().hex[:4]}"})
    existing = _save_req(api, "已存在的正式模块需求", formal["id"])

    out_dir = Path(__file__).resolve().parents[2] / ".artifacts" / "future-module-ui"
    out_dir.mkdir(parents=True, exist_ok=True)

    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    try:
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{base}/requirements")
        page.get_by_test_id("req-new-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_be_visible()

        trigger = page.get_by_test_id("req-module")
        trigger.click()
        menu = page.locator(".module-select-menu")
        expect(menu.get_by_role("group", name="正式模块")).to_be_visible()
        expect(menu.get_by_role("group", name="未来模块")).to_be_visible()
        expect(page.get_by_test_id(f"req-module-formal-option-{formal['id']}")).to_contain_text(formal["name"])
        expect(page.get_by_test_id(f"req-module-formal-option-{formal['id']}")).not_to_contain_text("改名")

        page.get_by_test_id("req-module-future-new-input").fill("未来支付模块")
        page.get_by_test_id("req-module-future-new-btn").click()
        expect(trigger).to_contain_text("未来支付模块")
        expect(menu).to_have_count(0)

        fm_list = httpx.get(f"{base}/api/v2/future-modules").json()["data"]["items"]
        fid = next(m["id"] for m in fm_list if m["name"] == "未来支付模块")

        page.get_by_test_id("req-title").fill("绑定未来模块的需求")
        page.get_by_test_id("req-requester").select_option("测试员")
        page.locator("#req-description").fill("使用未来支付模块完成结算。")
        page.get_by_test_id("req-save-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=15000)
        page.locator("tr.req-item", has_text="绑定未来模块的需求").locator("button.req-title-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_be_visible()
        expect(trigger).to_contain_text("未来支付模块")

        trigger.click()
        page.get_by_test_id(f"req-module-future-rename-btn-{fid}").click()
        page.get_by_test_id(f"req-module-future-rename-input-{fid}").fill("未来结算模块")
        page.get_by_test_id(f"req-module-future-rename-save-{fid}").click()
        expect(trigger).to_contain_text("未来结算模块")
        expect(page.get_by_test_id(f"req-module-future-option-{fid}")).to_contain_text("未来结算模块")

        page.keyboard.press("Escape")
        expect(menu).to_have_count(0)
        expect(page.get_by_test_id("req-drawer")).to_be_visible()

        page.get_by_test_id("req-save-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=15000)
        expect(page.locator("tr.req-item", has_text="绑定未来模块的需求")).to_contain_text("未来结算模块")

        page.locator("tr.req-item", has_text="绑定未来模块的需求").locator("button").first.click()
        expect(trigger).to_contain_text("未来结算模块")
        trigger.click()
        page.get_by_test_id(f"req-module-future-delete-btn-{fid}").click()
        page.get_by_test_id(f"req-module-future-delete-confirm-{fid}").click()
        expect(page.get_by_test_id(f"req-module-future-option-{fid}")).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_test_id("req-drawer-close").click()

        saved = httpx.get(f"{base}/api/v2/requirements").json()["data"]["items"]
        bound = next(it for it in saved if it["title"] == "绑定未来模块的需求")
        assert bound["module_id"] == fid
        expect(page.locator("tr.req-item", has_text="绑定未来模块的需求")).to_contain_text("未来结算模块")

        page.locator("tr.req-item", has_text="绑定未来模块的需求").locator("button").first.click()
        expect(trigger).to_contain_text("未来结算模块")
        page.get_by_test_id("req-title").fill("绑定未来模块的需求-改名")
        page.get_by_test_id("req-save-btn").click()
        expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=15000)
        after = httpx.get(f"{base}/api/v2/requirements").json()["data"]["items"]
        assert next(it for it in after if it["id"] == bound["id"])["module_id"] == fid

        filter_el = page.get_by_test_id("req-filter-module")
        expect(filter_el.locator('optgroup[label="正式模块"]')).to_have_count(1)
        expect(filter_el.locator('optgroup[label="未来模块"]')).to_have_count(1)
        api.rev = int(api.client.get("/api/v2/future-modules").json()["revision"])
        fm2 = api.post("/api/v2/future-modules", {"name": "未来权限模块"}, match=True)
        api.post("/api/v2/future-modules", {"name": "离线缓存模块"}, match=True)

        page.reload()
        page.get_by_test_id("req-new-btn").click()
        page.get_by_test_id("req-module").click()
        expect(page.get_by_test_id(f"req-module-future-option-{fm2['id']}")).to_be_visible()
        z_menu = page.locator(".module-select-menu").evaluate("el => getComputedStyle(el).zIndex")
        z_drawer = page.get_by_test_id("req-drawer").evaluate("el => getComputedStyle(el).zIndex")
        assert int(z_menu) > int(z_drawer), f"menu z={z_menu}, drawer z={z_drawer}"
        page.screenshot(path=str(out_dir / "未来模块下拉-浅色-1440.png"), animations="disabled")
        page.get_by_test_id(f"req-module-future-delete-btn-{fm2['id']}").click()
        page.screenshot(path=str(out_dir / "未来模块下拉删除确认-浅色-1440.png"), animations="disabled")
        page.keyboard.press("Escape")
        page.get_by_test_id("req-drawer-close").click()

        page.evaluate("localStorage.setItem('tm2.theme', 'jade-dark')")
        page.reload()
        expect(page.locator("html")).to_have_attribute("data-theme", "jade")
        page.get_by_test_id("req-new-btn").click()
        page.get_by_test_id("req-module").click()
        expect(page.get_by_test_id(f"req-module-future-option-{fm2['id']}")).to_be_visible()
        page.screenshot(path=str(out_dir / "未来模块下拉-归一浅色-1440.png"), animations="disabled")
        page.keyboard.press("Escape")

        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_test_id("req-module").click()
        expect(page.get_by_test_id(f"req-module-future-option-{fm2['id']}")).to_be_visible()
        menu_box = page.locator(".module-select-menu").bounding_box()
        assert menu_box is not None and menu_box["x"] >= 0 and menu_box["x"] + menu_box["width"] <= 390
        page.screenshot(path=str(out_dir / "未来模块下拉-浅色-390.png"), animations="disabled")
        assert errors == [], f"pageerror: {errors}"
    finally:
        ctx.close()

    assert existing["module_id"] == formal["id"]

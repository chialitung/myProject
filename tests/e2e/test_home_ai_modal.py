"""首页「AI资料录入」在首页内弹窗打开而不跳转独立路由的真实浏览器 E2E。"""

from __future__ import annotations

import uuid

import httpx
from playwright.sync_api import expect


def test_home_ai_material_opens_in_modal_and_keeps_route(browser, server) -> None:
    base = server["base_url"]
    client = httpx.Client(base_url=base, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    r = client.post(
        "/api/v2/modules",
        json={"name": f"弹窗模块{uuid.uuid4().hex[:5]}"},
        headers={"X-CSRF-Token": sess["csrf_token"], "X-Requested-With": "XMLHttpRequest", "Origin": base, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert r.status_code in (200, 201), r.text

    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(base + "/")
        page.locator("#menu-insights").click()
        expect(page.locator("#ai-material")).to_be_visible()
        page.locator("#ai-material").click()

        dlg = page.get_by_test_id("ai-material-dialog")
        expect(dlg).to_be_visible()
        expect(dlg.locator('[data-testid="material-studio"]')).to_be_visible(timeout=15000)
        assert page.url.startswith(base + "/") and "/ai/material" not in page.url
        expect(dlg.get_by_test_id("material-text")).to_be_visible()
        dlg.get_by_test_id("material-text").fill("弹窗内录入测试文本")

        page.get_by_test_id("ai-material-dialog-close").click()
        expect(dlg).not_to_be_visible()
        expect(page.locator('[data-testid="material-studio"]')).to_have_count(0)

        # 再次打开内容重新挂载，Esc 关闭
        page.locator("#menu-insights").click()
        page.locator("#ai-material").click()
        expect(dlg.get_by_test_id("material-text")).to_be_visible(timeout=15000)
        page.keyboard.press("Escape")
        expect(page.locator('[data-testid="material-studio"]')).to_have_count(0)
        assert errors == [], f"pageerror: {errors}"
    finally:
        context.close()

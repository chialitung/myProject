"""S-01 / G-01：三态同步反馈、慢请求持续 busy、保存失败不报成功与错误重试。"""

from __future__ import annotations

import json
import re
from pathlib import Path
import time

import pytest
from playwright.sync_api import Page, expect

AXE_FILE = Path("web/node_modules/axe-core/axe.min.js")


def _fulfill_json(route, data, status: int = 200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps({"data": data, "revision": 7}))


def _fill_valid_requirement(page: Page, title: str = "G01验证需求") -> None:
    page.get_by_test_id("req-new-btn").click()
    drawer = page.get_by_test_id("req-drawer")
    expect(drawer).to_be_visible()
    page.get_by_test_id("req-title").fill(title)
    page.get_by_test_id("req-requester").evaluate(
        """el => {
            if (!Array.from(el.options).some(o => o.value === '测试提出人')) {
                const opt = document.createElement('option');
                opt.value = '测试提出人';
                opt.textContent = '测试提出人';
                el.appendChild(opt);
            }
        }"""
    )
    page.get_by_test_id("req-requester").select_option("测试提出人")
    desc = page.locator("#req-description")
    expect(desc).to_be_visible()
    desc.click()
    page.keyboard.insert_text("用于验证保存失败与重试的描述")


def test_s01c_initial_load_never_shows_synced_or_check(page: Page, server) -> None:
    page.goto(server["base_url"] + "/requirements")
    page.wait_for_timeout(2500)
    pills = page.locator(".ui-sync-status:visible")
    assert pills.count() == 0, f"初始空闲胶囊仍可见: {pills.all_inner_texts()}"
    assert page.locator(".ui-sync-status-check:visible").count() == 0
    assert "已同步" not in page.locator(".ui-sync-status").all_inner_texts()


def test_s01b_slow_load_busy_persists_8s(page: Page, server) -> None:
    held: list = []
    pattern = re.compile(r".*/api/v2/requirements(\?.*)?$")

    def hold_route(route):
        if route.request.method == "GET":
            held.append(route)
        else:
            route.fallback()

    page.route(pattern, hold_route)
    page.goto(server["base_url"] + "/requirements")
    deadline = time.monotonic() + 10
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(100)
    assert held, "列表请求未发出"
    page.wait_for_timeout(1000)
    pill = page.locator(".ui-sync-status")
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    page.wait_for_timeout(4500)
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()

    page.wait_for_timeout(2000)
    expect(pill).to_be_visible()
    expect(pill.locator(".ui-sync-status-spinner")).to_be_visible()

    page.unroute(pattern, hold_route)
    for r in held:
        _fulfill_json(r, {"items": [], "links": []})
    expect(pill).to_have_count(0, timeout=2000)


def test_s01a_and_s01d_save_500_retry_200(page: Page, server) -> None:
    save_calls: list = []

    def handle_save(route):
        save_calls.append(route.request.post_data)
        if len(save_calls) == 1:
            route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "模拟保存失败"}, ensure_ascii=False),
            )
        else:
            body = json.loads(route.request.post_data or "{}")
            item = body.get("item") or {}
            item["progress"] = item.get("progress") or []
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"data": {"item": item, "links": []}, "revision": 8}, ensure_ascii=False),
            )

    page.route("**/api/v2/requirements/save", handle_save)
    page.goto(server["base_url"] + "/requirements")
    expect(page.get_by_test_id("req-new-btn")).to_be_visible()
    page.wait_for_timeout(300)

    _fill_valid_requirement(page, "保存重试验证")
    page.get_by_test_id("req-save-btn").click()

    err_block = page.get_by_test_id("req-error")
    expect(err_block).to_be_visible()
    expect(err_block).to_contain_text("失败")
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    expect(page.get_by_test_id("req-title")).to_have_value("保存重试验证")
    assert page.locator(".ui-sync-status-check:visible").count() == 0
    assert page.get_by_test_id("req-saved-notice").count() == 0 or not page.get_by_test_id("req-saved-notice").is_visible()

    retry_btn = page.get_by_test_id("req-retry-btn")
    expect(retry_btn).to_be_visible()
    expect(retry_btn).to_be_enabled()
    assert page.locator(".ui-sync-status").evaluate("el => getComputedStyle(el).pointerEvents") == "none"
    assert page.locator(".ui-sync-status-retry").evaluate("el => getComputedStyle(el).pointerEvents") == "auto"
    retry_btn.focus()
    assert page.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')") == "req-retry-btn"

    page.wait_for_timeout(10000)
    expect(err_block).to_be_visible()
    expect(retry_btn).to_be_visible()
    assert page.locator(".ui-sync-status-check:visible").count() == 0

    retry_btn.click()
    expect(err_block).to_have_count(0, timeout=5000)
    expect(page.get_by_test_id("req-drawer")).to_have_count(0, timeout=5000)
    assert len(save_calls) == 2, f"保存请求次数应为 2，实际 {len(save_calls)}"


def test_s01e_toast_error_persistent_and_home_err_role(page: Page, server) -> None:
    def handle_runs(route):
        _fulfill_json(route, {"items": [{
            "id": "run-1", "report_date": "2026-12-25", "status": "finalized",
            "artifact_count": 1, "title": "测试周报", "created_at": "2026-12-25T10:00:00",
        }]})

    page.route(re.compile(r".*/api/v2/reports/runs(\?.*)?$"), handle_runs)
    page.route(
        "**/api/v2/reports/runs/run-1",
        lambda route: _fulfill_json(route, {"id": "run-1", "report_date": "2026-12-25", "artifacts": []}),
    )
    page.goto(server["base_url"] + "/reports")
    dl = page.locator('[data-testid="download-run-run-1"]')
    if dl.count() == 0:
        page.wait_for_timeout(1000)
    expect(dl.first).to_be_visible(timeout=10000)
    dl.first.click()

    toast = page.locator('.ui-toast[data-kind="danger"]')
    expect(toast).to_be_visible()
    assert toast.get_attribute("role") == "alert"
    page.wait_for_timeout(6000)
    expect(toast).to_be_visible()
    toast.locator(".ui-close-btn").focus()
    page.keyboard.press("Enter")
    expect(toast).to_have_count(0)


def test_s01e_home_toast_err_role_alert_and_no_2_8s_auto_hide(page: Page, server) -> None:
    def fail_module(route):
        if route.request.method == "POST":
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模块创建失败"}, ensure_ascii=False))
        else:
            route.fallback()

    page.route("**/api/v2/modules", fail_module)
    page.goto(server["base_url"] + "/")
    page.wait_for_selector("#toast", state="attached", timeout=15000)
    page.evaluate(
        """() => {
            const dlg = document.querySelector('#module-manager-dialog');
            if (dlg && !dlg.open) dlg.showModal();
        }"""
    )
    page.locator("#module-name").fill("重名冲突测试模块")
    page.locator('#module-add-form button[type="submit"]').click()
    toast = page.locator("#toast")
    expect(toast).to_contain_text("模块创建失败")
    assert toast.get_attribute("role") == "alert"
    expect(toast).to_have_class(re.compile(r".*\berr\b.*"))
    page.wait_for_timeout(3200)
    assert "show" in (toast.get_attribute("class") or "")

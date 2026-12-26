from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "UI验收" / "G01-G11" / "G-03"


def _metrics(page: Page) -> dict:
    group = page.get_by_test_id("contract-group")
    snapshot_raw = group.get_attribute("data-close-snapshot") or ""
    return {
        "update": int(group.get_attribute("data-update-count") or "0"),
        "cancel": int(group.get_attribute("data-cancel-count") or "0"),
        "close": int(group.get_attribute("data-close-count") or "0"),
        "snapshot": json.loads(snapshot_raw) if snapshot_raw else None,
    }


def _save_evidence(name: str, payload: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_s03a_dialog_veto_close_button_escape_overlay_never_emits_close(server, page: Page, runtime_errors) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    page.get_by_test_id("open-close-contract").click()
    overlay = page.locator(".ui-overlay")
    panel = page.locator(".ui-dialog-panel")
    expect(panel).to_be_visible()
    page.wait_for_timeout(250)

    draft = page.get_by_test_id("contract-draft-input")
    draft.fill("拒绝关闭后的草稿")
    draft.focus()

    close_btn = overlay.locator(".ui-close-btn")
    close_btn.click()
    page.wait_for_timeout(250)
    m1 = _metrics(page)
    assert m1["update"] == 1 and m1["cancel"] == 1 and m1["close"] == 0, m1

    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    m2 = _metrics(page)
    assert m2["update"] == 3 and m2["cancel"] == 3 and m2["close"] == 0, m2

    overlay.click(position={"x": 5, "y": 5})
    page.wait_for_timeout(250)
    m3 = _metrics(page)
    assert m3["update"] == 4 and m3["cancel"] == 4 and m3["close"] == 0, m3

    expect(panel).to_be_visible()
    expect(draft).to_have_value("拒绝关闭后的草稿")
    assert page.evaluate("() => document.getElementById('app')?.hasAttribute('inert')") is True
    assert page.evaluate("() => document.body.style.overflow") == "hidden"
    assert runtime_errors["pageerror"] == []

    _save_evidence("s03a-dialog-veto.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "after_close_button": m1,
        "after_two_escape": m2,
        "after_overlay_click": m3,
        "panel_visible": True,
        "draft": draft.input_value(),
    })
    page.screenshot(path=str(EVIDENCE_DIR / "s03a-dialog-veto.png"), full_page=False)


def test_s03b_dialog_close_after_exit_once_and_rapid_escape_once(server, page: Page, runtime_errors) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    overlay = page.locator(".ui-overlay")
    panel = page.locator(".ui-dialog-panel")

    page.get_by_test_id("open-close-contract").click()
    expect(panel).to_be_visible()
    page.wait_for_timeout(250)
    page.get_by_test_id("contract-veto-toggle").click()
    expect(page.get_by_test_id("contract-veto-toggle")).to_have_attribute("aria-pressed", "false")

    page.evaluate("() => { const e = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); e(); e(); }")
    expect(overlay).to_have_count(0, timeout=3000)
    page.wait_for_timeout(200)
    m_esc = _metrics(page)
    assert m_esc["close"] == 1, m_esc
    assert m_esc["update"] == 1, m_esc
    assert m_esc["snapshot"] == {"open": False, "overflow": "", "appInert": False, "panelCount": 0}, m_esc
    assert page.evaluate("() => document.body.style.overflow") == ""

    page.get_by_test_id("open-close-contract").click()
    expect(panel).to_be_visible()
    page.wait_for_timeout(250)
    page.get_by_test_id("contract-veto-toggle").click()
    overlay.locator(".ui-close-btn").click()
    expect(overlay).to_have_count(0, timeout=3000)
    page.wait_for_timeout(100)
    m_btn = _metrics(page)
    assert m_btn["close"] == 1 and m_btn["update"] == 1, m_btn
    assert m_btn["snapshot"]["panelCount"] == 0 and m_btn["snapshot"]["overflow"] == ""

    page.get_by_test_id("open-close-contract").click()
    expect(panel).to_be_visible()
    page.wait_for_timeout(250)
    page.get_by_test_id("contract-veto-toggle").click()
    overlay.click(position={"x": 5, "y": 5})
    expect(overlay).to_have_count(0, timeout=3000)
    page.wait_for_timeout(100)
    m_overlay = _metrics(page)
    assert m_overlay["close"] == 1 and m_overlay["update"] == 1, m_overlay

    page.get_by_test_id("open-close-contract").click()
    expect(panel).to_be_visible()
    page.get_by_test_id("contract-draft-input").fill("直接外部关闭保留参考")
    page.get_by_test_id("contract-veto-toggle").click()
    page.get_by_test_id("contract-cancel-btn").click()
    expect(overlay).to_have_count(0, timeout=3000)
    page.wait_for_timeout(100)
    m_parent = _metrics(page)
    assert m_parent["close"] == 1 and m_parent["update"] == 0 and m_parent["cancel"] == 0, m_parent
    assert m_parent["snapshot"] == {"open": False, "overflow": "", "appInert": False, "panelCount": 0}, m_parent

    page.get_by_test_id("open-drawer-md").click()
    drawer = page.locator(".ui-drawer-panel")
    expect(drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_have_count(0, timeout=3000)
    page.wait_for_timeout(100)
    assert page.evaluate("() => document.body.style.overflow") == ""
    assert page.evaluate("() => document.getElementById('app')?.hasAttribute('inert')") is False
    assert runtime_errors["pageerror"] == []

    _save_evidence("s03b-close-after-exit.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "rapid_escape": m_esc,
        "close_button": m_btn,
        "overlay_click": m_overlay,
        "parent_direct_close": m_parent,
        "drawer_escape_clean": True,
    })


def test_s03c_dirty_drawer_alert_cancel_keeps_draft_and_discard_closes_once(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    section = page.get_by_test_id("dev-overlay-examples")

    page.get_by_test_id("open-dirty-drawer").click()
    drawer = page.locator(".ui-drawer-panel")
    expect(drawer).to_be_visible()
    draft_input = page.locator("#dirty-draft-input")
    draft_input.fill("未保存的修改草稿")

    close_btn = page.locator(".ui-drawer-close")
    close_btn.click()
    alert = page.get_by_role("alertdialog")
    expect(alert).to_be_visible()
    page.wait_for_timeout(250)

    page.keyboard.press("Escape")
    expect(alert).to_have_count(0, timeout=3000)
    expect(drawer).to_be_visible()
    expect(draft_input).to_have_value("未保存的修改草稿")
    assert section.get_attribute("data-demo-action") == "none"
    expect(close_btn).to_be_focused()

    close_btn.click()
    expect(alert).to_be_visible()
    page.get_by_test_id("dirty-guard-cancel").click()
    expect(alert).to_have_count(0, timeout=3000)
    expect(drawer).to_be_visible()
    expect(draft_input).to_have_value("未保存的修改草稿")

    close_btn.click()
    expect(alert).to_be_visible()
    page.get_by_test_id("dirty-guard-discard").click()
    expect(alert).to_have_count(0, timeout=3000)
    expect(drawer).to_have_count(0, timeout=3000)
    assert section.get_attribute("data-demo-action") == "dirty-discarded"
    assert page.evaluate("() => document.body.style.overflow") == ""

    _save_evidence("s03c-dirty-drawer-guard.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "escape_kept_draft": True,
        "cancel_kept_draft": True,
        "discard_closed_drawer_once": True,
    })


def test_s03c_board_create_drawer_leave_confirm_and_save_500_stay_open(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/board")
    expect(page.get_by_test_id("v1-workspace")).to_be_hidden()
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-risk").click()
    ws = page.get_by_test_id("v1-workspace")
    expect(ws).to_be_visible()
    title = page.locator("#rk-title")
    expect(title).to_be_visible(timeout=15000)
    title.fill("看板新建未保存风险标题")
    desc = ws.locator("#rk-desc")
    expect(desc).to_be_visible(timeout=10000)
    desc.fill("未保存的风险描述内容")

    page.locator("[data-form-back]").click()
    leave_dlg = page.locator("#leave-dialog")
    expect(leave_dlg).to_be_visible()
    leave_dlg.locator("[data-leave-stay]").click()
    expect(leave_dlg).to_be_hidden()
    expect(ws).to_be_visible()
    expect(title).to_have_value("看板新建未保存风险标题")

    page.locator("[data-form-back]").click()
    expect(leave_dlg).to_be_visible()
    page.keyboard.press("Escape")
    expect(leave_dlg).to_be_hidden()
    expect(ws).to_be_visible()
    expect(title).to_have_value("看板新建未保存风险标题")

    pending_started = False
    save_posts: list[int] = []

    def handle_create(route):
        nonlocal pending_started
        if route.request.method != "POST":
            route.continue_()
            return
        save_posts.append(1)
        if not pending_started:
            pending_started = True
            time.sleep(1.2)
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "模拟新建保存失败"}))
        else:
            route.continue_()

    pattern = re.compile(r".*/api/v2/records(\?.*)?$")
    page.route(pattern, handle_create)
    page.locator("[data-form-back]").click()
    expect(leave_dlg).to_be_visible()
    page.locator("[data-leave-save]").click()

    page.wait_for_timeout(400)
    expect(ws).to_be_visible()
    assert pending_started is True
    assert len(save_posts) == 1

    expect(leave_dlg).to_be_visible(timeout=5000)
    expect(ws).to_be_visible()
    expect(title).to_have_value("看板新建未保存风险标题")

    page.unroute(pattern, handle_create)
    _save_evidence("s03c-board-create-leave.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "stay_kept_draft": True,
        "native_escape_kept_draft": True,
        "save_pending_400ms_drawer_open": True,
        "save_500_after_1_2s_drawer_open_draft_kept": True,
        "post_count": len(save_posts),
    })

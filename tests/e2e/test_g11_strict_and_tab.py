from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "UI验收" / "G01-G11" / "G-11"

FOCUSABLE_JS = """
(panel) => Array.from(panel.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'))
  .filter((el) => !el.hasAttribute('hidden') && !el.closest('[hidden], [inert], [aria-hidden="true"]'))
  .filter((el) => {
    for (let n = el; n; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.display === 'none' || s.visibility === 'hidden') return false;
    }
    return true;
  })
"""


def _active_non_inert_modals(page: Page) -> int:
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('[aria-modal="true"], dialog[open]'))
            .filter((el) => !el.hasAttribute('inert') && !el.closest('[inert]'))
            .filter((el) => getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden')
            .length"""
    )


def _active_focus_index_in_panel(page: Page) -> int:
    return page.evaluate(
        """(focusableSrc) => {
            const panel = document.querySelector('.ui-dialog-panel');
            const list = eval(focusableSrc)(panel);
            return list.indexOf(document.activeElement);
        }""",
        FOCUSABLE_JS,
    )


def _save_evidence(name: str, payload: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_r1_tab_sequential_shift_tab_and_rejected_layer_navigation(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    page.get_by_test_id("open-close-contract").click()
    panel = page.locator(".ui-dialog-panel")
    expect(panel).to_be_visible()
    page.wait_for_timeout(250)

    page.evaluate("(src) => { const p = document.querySelector('.ui-dialog-panel'); eval(src)(p)[0].focus(); }", FOCUSABLE_JS)
    indices = [_active_focus_index_in_panel(page)]
    for _ in range(4):
        page.keyboard.press("Tab")
        indices.append(_active_focus_index_in_panel(page))
    assert indices == list(range(len(indices))), indices

    back_indices = []
    for _ in range(3):
        page.keyboard.press("Shift+Tab")
        back_indices.append(_active_focus_index_in_panel(page))
    assert back_indices == [indices[-1] - i for i in range(1, 4)], back_indices

    count = page.evaluate("(src) => eval(src)(document.querySelector('.ui-dialog-panel')).length", FOCUSABLE_JS)
    page.evaluate("(src) => { const p = document.querySelector('.ui-dialog-panel'); const l = eval(src)(p); l[l.length - 1].focus(); }", FOCUSABLE_JS)
    page.keyboard.press("Tab")
    assert _active_focus_index_in_panel(page) == 0
    page.keyboard.press("Shift+Tab")
    assert _active_focus_index_in_panel(page) == count - 1

    page.get_by_test_id("contract-veto-toggle").focus()
    page.get_by_test_id("contract-try-dialog").click()
    page.wait_for_timeout(200)
    expect(page.get_by_test_id("stacked-dialog-body")).to_have_count(0)
    expect(page.locator(".ui-dialog-panel")).to_have_count(1)

    page.get_by_test_id("contract-try-drawer").focus()
    before_focus = page.evaluate("() => document.activeElement?.getAttribute('data-testid')")
    page.keyboard.press("Tab")
    after_focus = page.evaluate(
        """(src) => {
            const p = document.querySelector('.ui-dialog-panel');
            const l = eval(src)(p);
            return { inside: p.contains(document.activeElement), idx: l.indexOf(document.activeElement), count: l.length };
        }""",
        FOCUSABLE_JS,
    )
    assert after_focus["inside"] is True
    assert before_focus == "contract-try-drawer"

    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    expect(panel).to_be_visible()
    assert page.get_by_test_id("contract-group").get_attribute("data-close-count") == "0"

    _save_evidence("r1-tab-sequential-navigation.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "forward_indices": indices,
        "backward_indices": back_indices,
        "boundary_wrap_tab_to_first": True,
        "boundary_shift_tab_to_last": True,
        "rejected_layer_not_rendered": True,
        "focus_after_rejection_tab_in_base_panel": after_focus,
    })


def test_r1_strict_whitelist_negatives_and_single_layer_ai_on_real_drawers(server, page: Page) -> None:
    base = server["base_url"]

    def handle_ai(route):
        route.fulfill(status=200, json={
            "data": {
                "items": [{"issue": "措辞", "quote": "原始", "replacement": "优化后", "reason": "润色"}],
                "model": "fake",
                "cached": False,
            },
            "revision": 1,
        })

    page.route("**/api/v2/ai/field-review", handle_ai)

    page.goto(base + "/dev/components")
    page.get_by_test_id("open-drawer-md").click()
    drawer = page.locator(".ui-drawer-panel")
    expect(drawer).to_be_visible()
    page.wait_for_timeout(250)
    page.evaluate("() => window.dispatchEvent(new CustomEvent('tm2:open-create', { detail: { kind: 'task' } }))")
    page.wait_for_timeout(300)
    expect(page.locator(".ui-dialog-panel")).to_have_count(0)
    expect(drawer).to_be_visible()
    assert _active_non_inert_modals(page) == 1

    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    expect(drawer).to_be_visible()

    page.goto(base + "/requirements")
    page.get_by_test_id("req-new-btn").click()
    req_drawer = page.get_by_test_id("req-drawer")
    expect(req_drawer).to_be_visible(timeout=10000)
    req_aria_modal = req_drawer.get_attribute("aria-modal")

    page.evaluate("() => window.dispatchEvent(new CustomEvent('tm2:open-create', { detail: { kind: 'task' } }))")
    page.wait_for_timeout(300)
    expect(page.locator(".ui-dialog-panel")).to_have_count(0)
    expect(req_drawer).to_be_visible()

    title_input = page.locator("#title")
    expect(title_input).to_be_visible()
    title_input.fill("原始需求标题")
    req_drawer.locator('[data-ai-field="title"]').click()
    ai_dialog = page.get_by_role("dialog", name="AI 优化与审查")
    expect(ai_dialog).to_be_visible()
    expect(ai_dialog.locator("[data-ai-after]")).to_contain_text("优化后需求标题")
    expect(page.locator(".ui-dialog-panel")).to_have_count(0)
    assert ai_dialog.get_attribute("aria-modal") is None
    req_modal_after_ai = _active_non_inert_modals(page)
    assert req_modal_after_ai == (1 if req_aria_modal == "true" else 0)

    ai_dialog.get_by_test_id("field-ai-apply").click()
    expect(ai_dialog).to_have_count(0)
    expect(title_input).to_have_value("优化后需求标题")
    expect(req_drawer).to_be_visible()
    req_applied_title = title_input.input_value()

    page.goto(base + "/board")
    page.get_by_test_id("kanban-new-btn").click()
    page.get_by_test_id("kanban-create-risk").click()
    ws = page.get_by_test_id("v1-workspace")
    expect(ws).to_be_visible()
    rk_title = page.locator("#rk-title")
    expect(rk_title).to_be_visible(timeout=15000)
    rk_title.fill("原始风险标题")
    ws.locator('[data-ai-field="title"]').first.click()
    board_ai = page.get_by_role("dialog", name="AI 优化与审查")
    expect(board_ai).to_be_visible()
    expect(board_ai.locator("[data-ai-after]")).to_contain_text("优化后风险标题")
    expect(page.locator(".ui-dialog-panel")).to_have_count(0)
    assert _active_non_inert_modals(page) == 1
    board_ai.get_by_test_id("field-ai-apply").click()
    expect(board_ai).to_have_count(0)
    expect(rk_title).to_have_value("优化后风险标题")
    expect(ws).to_be_visible()

    _save_evidence("r1-strict-whitelist-negatives.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "shared_drawer_generic_dialog_panels": 0,
        "req_drawer_aria_modal": req_aria_modal,
        "req_drawer_generic_dialog_panels": 0,
        "req_ai_inline_modal_count": req_modal_after_ai,
        "req_ai_applied_title": req_applied_title,
        "board_create_ai_applied_title": rk_title.input_value(),
        "board_ai_non_inert_modal_count": 1,
    })


def _seed_doing_task(base_url: str) -> dict:
    client = httpx.Client(base_url=base_url, trust_env=False, timeout=20.0)
    sess = client.get("/api/v2/session").json()["data"]
    rev = int(sess.get("revision") or 0)
    client.headers.update({
        "X-CSRF-Token": sess["csrf_token"],
        "X-Requested-With": "XMLHttpRequest",
        "Origin": base_url,
    })

    def post(path: str, body: dict) -> dict:
        nonlocal rev
        r = client.post(path, json=body, headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": f'"rev-{rev}"'})
        payload = r.json()
        if isinstance(payload.get("revision"), int):
            rev = payload["revision"]
        assert r.status_code in (200, 201), f"{path} -> {r.status_code}: {payload}"
        return payload["data"]

    mod = post("/api/v2/modules", {"name": f"AI完成抽屉模块{uuid.uuid4().hex[:5]}"})
    stage = post("/api/v2/stages", {
        "module_id": mod["id"], "stage_key": "dev", "name": "完成开发",
        "plan_start": "2026-12-01", "plan_end": "2026-12-31",
    })
    task = post("/api/v2/records", {
        "kind": "task",
        "data": {
            "module_id": mod["id"], "stage_id": stage["id"], "title": "看板完成AI单层验证任务",
            "owner": "林工", "detail": "验证完成弹窗内联 AI", "plan_start": "2026-12-10", "due_date": "2026-12-30",
            "status": "doing",
        },
    })
    client.close()
    return task


def test_r1_completion_dialog_inline_ai_e2e_with_mock_model(server, browser) -> None:
    base = server["base_url"]
    task = _seed_doing_task(base)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    ai_calls: list[dict] = []

    def handle_ai(route):
        body = json.loads(route.request.post_data or "{}")
        ai_calls.append(body)
        route.fulfill(status=200, json={
            "data": {
                "items": [{"issue": "措辞", "quote": "初稿", "replacement": "优化成稿", "reason": "精简措辞"}],
                "model": "fake",
                "cached": False,
            },
            "revision": 1,
        })

    page.route("**/api/v2/ai/field-review", handle_ai)
    try:
        page.goto(base + "/board?group=status")
        card = page.locator(f'[data-card-key="task:{task["id"]}"]').first
        expect(card).to_be_visible(timeout=15000)
        card.drag_to(page.locator('[data-column-key="done"] .kanban-drop-zone'))

        completion = page.locator('[data-testid="completion-body"]')
        expect(completion).to_be_visible(timeout=10000)
        result_box = completion.get_by_test_id("completion-result").locator("textarea, [contenteditable='true']").first
        result_box.fill("初稿完成内容")

        ai_btn = completion.locator('[data-ai-field="result"]')
        expect(ai_btn).to_be_visible()
        ai_btn.click()
        ai_view = page.get_by_test_id("field-ai-dialog")
        expect(ai_view).to_be_visible()
        expect(ai_view.locator("[data-ai-after]")).to_contain_text("优化成稿完成内容")
        assert page.locator(".ui-dialog-panel").count() == 1
        assert _active_non_inert_modals(page) == 1
        assert len(ai_calls) == 1
        assert ai_calls[0]["text"] == "初稿完成内容"

        page.keyboard.press("Escape")
        expect(ai_view).to_have_count(0, timeout=3000)
        expect(completion).to_be_visible()
        assert result_box.inner_text() == "初稿完成内容"

        ai_btn.click()
        expect(ai_view.locator("[data-ai-after]")).to_contain_text("优化成稿完成内容")
        page.get_by_test_id("field-ai-apply").click()
        expect(page.get_by_test_id("field-ai-dialog")).to_have_count(0)
        expect(completion).to_be_visible()
        assert result_box.inner_text() == "优化成稿完成内容"
        assert len(ai_calls) == 2
        assert page.locator(".ui-dialog-panel").count() == 1
        assert _active_non_inert_modals(page) == 1

        page.screenshot(path=str(EVIDENCE_DIR / "r1-completion-ai-applied.png"), full_page=False)
        _save_evidence("r1-completion-ai-inline.json", {
            "checked_at": datetime.now().isoformat(timespec="seconds"),
            "result": "通过",
            "modal_panel_count_during_ai": 1,
            "active_modal_count_during_ai": 1,
            "escape_kept_completion_open_with_draft": True,
            "applied_result_text": result_box.inner_text(),
            "mock_ai_call_count": len(ai_calls),
        })
    finally:
        context.close()

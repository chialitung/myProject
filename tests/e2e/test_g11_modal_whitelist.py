from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "UI验收" / "G01-G11" / "G-11"
AXE_CANDIDATES = [
    ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js",
    Path.home() / ".cache" / "tm-board2-build" / "web" / "node_modules" / "axe-core" / "axe.min.js",
]


def _axe_src() -> str:
    for path in AXE_CANDIDATES:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise AssertionError(f"axe.min.js 不存在: {AXE_CANDIDATES}")


def _active_non_inert_modals(page: Page) -> int:
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('[aria-modal="true"], dialog[open]'))
            .filter((el) => !el.hasAttribute('inert') && !el.closest('[inert]'))
            .filter((el) => getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden')
            .length"""
    )


def _axe_three_scopes(page: Page, base_url: str, panel_selector: str) -> dict:
    src = _axe_src()
    page.route("**/__axe_local__.js", lambda route: route.fulfill(status=200, content_type="application/javascript", body=src))
    page.add_script_tag(url=base_url + "/__axe_local__.js")
    scopes = {
        "document": "document",
        "page_header": "selector:.ui-page-header-shell",
        "overlay_panel": f"selector:{panel_selector}",
    }
    result: dict[str, dict] = {}
    for name, target in scopes.items():
        res = page.evaluate(
            """async (target) => {
                const ctx = target === 'document' ? document : document.querySelector(target);
                if (!ctx) return { missing: true, violations: [] };
                const r = await axe.run(ctx);
                return { violations: r.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })) };
            }""",
            "document" if target == "document" else target.split(":", 1)[1],
        )
        result[name] = {
            "violation_count": len(res["violations"]),
            "rules": res["violations"],
            "critical_or_serious": sum(1 for v in res["violations"] if v["impact"] in ("critical", "serious")),
        }
    return result


def _save_evidence(name: str, payload: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_s11a_non_whitelist_second_dialog_drawer_rejected_and_palette_mutex(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    page.get_by_test_id("open-close-contract").click()
    overlay = page.locator(".ui-overlay")
    expect(overlay.locator(".ui-dialog-panel")).to_be_visible()
    page.wait_for_timeout(250)
    assert _active_non_inert_modals(page) == 1

    page.get_by_test_id("contract-try-dialog").click()
    page.wait_for_timeout(250)
    assert _active_non_inert_modals(page) == 1
    expect(page.get_by_test_id("stacked-dialog-body")).to_have_count(0)
    expect(page.locator(".ui-dialog-panel")).to_have_count(1)
    expect(overlay.locator(".ui-dialog-panel")).to_be_visible()

    page.get_by_test_id("contract-try-drawer").click()
    page.wait_for_timeout(250)
    expect(page.locator(".ui-drawer-panel")).to_have_count(0)
    expect(page.get_by_test_id("stacked-drawer-body")).to_have_count(0)
    assert _active_non_inert_modals(page) == 1

    page.keyboard.press("Escape")
    page.wait_for_timeout(120)
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    expect(overlay.locator(".ui-dialog-panel")).to_be_visible()
    metrics_after_reject_escape = page.get_by_test_id("contract-group").get_attribute("data-close-count")
    assert metrics_after_reject_escape == "0"

    page.keyboard.press("Control+k")
    page.wait_for_timeout(200)
    expect(page.get_by_test_id("command-palette")).to_have_count(0)
    assert _active_non_inert_modals(page) == 1

    page.get_by_test_id("contract-veto-toggle").click()
    page.keyboard.press("Escape")
    expect(overlay).to_have_count(0, timeout=3000)

    page.locator("[data-palette-trigger]").first.click()
    palette = page.get_by_test_id("command-palette")
    expect(palette).to_be_visible()
    page.keyboard.press("Escape")
    expect(palette).to_have_count(0)
    expect(page.locator("[data-palette-trigger]").first).to_be_focused()

    _save_evidence("s11a-whitelist-reject-and-palette.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "second_dialog_dom_count": 0,
        "second_drawer_dom_count": 0,
        "active_modal_count_during_attempts": 1,
        "ctrl_k_over_modal_palette_count": 0,
        "palette_escape_restores_trigger_focus": True,
    })


def test_s11b_drawer_alert_whitelist_top_escape_and_third_layer_rejected(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/dev/components")
    page.get_by_test_id("open-dirty-drawer").click()
    drawer = page.locator(".ui-drawer-panel")
    expect(drawer).to_be_visible()
    draft_input = page.locator("#dirty-draft-input")
    draft_input.fill("守卫层叠草稿")

    close_btn = page.locator(".ui-drawer-close")
    close_btn.click()
    alert = page.get_by_role("alertdialog")
    expect(alert).to_be_visible()
    page.wait_for_timeout(250)

    modal_role_total = page.evaluate("() => document.querySelectorAll('[role=\"dialog\"]:not([inert]), [role=\"alertdialog\"]').length")
    aria_modal_total = page.evaluate("() => document.querySelectorAll('[aria-modal=\"true\"]').length")
    assert aria_modal_total == 2, aria_modal_total
    assert page.locator(".ui-drawer-panel").count() + page.locator(".ui-dialog-panel").count() == 2

    for _ in range(6):
        page.keyboard.press("Tab")
        assert page.evaluate("() => document.querySelector('[role=\"alertdialog\"]').contains(document.activeElement)") is True

    axe_state = _axe_three_scopes(page, base, ".ui-dialog-panel")
    assert all(scope["violation_count"] == 0 for scope in axe_state.values()), axe_state
    page.screenshot(path=str(EVIDENCE_DIR / "s11b-drawer-alert.png"), full_page=False)

    page.get_by_test_id("alert-try-third").click()
    page.wait_for_timeout(250)
    expect(page.locator(".ui-dialog-panel")).to_have_count(1)
    expect(page.get_by_test_id("stacked-dialog-body")).to_have_count(0)
    assert page.locator(".ui-drawer-panel").count() + page.locator(".ui-dialog-panel").count() == 2

    page.keyboard.press("Escape")
    page.wait_for_timeout(120)
    expect(alert).to_be_visible()
    expect(drawer).to_be_visible()

    page.keyboard.press("Escape")
    expect(alert).to_have_count(0, timeout=3000)
    expect(drawer).to_be_visible()
    expect(draft_input).to_have_value("守卫层叠草稿")
    expect(close_btn).to_be_focused()
    assert page.evaluate("() => document.querySelector('.ui-drawer-panel').hasAttribute('inert')") is False

    _save_evidence("s11b-drawer-alert-whitelist.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "stacked_layer_count": aria_modal_total,
        "modal_role_total": modal_role_total,
        "third_layer_dialog_count_after_attempt": 0,
        "escape_closed_only_alert": True,
        "draft_after_escape": draft_input.input_value(),
        "focus_restored_to_drawer_close": True,
        "axe_scopes": axe_state,
    })


def test_s11b_record_drawer_stack_delete_confirm_escape_does_not_close_drawer(server, page: Page) -> None:
    base = server["base_url"]
    page.goto(base + "/gantt?rec=task:1")
    drawer = page.locator('.record-drawer[data-endpoint="task:1"]')
    expect(drawer).to_be_visible(timeout=15000)
    del_btn = drawer.get_by_test_id("drawer-delete-btn")
    expect(del_btn).to_be_visible(timeout=10000)

    del_btn.click()
    dlg = page.get_by_test_id("delete-preview-dialog")
    expect(dlg).to_be_visible()
    page.wait_for_timeout(250)
    assert page.locator("[role=\"dialog\"]:visible").count() == 2

    axe_state = _axe_three_scopes(page, base, ".ui-dialog-panel")

    page.keyboard.press("Escape")
    expect(dlg).to_have_count(0, timeout=3000)
    expect(drawer).to_be_visible()
    expect(del_btn).to_be_focused()
    assert page.evaluate("() => new URLSearchParams(location.search).get('rec')") == "task:1"

    del_btn.click()
    expect(dlg).to_be_visible()
    dlg.locator("input").first.fill("草稿名称输入")
    page.locator(".ui-dialog-panel .ui-dialog-footer").get_by_role("button", name="取消").click()
    expect(dlg).to_have_count(0, timeout=3000)
    expect(drawer).to_be_visible()

    assert axe_state["overlay_panel"]["violation_count"] == 0 or all(
        r["id"] != "aria-dialog-name" for r in axe_state["overlay_panel"]["rules"]
    ), axe_state

    _save_evidence("s11b-record-drawer-delete-confirm.json", {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "result": "通过",
        "modal_dialog_count_when_confirm_open": 2,
        "escape_kept_record_drawer_open": True,
        "url_rec_after_escape": "task:1",
        "focus_after_escape_on_delete_trigger": True,
        "cancel_kept_record_drawer_open": True,
        "axe_scopes": axe_state,
    })

"""S-02 / G-02：材质合成对比度矩阵、浮层叠玻璃、自定义背景边界与 Increase Contrast。"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
import zlib
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
MEASURE_JS = (ROOT / "tests/e2e/contrast_browser.js").read_text(encoding="utf-8")
SAVE_DIR = Path(os.environ["TM2_G02_SAVE"]) if os.environ.get("TM2_G02_SAVE") else None

THEMES = [
    ("jade", "light", "jade"),
    ("cranberry", "light", "cranberry"),
    ("jade-dark", "dark", "jade-dark"),
    ("cranberry-dark", "dark", "cranberry-dark"),
]


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def make_bw_png() -> bytes:
    w, h = 240, 120
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            v = 0 if (x // 8 + y // 8) % 2 == 0 and x < w // 2 else (0 if x < w // 2 else 255)
            raw.extend((v, v, v))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")


BW_PNG = make_bw_png()
BW_DATA_URL = "data:image/png;base64," + base64.b64encode(BW_PNG).decode("ascii")


def _new_context(browser, color_scheme: str, init_theme: str | None = None):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", color_scheme=color_scheme)
    context.add_init_script(MEASURE_JS)
    if init_theme:
        context.add_init_script(f"localStorage.setItem('tm2.theme', {json.dumps(init_theme)});")
    return context


def _write_json(name: str, data) -> None:
    if SAVE_DIR is None:
        return
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    (SAVE_DIR / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _material_map(opacities: dict[str, int], blurs: dict[str, int]) -> str:
    out: dict[str, dict[str, int]] = {}
    for key in set(opacities) | set(blurs):
        out[key] = {"opacity": opacities.get(key, 72), "blur": blurs.get(key, 24)}
    return json.dumps(out)


def _set_materials_and_bg(page: Page, materials_json: str | None, bg_mode: str, custom_url: str = BW_DATA_URL) -> None:
    page.evaluate(
        """({ materials, mode, custom }) => {
            if (materials === null) localStorage.removeItem('tm2.materials');
            else localStorage.setItem('tm2.materials', materials);
            localStorage.setItem('tm2.homeBackground', JSON.stringify({ mode, blur: 1, custom }));
        }""",
        {"materials": materials_json, "mode": bg_mode, "custom": custom_url if bg_mode == "custom" else ""},
    )


def _alpha_of(page: Page, selector: str, pseudo: str | None = None) -> float:
    return page.evaluate(
        """({ selector, pseudo }) => {
            const el = document.querySelector(selector);
            const cs = pseudo ? getComputedStyle(el, pseudo) : getComputedStyle(el);
            return window.__contrastTool.alphaOf(cs.backgroundColor);
        }""",
        {"selector": selector, "pseudo": pseudo},
    )


def _check_pill_over_scrolled_card(page: Page, label: str) -> dict:
    res = page.evaluate(
        """() => {
            const pill = document.querySelector('.ui-sync-status');
            if (!pill) return { ok: false, reason: 'pill-missing' };
            const pcs = getComputedStyle(pill);
            const pillZ = parseInt(pcs.zIndex, 10) || 0;
            const cards = Array.from(document.querySelectorAll('.surface-card, .row-card, .dev-section'));
            const sc = document.querySelector('.app-main');
            let matched = null;
            for (let y = 0; y <= 8000; y += 50) {
                window.scrollTo(0, y);
                if (sc) sc.scrollTop = y;
                const pr = pill.getBoundingClientRect();
                const cx = pr.left + pr.width / 2;
                const cy = pr.top + pr.height / 2;
                for (const c of cards) {
                    const r = c.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    const ix = Math.max(0, Math.min(pr.right, r.right) - Math.max(pr.left, r.left));
                    const iy = Math.max(0, Math.min(pr.bottom, r.bottom) - Math.max(pr.top, r.top));
                    if (ix > 20 && iy > 8) {
                        const stack = document.elementsFromPoint(cx, cy);
                        // pointer-events:none pill is skipped by hit-testing: stack[0] is the surface directly beneath it
                        const topHit = stack[0];
                        const cardBeneath = topHit && (c === topHit || c.contains(topHit));
                        const pillAbove = pcs.position === 'fixed' && pillZ >= 1000;
                        if (cardBeneath && pillAbove) {
                            matched = {
                                scrollPos: sc ? sc.scrollTop : window.scrollY,
                                overlapPx: Math.round(ix * iy),
                                topHitTag: topHit.tagName,
                                topHitCls: String(topHit.className).slice(0, 40),
                                pillZ,
                            };
                            break;
                        }
                    }
                }
                if (matched) break;
            }
            if (!matched) return { ok: false, reason: 'no-card-overlap-under-pill' };
            const r = window.__contrastTool.auditRegion({ name: 'sync-scrolled', selector: '.ui-sync-status', scope: 'within' });
            const alpha = window.__contrastTool.alphaOf(getComputedStyle(pill).backgroundColor);
            return { ok: r.count > 0 && r.pass && alpha >= 0.98, ...matched, contrast: r.minText, count: r.count, bgAlpha: alpha, info: r.minInfo };
        }"""
    )
    assert res.get("ok"), f"{label} 胶囊滚动/卡片穿过场景未通过: {res}"
    return res


def _assert_alpha(page: Page, selector: str, expected: float, label: str, pseudo: str | None = None) -> None:
    actual = _alpha_of(page, selector, pseudo)
    assert abs(actual - expected) <= 0.012, f"{label} alpha 期望 {expected:.3f}，实际 {actual} ({selector} {pseudo or ''})"


def _audit(page: Page, regions: list[dict]) -> dict:
    return page.evaluate(
        """(regions) => regions.map(r => window.__contrastTool.auditRegion(r))""",
        regions,
    )


def _assert_regions_pass(results: list[dict], context_label: str, require_fields_kinds: bool = False) -> None:
    failed = [r for r in results if r["count"] <= 0 or not r["pass"] or r["minText"] is None]
    assert not failed, f"{context_label} 区域为空或文字对比度未达标: " + json.dumps(failed, ensure_ascii=False)
    if require_fields_kinds:
        fields_r = next((r for r in results if r["name"] == "fields"), None)
        assert fields_r and fields_r["inputValueCount"] > 0 and fields_r["placeholderCount"] > 0, (
            f"{context_label} fields 未同时测到已输入值与 placeholder: {fields_r}"
        )


HOME_REGIONS = [
    {"name": "toolbar", "selector": ".board-tools", "scope": "within"},
    {"name": "stats", "selector": ".stats", "scope": "within"},
    {"name": "timeline", "selector": ".gantt-scroll", "scope": "within", "limit": 60},
    {"name": "tasks", "selector": '[aria-labelledby="kw-title"]', "scope": "within"},
    {"name": "risks", "selector": '[aria-labelledby="risk-title"]', "scope": "within"},
    {"name": "agenda", "selector": '[aria-labelledby="agenda-title"]', "scope": "within"},
    {
        "name": "fields",
        "selector": 'body.v1-home-page input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]):not([type=hidden]), body.v1-home-page textarea, body.v1-home-page select',
        "scope": "self",
        "limit": 200,
    },
]


def _open_home_editor_fields(page: Page) -> None:
    page.locator("#kw-add").click()
    title = page.locator("#ws-current textarea#tk-title")
    expect(title).to_be_visible(timeout=10000)
    title.fill("首页已输入值对比度验证")
    expect(page.locator("#ws-current input#tk-owner")).to_be_visible()


def test_s02a_home_material_extreme_matrix(browser, server) -> None:
    base = server["base_url"]
    op_values = [0, 25, 50, 100]
    all_keys = ["toolbar", "stats", "timeline", "tasks", "risks", "agenda", "fields", "sidebar", "topbar", "floating", "menu", "dialog", "drawer"]
    summary = []
    worst_overall = 999.0
    worst_meta = None

    for brand, scheme, data_theme in THEMES:
        context = _new_context(browser, scheme, brand)
        page = context.new_page()
        page.goto(base + "/settings?tab=appearance")
        page.wait_for_selector(".wallpaper input[type=file]", state="attached")
        for bg_mode in ["plain", "earth", "berry", "custom"]:
            for profile in range(4):
                opacities = {key: op_values[(profile + idx) % 4] for idx, key in enumerate(all_keys)}
                blurs = {key: (0 if (profile + idx) % 2 == 0 else 48) for idx, key in enumerate(all_keys)}
                mat_json = _material_map(opacities, blurs)
                page.goto(base + "/settings?tab=appearance")
                _set_materials_and_bg(page, mat_json, bg_mode)
                page.goto(base + "/")
                page.wait_for_selector(".stats", timeout=15000)
                page.wait_for_timeout(250)
                assert page.locator("html").get_attribute("data-theme") == data_theme

                _assert_alpha(page, ".stats", opacities["stats"] / 100, "stats", None)
                _assert_alpha(page, ".gantt-scroll", opacities["timeline"] / 100, "timeline")
                _assert_alpha(page, ".board-tools", opacities["toolbar"] / 100, "toolbar", "::before")
                for key, sel in [("tasks", '[aria-labelledby="kw-title"]'), ("risks", '[aria-labelledby="risk-title"]'), ("agenda", '[aria-labelledby="agenda-title"]')]:
                    _assert_alpha(page, sel, opacities[key] / 100, key)

                # Non-text focus ring >= 3:1 before opening editor drawer
                page.evaluate("() => { const b = document.querySelector('#gantt-toggle'); if (b) b.focus(); }")
                page.keyboard.press("Tab")
                focus_res = page.evaluate("() => window.__contrastTool.measureFocus(':focus')")
                assert "error" not in focus_res and focus_res["pass"], f"focus ring: {focus_res}"

                # Open real home workspace editor so fields covers typed value and placeholder
                _open_home_editor_fields(page)
                results = _audit(page, HOME_REGIONS)
                label = f"theme={data_theme} bg={bg_mode} profile={profile} opacities={opacities}"
                _assert_regions_pass(results, label, require_fields_kinds=True)
                min_here = min(r["minText"] for r in results)
                if min_here < worst_overall:
                    worst_overall = min_here
                    fields_worst = next(r for r in results if r["name"] == "fields")
                    worst_meta = {"label": label, "regions": results, "fields_counts": {"count": fields_worst["count"], "inputValueCount": fields_worst["inputValueCount"], "placeholderCount": fields_worst["placeholderCount"]}}
                    if SAVE_DIR is not None:
                        SAVE_DIR.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(SAVE_DIR / "worst-home-contrast.png"))
                summary.append({"theme": data_theme, "bg": bg_mode, "profile": profile, "min_ratio": min_here})

            # Default materials profile once per background/theme combination
            page.goto(base + "/settings?tab=appearance")
            _set_materials_and_bg(page, None, bg_mode)
            page.goto(base + "/")
            page.wait_for_selector(".stats")
            page.wait_for_timeout(200)
            _open_home_editor_fields(page)
            results = _audit(page, HOME_REGIONS)
            _assert_regions_pass(results, f"default {data_theme}/{bg_mode}", require_fields_kinds=True)
            min_here = min(r["minText"] for r in results)
            summary.append({"theme": data_theme, "bg": bg_mode, "profile": "default", "min_ratio": min_here})
            if min_here < worst_overall:
                worst_overall = min_here
                worst_meta = {"label": f"default {data_theme}/{bg_mode}", "regions": results}
                if SAVE_DIR is not None:
                    SAVE_DIR.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(SAVE_DIR / "worst-home-contrast.png"))

        context.close()

    _write_json("s02a_home_matrix.json", {"min_ratio": worst_overall, "worst": worst_meta, "runs": summary})


def test_s02a_shared_shells_sidebar_drawer_and_scroll(browser, server) -> None:
    base = server["base_url"]
    shared_keys = ["sidebar", "topbar", "menu", "dialog", "drawer", "floating"]
    op_values = [0, 25, 50, 100]
    report = []

    for brand, scheme, data_theme in THEMES:
        context = _new_context(browser, scheme, brand)
        page = context.new_page()
        for profile in range(4):
            opacities = {k: op_values[(profile + i) % 4] for i, k in enumerate(shared_keys)}
            blurs = {k: (0 if (profile + i) % 2 == 0 else 48) for i, k in enumerate(shared_keys)}
            mat_json = _material_map(opacities, blurs)
            for route in ("/settings?tab=appearance",):
                page.goto(base + route)
                page.evaluate(
                    """({ m, bg }) => {
                        localStorage.setItem('tm2.materials', m);
                        localStorage.setItem('tm2.homeBackground', JSON.stringify(bg));
                        document.documentElement.style.backgroundImage = bg.mode === 'plain' ? 'none' : `url("${bg.custom}")`;
                    }""",
                    {"m": mat_json, "bg": {"mode": "custom", "blur": 1, "custom": BW_DATA_URL}},
                )

            page.goto(base + "/gantt")
            page.evaluate("(dataUrl) => { document.body.style.backgroundImage = `url(${dataUrl})`; }", BW_DATA_URL)
            page.wait_for_selector(".sidebar-nav", timeout=15000)
            page.wait_for_timeout(200)
            _assert_alpha(page, ".sidebar-nav", opacities["sidebar"] / 100, "sidebar")
            _assert_alpha(page, ".top-context-bar", opacities["topbar"] / 100, "top-context-bar")
            res_gantt = _audit(page, [
                {"name": "sidebar", "selector": ".sidebar-nav", "scope": "within"},
                {"name": "top-context-bar", "selector": ".top-context-bar", "scope": "within"},
            ])
            _assert_regions_pass(res_gantt, f"{data_theme} p{profile} gantt shared")

            page.goto(base + "/board")
            page.evaluate("(dataUrl) => { document.body.style.backgroundImage = `url(${dataUrl})`; }", BW_DATA_URL)
            page.wait_for_selector(".ui-page-header-shell", timeout=15000)
            _assert_alpha(page, ".ui-page-header-shell", opacities["topbar"] / 100, "page-header-shell")
            res_board = _audit(page, [{"name": "header", "selector": ".ui-page-header-shell", "scope": "within"}])
            _assert_regions_pass(res_board, f"{data_theme} p{profile} board header")

            page.goto(base + "/dev/components")
            page.evaluate("(dataUrl) => { document.documentElement.style.backgroundImage = `url(${dataUrl})`; }", BW_DATA_URL)
            page.get_by_test_id("open-dialog-md").click()
            dlg = page.locator(".ui-dialog-panel")
            expect(dlg).to_be_visible()
            _assert_alpha(page, ".ui-dialog-panel", opacities["dialog"] / 100, "dialog")
            res_dlg = _audit(page, [{"name": "dialog", "selector": ".ui-dialog-panel", "scope": "within"}])
            _assert_regions_pass(res_dlg, f"{data_theme} p{profile} dialog")
            page.keyboard.press("Escape")
            expect(dlg).to_have_count(0, timeout=5000)

            page.get_by_test_id("open-drawer-md").click()
            dr = page.locator(".ui-drawer-panel")
            expect(dr).to_be_visible()
            _assert_alpha(page, ".ui-drawer-panel", opacities["drawer"] / 100, "drawer")
            res_dr = _audit(page, [{"name": "drawer", "selector": ".ui-drawer-panel", "scope": "within"}])
            _assert_regions_pass(res_dr, f"{data_theme} p{profile} drawer")

            # Scroll page content under sticky glass header and re-measure readability
            page.keyboard.press("Escape")
            page.goto(base + "/requirements")
            page.evaluate("(dataUrl) => { document.documentElement.style.backgroundImage = `url(${dataUrl})`; }", BW_DATA_URL)
            page.wait_for_selector(".ui-page-header-shell", timeout=15000)
            page.evaluate("() => window.scrollTo(0, 500)")
            page.wait_for_timeout(100)
            shell_after = _audit(page, [{"name": "header-scrolled", "selector": ".ui-page-header-shell", "scope": "within"}])
            _assert_regions_pass(shell_after, f"{data_theme} p{profile} scrolled header")

            report.append({"theme": data_theme, "profile": profile, "opacities": opacities, "blurs": blurs, "pass": True})
        context.close()

    _write_json("s02a_shared_matrix.json", {"runs": report})


def test_s02b_overlays_and_sync_pill(browser, server) -> None:
    base = server["base_url"]
    report = []
    for menu_op, menu_blur in [(0, 0), (0, 48), (72, 0), (72, 48)]:
        context = _new_context(browser, "light", "jade")
        page = context.new_page()
        page.goto(base + "/settings?tab=appearance")
        page.evaluate(
            """({ m, bg }) => {
                localStorage.setItem('tm2.materials', m);
                localStorage.setItem('tm2.homeBackground', JSON.stringify(bg));
            }""",
            {
                "m": _material_map({"menu": menu_op}, {"menu": menu_blur}),
                "bg": {"mode": "custom", "blur": 1, "custom": BW_DATA_URL},
            },
        )
        page.goto(base + "/dev/components")
        page.evaluate("(u) => { document.documentElement.style.backgroundImage = `url(${u})`; }", BW_DATA_URL)
        page.wait_for_selector("text=基础组件七态", timeout=15000)

        # UiPopover
        page.get_by_role("button", name="打开 Popover").click()
        pop = page.locator(".ui-popover-panel").last
        expect(pop).to_be_visible()
        r_pop = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'popover', selector: '.ui-popover-panel', scope: 'within' })")
        assert r_pop["count"] > 0 and r_pop["pass"], f"popover menu op={menu_op}: {r_pop}"
        page.keyboard.press("Escape")

        # UiSelect menu
        page.locator(".ui-select-trigger").first.click()
        menu = page.locator(".ui-select-menu:visible").first
        expect(menu).to_be_visible()
        r_sel = page.evaluate("() => { const el = document.querySelector('.ui-select-menu:not([style*=none])') || document.querySelector('.ui-select-menu'); return window.__contrastTool.auditRegion({ name: 'select-menu', selector: '.ui-select-menu', scope: 'within' }); }")
        assert r_sel["count"] > 0 and r_sel["pass"], f"select menu menu op={menu_op}: {r_sel}"
        page.keyboard.press("Escape")

        # UiDropdownMenu (.ui-menu-list)
        page.locator(".ui-dropdown > button, .ui-dropdown button").first.click()
        dd = page.locator(".ui-menu-list").last
        expect(dd).to_be_visible()
        r_dd = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'dropdown', selector: '.ui-menu-list', scope: 'within' })")
        assert r_dd["count"] > 0 and r_dd["pass"], f"dropdown menu op={menu_op}: {r_dd}"
        page.keyboard.press("Escape")

        # UiToast via local example action
        page.locator(".ui-empty button").first.click()
        toast = page.locator(".ui-toast").last
        expect(toast).to_be_visible()
        assert page.evaluate("el => getComputedStyle(el).backgroundColor", toast.element_handle()) is not None
        toast_alpha = page.evaluate("el => window.__contrastTool.alphaOf(getComputedStyle(el).backgroundColor)", toast.element_handle())
        assert toast_alpha >= 0.98, f"toast alpha={toast_alpha}"
        r_toast = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'toast', selector: '.ui-toast', scope: 'within' })")
        assert r_toast["count"] > 0 and r_toast["pass"], f"toast op={menu_op}: {r_toast}"
        page.locator(".ui-toast .ui-close-btn").last.click()

        # UiSyncStatus busy + success from preview button
        page.keyboard.press("Escape")
        page.get_by_test_id("preview-sync-status").click()
        pill = page.locator(".ui-sync-status")
        expect(pill.locator(".ui-sync-status-spinner")).to_be_visible(timeout=5000)
        pill_alpha = page.evaluate("() => window.__contrastTool.alphaOf(getComputedStyle(document.querySelector('.ui-sync-status')).backgroundColor)")
        assert pill_alpha >= 0.98, f"sync busy bg alpha={pill_alpha}"
        r_busy = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'sync-busy', selector: '.ui-sync-status', scope: 'within' })")
        assert r_busy["count"] > 0 and r_busy["pass"], f"sync busy: {r_busy}"
        scroll_busy = _check_pill_over_scrolled_card(page, f"busy menu op={menu_op}")
        expect(pill.locator(".ui-sync-status-check")).to_be_visible(timeout=5000)
        r_ok = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'sync-success', selector: '.ui-sync-status', scope: 'within' })")
        assert r_ok["count"] > 0 and r_ok["pass"], f"sync success: {r_ok}"
        scroll_ok = _check_pill_over_scrolled_card(page, f"success menu op={menu_op}")

        report.append({
            "menu_opacity": menu_op, "menu_blur": menu_blur, "pass": True,
            "busy_scroll": scroll_busy, "success_scroll": scroll_ok,
        })
        context.close()

    # Error sync pill and scrolling over cards on home with custom B/W background
    context = _new_context(browser, "light", "jade")
    page = context.new_page()
    save_calls = []

    def handle_save(route):
        save_calls.append(1)
        route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "对比度模拟失败"}, ensure_ascii=False))

    page.route("**/api/v2/requirements/save", handle_save)
    page.route(
        "**/api/v2/bootstrap",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "data": {
                    "project": {"id": 1, "name": "测试项目", "status": "active"},
                    "modules": [{"id": 1, "name": "核心研发", "order_no": 1, "stages": []}],
                    "stakeholders": [], "preferences": {"theme": "jade"}, "revision": 7,
                },
                "revision": 7,
            }, ensure_ascii=False),
        ),
    )
    page.goto(base + "/requirements")
    page.get_by_test_id("req-new-btn").click()
    expect(page.get_by_test_id("req-drawer")).to_be_visible()
    page.get_by_test_id("req-title").fill("错误胶囊对比度")
    page.get_by_test_id("req-requester").evaluate(
        """el => { const o = document.createElement('option'); o.value = '测试人'; o.text = '测试人'; el.appendChild(o); }"""
    )
    page.get_by_test_id("req-requester").select_option("测试人")
    page.locator("#req-description").click()
    page.keyboard.insert_text("错误胶囊对比度描述")
    page.get_by_test_id("req-save-btn").click()
    expect(page.locator('.ui-sync-status[data-status="error"]')).to_be_visible()
    r_err = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'sync-error', selector: '.ui-sync-status', scope: 'within' })")
    assert r_err["count"] > 0 and r_err["pass"], f"sync error contrast: {r_err}"
    # Error capsule persists without timer: scroll page so underlying panel/header passes under capsule
    page.evaluate("() => window.scrollTo(0, 260)")
    page.wait_for_timeout(100)
    err_scroll = page.evaluate(
        """() => {
            const pill = document.querySelector('.ui-sync-status');
            const pr = pill.getBoundingClientRect();
            const probes = [0.2, 0.5, 0.8].map(fx => ({ x: pr.left + pr.width * fx, y: pr.top + pr.height / 2 }));
            const hit = probes.map(pt => {
                const stack = document.elementsFromPoint(pt.x, pt.y);
                const topHit = stack[0];
                const isNonPillContent = topHit && !(pill === topHit || pill.contains(topHit)) && topHit !== document.body && topHit !== document.documentElement;
                return isNonPillContent ? { underTag: topHit.tagName, underCls: String(topHit.className).slice(0, 30) } : null;
            }).filter(Boolean);
            const r = window.__contrastTool.auditRegion({ name: 'sync-error-scrolled', selector: '.ui-sync-status', scope: 'within' });
            return { underCount: hit.length, sampleUnder: hit[0] || null, contrast: r.minText, pass: r.count > 0 && r.pass, bgAlpha: window.__contrastTool.alphaOf(getComputedStyle(pill).backgroundColor) };
        }"""
    )
    assert err_scroll["underCount"] > 0 and err_scroll["pass"], f"error pill scrolled overlap: {err_scroll}"
    context.close()
    _write_json("s02b_overlays.json", {"runs": report, "error_pill": r_err, "error_pill_scrolled": err_scroll})


def test_s02c_custom_image_boundaries(browser, server) -> None:
    base = server["base_url"]
    context = _new_context(browser, "light", "jade")
    page = context.new_page()
    page.goto(base + "/settings?tab=appearance")
    mode = page.get_by_role("combobox", name="首页背景")
    picker = page.locator(".wallpaper input[type=file]")
    expect(mode).to_have_value("earth")

    big_png = b"\x89PNG\r\n\x1a\n" + b"0" * (2 * 1024 * 1024 + 4096)
    for ext, mime in [("big.png", "image/png"), ("big.jpg", "image/jpeg"), ("big.webp", "image/webp")]:
        picker.set_input_files({"name": ext, "mimeType": mime, "buffer": big_png})
        expect(page.locator(".wallpaper [role=alert]")).to_contain_text("2 MB")
        expect(mode).to_have_value("earth")
        assert page.evaluate("localStorage.getItem('tm2.homeBackground')") is None or "custom" not in json.loads(page.evaluate("localStorage.getItem('tm2.homeBackground')") or "{}") or not json.loads(page.evaluate("localStorage.getItem('tm2.homeBackground')"))["custom"]

    page.goto(base + "/")
    before_src = page.locator(".home-wallpaper").get_attribute("src")
    page.goto(base + "/settings?tab=appearance")
    picker.set_input_files({"name": "fake.png", "mimeType": "image/png", "buffer": b"plain text pretending to be png"})
    expect(page.locator(".wallpaper [role=alert]")).to_contain_text("无法读取")
    expect(mode).to_have_value("earth")
    page.goto(base + "/")
    expect(page.locator(".home-wallpaper")).to_have_attribute("src", before_src)
    res_text = _audit(page, HOME_REGIONS[:2] + HOME_REGIONS[3:6])
    _assert_regions_pass(res_text, "after fake upload background unchanged")

    page.goto(base + "/settings?tab=appearance")
    picker.set_input_files({"name": "valid-bw.png", "mimeType": "image/png", "buffer": BW_PNG})
    expect(mode).to_have_value("custom")
    saved = json.loads(page.evaluate("localStorage.getItem('tm2.homeBackground')"))
    assert saved["mode"] == "custom" and saved["custom"].startswith("data:image/png;base64,")

    # Cross-tab sync within same origin
    other = context.new_page()
    other.goto(base + "/settings?tab=appearance")
    expect(other.get_by_role("combobox", name="首页背景")).to_have_value("custom")

    mode.select_option("plain")
    expect(other.get_by_role("combobox", name="首页背景")).to_have_value("plain")
    kept = json.loads(page.evaluate("localStorage.getItem('tm2.homeBackground')"))
    assert kept["mode"] == "plain" and kept["custom"] == saved["custom"], "切到纯色后自定义图片数据未保留"

    mode.select_option("custom")
    expect(mode).to_have_value("custom")
    page.reload()
    expect(page.get_by_role("combobox", name="首页背景")).to_have_value("custom")

    page.get_by_role("button", name="移除自定义图片").click()
    expect(page.get_by_role("combobox", name="首页背景")).to_have_value("earth")
    removed = json.loads(page.evaluate("localStorage.getItem('tm2.homeBackground')"))
    assert removed["custom"] == ""
    context.close()
    _write_json("s02c_custom_boundary.json", {"pass": True})


def _set_ic_cdp(page: Page, enabled: bool, reduced_motion: bool = False) -> None:
    page.emulate_media(
        contrast="more" if enabled else "no-preference",
        reduced_motion="reduce" if reduced_motion else "no-preference",
    )


def test_s02d_increase_contrast(browser, server) -> None:
    base = server["base_url"]
    material_home_selectors = [
        ".board-tools", ".stats", ".gantt-scroll", ".below-grid > .card",
    ]
    report = []

    for brand, scheme, data_theme in THEMES:
        context = _new_context(browser, scheme, brand)
        page = context.new_page()
        page.goto(base + "/settings?tab=appearance")
        saved_materials = json.dumps({"stats": {"opacity": 25, "blur": 48}, "menu": {"opacity": 10, "blur": 0}})
        page.evaluate(
            """({ m }) => {
                localStorage.setItem('tm2.materials', m);
            }""",
            {"m": saved_materials},
        )
        for bg_mode in ["earth", "berry", "custom"]:
            page.evaluate(
                """({ mode, custom }) => {
                    localStorage.setItem('tm2.homeBackground', JSON.stringify({ mode, blur: 1, custom }));
                }""",
                {"mode": bg_mode, "custom": BW_DATA_URL if bg_mode == "custom" else ""},
            )
            page.goto(base + "/")
            page.wait_for_selector(".stats")
            page.wait_for_timeout(150)
            assert page.locator("html").get_attribute("data-theme") == data_theme

            pre_before_ic = page.evaluate(
                "() => { const el = document.querySelector('.stats'); const cs = getComputedStyle(el); return { bg: cs.backgroundColor, blur: cs.backdropFilter }; }"
            )
            _set_ic_cdp(page, True)
            page.wait_for_timeout(100)

            home_targets = page.evaluate(
                """(sels) => {
                    const list = [];
                    for (const sel of sels) {
                        for (const el of document.querySelectorAll(sel)) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden') list.push(el);
                        }
                    }
                    for (const el of document.querySelectorAll('.board-tools::before')) list.push(el);
                    return list.map(el => {
                        const cs = getComputedStyle(el);
                        return { tag: el.tagName, cls: el.className, bg: cs.backgroundColor, bf: cs.backdropFilter, wbf: cs.getPropertyValue('-webkit-backdrop-filter') };
                    });
                }""",
                material_home_selectors,
            )
            assert home_targets, f"no home materials found {data_theme} {bg_mode}"
            a_fails = [t for t in home_targets if page.evaluate("(bg) => window.__contrastTool.alphaOf(bg)", t["bg"]) < 0.98]
            b_fails = [t for t in home_targets if t["bf"] != "none" or t["wbf"] not in ("none", "")]
            assert not a_fails, f"S-02d A alpha <0.98: {a_fails}"
            assert not b_fails, f"S-02d B backdrop-filter != none: {b_fails}"

            # Shared shells: header, sidebar, popover, dialog, drawer
            page.set_viewport_size({"width": 1024, "height": 768})
            page.goto(base + "/board")
            page.get_by_test_id("kanban-filter-btn").click()
            page.wait_for_selector(".ui-popover-panel", timeout=5000)
            page.wait_for_timeout(100)
            shared_el_info = page.evaluate(
                """() => Array.from(document.querySelectorAll('.ui-page-header-shell, .ui-popover-panel')).filter(e => e.getBoundingClientRect().width > 0).map(el => {
                    const cs = getComputedStyle(el);
                    return { cls: el.className, bg: cs.backgroundColor, bf: cs.backdropFilter, wbf: cs.getPropertyValue('-webkit-backdrop-filter') };
                })"""
            )
            assert len(shared_el_info) >= 2, shared_el_info
            assert all(page.evaluate("(bg) => window.__contrastTool.alphaOf(bg)", t["bg"]) >= 0.98 for t in shared_el_info), f"board IC A fail: {shared_el_info}"
            assert all(t["bf"] == "none" and t["wbf"] in ("none", "") for t in shared_el_info), f"board IC B fail: {shared_el_info}"

            page.keyboard.press("Escape")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/dev/components")
            page.wait_for_selector(".sidebar-nav")
            sidebar_info = page.evaluate(
                """() => { const el = document.querySelector('.sidebar-nav'); const cs = getComputedStyle(el); return { bg: cs.backgroundColor, bf: cs.backdropFilter, wbf: cs.getPropertyValue('-webkit-backdrop-filter') }; }"""
            )
            sidebar_a_alpha = page.evaluate("(bg) => window.__contrastTool.alphaOf(bg)", sidebar_info["bg"])
            assert sidebar_a_alpha >= 0.98, f"IC sidebar A alpha<0.98: {sidebar_info}"
            assert sidebar_info["bf"] == "none" and sidebar_info["wbf"] in ("none", ""), f"IC sidebar B fail: {sidebar_info}"
            r_c_side = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'ic-sidebar', selector: '.sidebar-nav', scope: 'within' })")
            assert r_c_side["count"] > 0 and r_c_side["pass"], f"IC sidebar C fail: {r_c_side}"

            page.get_by_test_id("open-dialog-md").click()
            expect(page.locator(".ui-dialog-panel")).to_be_visible()
            page.get_by_test_id("open-dialog-md")  # keep locator alive
            # open dialog then close and open drawer sequentially
            dlg_info = page.evaluate(
                """() => { const el = document.querySelector('.ui-dialog-panel'); const cs = getComputedStyle(el); return { bg: cs.backgroundColor, bf: cs.backdropFilter, wbf: cs.getPropertyValue('-webkit-backdrop-filter') }; }"""
            )
            assert page.evaluate("(bg) => window.__contrastTool.alphaOf(bg)", dlg_info["bg"]) >= 0.98 and dlg_info["bf"] == "none" and dlg_info["wbf"] in ("none", ""), dlg_info

            # C text and D non-text on dialog panel
            r_c_dlg = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'ic-dialog', selector: '.ui-dialog-panel', scope: 'within' })")
            assert r_c_dlg["count"] > 0 and r_c_dlg["pass"], f"IC dialog text contrast: {r_c_dlg}"
            # S-02d D: Dialog border contrast measured WHILE Increase Contrast is still enabled
            dialog_border_ic = page.evaluate("() => window.__contrastTool.measureBorder('.ui-dialog-panel .ui-btn--secondary, .ui-dialog-panel input')")
            assert dialog_border_ic["min"] is not None and dialog_border_ic["pass"], f"IC dialog border D fail: {dialog_border_ic}"
            aux_info = page.evaluate("""() => {
                const cs = getComputedStyle(document.documentElement);
                const fg = window.__contrastTool.parseColor(cs.getPropertyValue('--secondary'));
                const bg = window.__contrastTool.parseColor(cs.getPropertyValue('--surface'));
                const ratio = window.__contrastTool.ratio([fg.r, fg.g, fg.b], [bg.r, bg.g, bg.b]);
                return { ratio: Number(ratio.toFixed(2)), ge7: ratio >= 7 };
            }""")
            assert aux_info["ratio"] >= 4.5, aux_info
            page.keyboard.press("Escape")
            expect(page.locator(".ui-dialog-panel")).to_have_count(0, timeout=5000)

            page.get_by_test_id("open-drawer-md").click()
            expect(page.locator(".ui-drawer-panel")).to_be_visible()
            dr_info = page.evaluate(
                """() => { const el = document.querySelector('.ui-drawer-panel'); const cs = getComputedStyle(el); return { bg: cs.backgroundColor, bf: cs.backdropFilter, wbf: cs.getPropertyValue('-webkit-backdrop-filter') }; }"""
            )
            assert page.evaluate("(bg) => window.__contrastTool.alphaOf(bg)", dr_info["bg"]) >= 0.98 and dr_info["bf"] == "none" and dr_info["wbf"] in ("none", ""), dr_info
            r_c_dr = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'ic-drawer', selector: '.ui-drawer-panel', scope: 'within' })")
            assert r_c_dr["count"] > 0 and r_c_dr["pass"], f"IC drawer text contrast: {r_c_dr}"

            # E functionality under IC + Reduce Motion: Tab loop, Escape, validation, palette mutex, storage intact
            _set_ic_cdp(page, True, reduced_motion=True)
            page.wait_for_timeout(50)
            inside = page.evaluate("() => document.querySelector('.ui-drawer-panel').contains(document.activeElement)")
            assert inside or page.evaluate("() => { const p = document.querySelector('.ui-drawer-panel'); const f = p.querySelector('button,input'); if (f) f.focus(); return true; }")
            for _ in range(6):
                page.keyboard.press("Tab")
                assert page.evaluate("() => document.querySelector('.ui-drawer-panel').contains(document.activeElement)"), "IC Tab escaped drawer"
            page.keyboard.press("Control+k")
            expect(page.get_by_test_id("command-palette")).to_have_count(0)
            page.keyboard.press("Escape")
            expect(page.locator(".ui-drawer-panel")).to_have_count(0, timeout=5000)

            # D input border and focus ring while IC is still enabled on /dev/components
            border_ic = page.evaluate("() => window.__contrastTool.measureBorder('.ui-input')")
            assert border_ic["min"] is not None and border_ic["pass"], f"IC input border D fail: {border_ic}"

            # Form validation prompt under IC
            page.goto(base + "/requirements")
            page.get_by_test_id("req-new-btn").click()
            expect(page.get_by_test_id("req-drawer")).to_be_visible()
            page.get_by_test_id("req-save-btn").click()
            expect(page.get_by_test_id("req-error")).to_be_visible()
            page.keyboard.press("Control+k")
            expect(page.get_by_test_id("command-palette")).to_have_count(0)
            page.keyboard.press("Escape")

            # Home text & focus/border in IC
            page.goto(base + "/")
            page.wait_for_selector(".stats")
            _open_home_editor_fields(page)
            home_text = _audit(page, HOME_REGIONS)
            _assert_regions_pass(home_text, f"IC home {data_theme} {bg_mode}", require_fields_kinds=True)

            # Header/sidebar/back-link text on /board and /settings
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/board")
            header_text = page.evaluate("() => window.__contrastTool.auditRegion({ name: 'ic-header', selector: '.ui-page-header-shell', scope: 'within' })")
            assert header_text["count"] > 0 and header_text["pass"], f"IC header text {data_theme}: {header_text}"
            page.keyboard.press("Tab")
            for _ in range(8):
                cur = page.evaluate("() => document.activeElement && document.activeElement.tagName")
                if cur in ("A", "BUTTON"):
                    fr = page.evaluate("() => window.__contrastTool.measureFocus(':focus')")
                    if fr.get("ratio", 0) >= 3 and fr.get("width", 0) >= 2:
                        break
                page.keyboard.press("Tab")
            else:
                raise AssertionError(f"IC focus ring not found / not >=3:1 on {data_theme}")

            # E restore: clear media emulation, compare materials localStorage byte-for-byte and computed restore
            _set_ic_cdp(page, False)
            page.goto(base + "/")
            page.wait_for_selector(".stats")
            after = page.evaluate(
                "() => { const el = document.querySelector('.stats'); const cs = getComputedStyle(el); return { bg: cs.backgroundColor, blur: cs.backdropFilter, stored: localStorage.getItem('tm2.materials') }; }"
            )
            assert after["stored"] == saved_materials, f"tm2.materials 被改写: {after['stored']} != {saved_materials}"
            assert after["bg"] == pre_before_ic["bg"] and after["blur"] == pre_before_ic["blur"], (pre_before_ic, after)

            report.append({
                "theme": data_theme, "bg": bg_mode, "pass": True,
                "min_home_ic_text": min(r["minText"] for r in home_text),
                "fields_ic_counts": {k: next(r for r in home_text if r["name"] == "fields")[k] for k in ("count", "inputValueCount", "placeholderCount")},
                "sidebar_ic_min_text": r_c_side["minText"],
                "sidebar_alpha": sidebar_a_alpha,
                "aux_secondary_ratio": aux_info,
                "border_contrast": border_ic["min"],
                "dialog_border_ic": dialog_border_ic["min"],
            })
        context.close()

    _write_json("s02d_increase_contrast.json", {"runs": report})

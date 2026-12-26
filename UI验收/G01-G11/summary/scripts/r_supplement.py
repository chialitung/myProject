from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.e2e.conftest import _install_api_mocks  # noqa: E402
from tests.e2e.test_m6_views import RealApi  # noqa: E402

LOGS = ROOT / ".runtime" / "m10-logs"
OUT = LOGS / "r-supplement.json"
SHOTS = LOGS / "evidence" / "r-supplement"
SHOTS.mkdir(parents=True, exist_ok=True)

VENV_PY = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv")) / "bin" / "python"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_ready(base: str, proc: subprocess.Popen, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited early: {proc.returncode}")
        try:
            with urllib.request.urlopen(f"{base}/readyz", timeout=1) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("server not ready")


def main() -> None:
    chrome_tmp = tempfile.mkdtemp(prefix="tm2pw-m10-", dir="/tmp")
    os.environ["TMPDIR"] = chrome_tmp
    tmp_root = Path(tempfile.mkdtemp(prefix="tm2-m10-r-", dir="/tmp"))
    db_path = tmp_root / "db" / "board.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    port = free_port()
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "XDG_STATE_HOME": str(tmp_root / "state"),
        "XDG_CONFIG_HOME": str(tmp_root / "config"),
        "XDG_CACHE_HOME": str(tmp_root / "cache"),
        "TMPDIR": str(tmp_root / "tmp"),
    })
    (tmp_root / "tmp").mkdir(parents=True, exist_ok=True)
    for k in ("TM_BOARD_DB", "DEEPSEEK_API_KEY"):
        env.pop(k, None)
    log_f = (LOGS / "r-supplement-server.log").open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(VENV_PY), "-m", "app", "--db", str(db_path), "serve", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=log_f, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    results: dict = {"base_url": base, "checks": {}, "measurements": {}}
    try:
        wait_ready(base, proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path="/usr/bin/google-chrome", headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
            )
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
            page = ctx.new_page()
            page.set_default_timeout(8000)
            _install_api_mocks(page)

            # R-A4 static
            bad_width = []
            for vue in (ROOT / "web" / "src").rglob("*.vue"):
                txt = vue.read_text(encoding="utf-8")
                for m in re.finditer(r"<Ui(?:Drawer|Dialog)\b[^>]*>", txt, re.S):
                    tag = re.sub(r"\s+", " ", m.group(0))
                    if re.search(r"\swidth\s*=", tag):
                        bad_width.append({"file": str(vue.relative_to(ROOT)), "tag": tag[:200]})
            results["checks"]["R-A4_no_pixel_width_prop"] = len(bad_width) == 0
            results["measurements"]["UiDrawer_Dialog_pixel_width_tags"] = bad_width

            pages_spec = [
                ("/board", "工作看板", ".kanban-filters"),
                ("/requirements", "需求管理", ".panel"),
                ("/reports", "周报中心", ".rep-main"),
                ("/settings", "配置中心", ".settings-width"),
            ]
            shell_metrics = {}
            b1_ok = b2_ok = b3_ok = b4_ok = b5_ok = True
            for w, h in ((1440, 900), (390, 844)):
                page.set_viewport_size({"width": w, "height": h})
                for path, title, content_sel in pages_spec:
                    page.goto(base + path)
                    page.locator(".ui-page-header-shell").wait_for(state="visible")
                    page.wait_for_timeout(300)
                    m = page.evaluate("""({contentSel, w, path}) => {
                        const shell = document.querySelector('.ui-page-header-shell');
                        const scs = getComputedStyle(shell);
                        const main = shell.querySelector('.ui-page-header-main');
                        const kids = Array.from(main.children).map(el => el.classList.contains('ui-page-header-icon') ? 'icon' : el.tagName.toLowerCase() === 'h1' ? 'h1' : el.classList.contains('group-switch') ? 'context' : el.id === 'environment-switch' ? 'context' : el.classList.contains('ui-back-link') ? 'back' : 'other');
                        const icon = shell.querySelector('.ui-page-header-icon');
                        const isvg = icon && icon.querySelector('svg');
                        const back = main.querySelector('.ui-back-link');
                        const h1 = main.querySelector('h1');
                        const ir = icon.getBoundingClientRect(), hr = h1.getBoundingClientRect(), br = back.getBoundingClientRect(), sr = shell.getBoundingClientRect();
                        const overlap = Math.max(0, Math.min(hr.right, br.right) - Math.max(hr.left, br.left)) * Math.max(0, Math.min(hr.bottom, br.bottom) - Math.max(hr.top, br.top));
                        const content = document.querySelector(contentSel);
                        const cr = content ? content.getBoundingClientRect() : null;
                        let expectedBack = '';
                        if (path === '/board') {
                            expectedBack = !!(document.querySelector('.group-switch') && document.querySelector('[data-testid="board-search"]') && document.querySelector('[data-testid="kanban-new-btn"]'));
                        } else if (path === '/requirements') {
                            const add = document.querySelector('#add[data-testid="req-new-btn"]');
                            const ai = document.querySelector('.req-ai-link');
                            expectedBack = !!(add && ai && add.closest('.req-tabs-bar .req-header-actions') && ai.closest('.req-tabs-bar .req-header-actions') && document.querySelectorAll('#count').length === 0);
                        } else if (path === '/reports') {
                            expectedBack = !!document.querySelector('#report-date[data-testid="report-date"]');
                        } else {
                            expectedBack = !!(shell.querySelector('.ui-page-header-icon.settings-brand-mark') && document.querySelector('#environment-switch[data-testid="settings-env-switch"]') && document.querySelector('[data-testid="env-btn-production"]') && document.querySelector('[data-testid="env-btn-test"]') && document.querySelectorAll('#settings-project').length === 0);
                        }
                        const reqMain = path === '/requirements' ? document.querySelector('main') : null;
                        const reqPanel = path === '/requirements' ? document.querySelector('.req-tabs-bar') : null;
                        const filters = document.querySelector('.kanban-filters');
                        return {
                            h1Count: document.querySelectorAll('h1').length,
                            h1Text: h1.textContent.trim(),
                            position: scs.position, top: scs.top, borderBottom: scs.borderBottomWidth,
                            bg: scs.backgroundColor, backdrop: scs.backdropFilter || scs.webkitBackdropFilter,
                            kids,
                            iconRect: [ir.width, ir.height], svgRect: isvg ? [isvg.getBoundingClientRect().width, isvg.getBoundingClientRect().height] : null,
                            iconHidden: icon.getAttribute('aria-hidden'),
                            backTag: back.tagName, backHref: new URL(back.href).pathname, backLast: main.lastElementChild === back, backMarginLeft: getComputedStyle(back).marginLeft,
                            shellLeft: sr.left, shellRight: sr.right, innerW: window.innerWidth,
                            iconLeft: ir.left, h1Left: hr.left, backRight: br.right,
                            overlap, contentGap: cr ? cr.top - sr.bottom : null,
                            expectedBack,
                            filtersDirect: filters ? (filters.parentElement && filters.parentElement.classList.contains('kanban-view') && !filters.closest('.ui-page-header-shell')) : null,
                            reqShellOutsideMain: path === '/requirements' ? !shell.closest('main') : null,
                            reqMainPadTop: reqMain ? getComputedStyle(reqMain).paddingTop : null,
                            navOverflowX: reqPanel ? getComputedStyle(document.querySelector('nav#tabs')).overflowX : null,
                        };
                    }""", {"contentSel": content_sel, "w": w, "path": path})
                    key = f"{path}@{w}"
                    shell_metrics[key] = m
                    b1_ok &= (m["h1Count"] == 1 and m["h1Text"] == title)
                    b2_ok &= (m["position"] == "sticky" and m["top"] == "0px" and m["borderBottom"] == "1px" and "blur" in m["backdrop"])
                    b2_ok &= (m["backTag"] == "A" and m["backHref"] == "/" and m["backLast"])
                    b3_ok &= m["expectedBack"] and (m["iconRect"] == [30, 30] and m["svgRect"] == [18, 18] and m["iconHidden"] == "true")
                    if w == 1440:
                        b4_ok &= (abs(m["shellLeft"]) <= 1 and abs(m["shellRight"] - m["innerW"]) <= 1)
                        b4_ok &= (m["backMarginLeft"] != "0px")
                        b5_ok &= (m["filtersDirect"] in (True, None) and m["reqShellOutsideMain"] in (True, None) and (m["reqMainPadTop"] == "16px" if m["reqMainPadTop"] is not None else True))
                    else:
                        b4_ok &= (m["overlap"] == 0)

            # cross-page alignment & gaps
            for w in (1440, 390):
                vals = [shell_metrics[f"{p}@{w}"] for p, _, _ in pages_spec]
                for idx in (5, 6, 7):  # shellLeft? use iconLeft/h1Left/backRight indices below
                    pass
                il = [v["iconLeft"] for v in vals]
                hl = [v["h1Left"] for v in vals]
                br = [v["backRight"] for v in vals]
                results["measurements"][f"align_diff_{w}"] = {
                    "iconSpread": max(il) - min(il), "h1Spread": max(hl) - min(hl), "backSpread": max(br) - min(br),
                    "iconLefts": il, "backRights": br,
                }
            results["measurements"]["shell_metrics"] = shell_metrics
            results["checks"]["R-B1_h1_unique_and_named"] = b1_ok
            results["checks"]["R-B2_shell_sticky_dom_and_back"] = b2_ok
            results["checks"]["R-B3_icon_and_testids"] = b3_ok
            results["checks"]["R-B4_geometry_overlap_align"] = b4_ok
            results["checks"]["R-B5_filters_and_req_main"] = b5_ok

            # settings env dialog cancel (mock production + switchable=true, same as test_shell.py)
            def handle_env_route(route):
                if route.request.method == "GET":
                    route.fulfill(status=200, json={"data": {
                        "environment": "production", "label": "生产环境", "switchable": True,
                        "active_db": "board.sqlite3", "production_db": "board.sqlite3",
                        "test_db": "test.sqlite3", "test_db_exists": True,
                    }})
                else:
                    route.fallback()
            page.route("**/api/v2/environment", handle_env_route)
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/settings")
            page.locator("#environment-switch").wait_for()
            env_posts = []
            page.on("request", lambda req: env_posts.append((req.method, req.url)) if req.method not in ("GET", "HEAD") and "environment" in req.url else None)
            page.get_by_test_id("env-btn-test").click()
            confirm_btn = page.get_by_test_id("settings-env-confirm-btn")
            confirm_btn.wait_for(state="visible")
            env_dialog_opened = True
            page.get_by_role("button", name="取消", exact=True).click()
            page.wait_for_timeout(300)
            cancel_closed = page.get_by_test_id("settings-env-confirm-btn").count() == 0
            results["measurements"]["R-B3_env_switch"] = {"opened": env_dialog_opened, "cancel_closed": cancel_closed, "env_posts": env_posts}
            results["checks"]["R-B3_env_switch_cancel_no_write"] = env_dialog_opened and cancel_closed and len(env_posts) == 0

            # R-B6 move select via real backend seeded records (status + module + done confirm + 500 rollback)
            api = RealApi(base)
            mod_a = api.create_module("B6模块甲")["id"]
            mod_b = api.create_module("B6模块乙")["id"]
            st_a = api.create_stage(mod_a, "B6甲阶段", "dev")["id"]
            st_b = api.create_stage(mod_b, "B6乙阶段", "dev")["id"]
            api.create_task(mod_a, st_a, "B6任务一", status="todo")
            api.create_task(mod_b, st_b, "B6任务二", status="doing")
            api.create_task(mod_a, st_a, "B6任务三", status="doing")

            b6_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
            b6 = b6_ctx.new_page()
            b6.set_default_timeout(10000)
            writes = []
            b6.on("request", lambda req: writes.append((req.method, req.url)) if req.method in ("POST", "PATCH", "PUT") else None)
            inject_500 = {"on": False}
            def handle_patch_real(route):
                req = route.request
                if req.method == "PATCH" and inject_500["on"]:
                    route.fulfill(status=500, content_type="application/json", body='{"detail":"模拟移动失败"}')
                else:
                    route.continue_()
            b6.route(re.compile(r".*/api/v2/records/[^/?]+/\d+.*"), handle_patch_real)

            def check_group_options(pg):
                return pg.evaluate("""() => {
                    const visibleColEls = Array.from(document.querySelectorAll('.kanban-column[data-column-key]')).filter(c => c.getClientRects().length > 0);
                    const cols = visibleColEls.map(c => c.dataset.columnKey);
                    const out = [];
                    for (const card of document.querySelectorAll('.kanban-card[data-card-key]')) {
                        const sel = card.querySelector('[data-testid="card-move-select"]');
                        if (!sel) continue;
                        const cur = card.closest('.kanban-column')?.dataset.columnKey;
                        const opts = Array.from(sel.querySelectorAll('option:not([disabled])')).map(o => o.value);
                        const first = sel.querySelector('option');
                        const ok = JSON.stringify(opts.slice().sort()) === JSON.stringify(cols.filter(k => k !== cur).sort()) && cur !== undefined && first && first.value === '' && first.disabled && sel.getAttribute('aria-label').startsWith('移动到：') && !sel.closest('.card-open');
                        out.push({cardKey: card.getAttribute('data-card-key'), cur, opts, cols, ok});
                    }
                    return {cols, totalCards: document.querySelectorAll('.kanban-card[data-card-key]').length, checked: out.length, badCount: out.filter(x => !x.ok).length, sample: out[0] || null};
                }""")

            b6.goto(base + "/board")
            b6.locator('.kanban-card[data-card-key]').first.wait_for()
            b6.locator('.group-btn[data-group="status"]').click()
            b6.wait_for_timeout(1000)
            status_opts = check_group_options(b6)

            # done confirm branch on a non-done card
            done_col = "done"
            c = b6.locator(f'.kanban-column[data-column-key]:not([data-column-key="{done_col}"]) .kanban-card[data-card-key]').first
            cur_before = c.evaluate("el => el.closest('.kanban-column').dataset.columnKey")
            key_before = c.get_attribute("data-card-key")
            before_w = len(writes)
            c.locator('[data-testid="card-move-select"]').select_option(done_col)
            b6.wait_for_timeout(700)
            modal = b6.locator('[role="dialog"]:visible, .ui-dialog-panel:visible, dialog[open]').count()
            writes_after_select = len(writes)
            page.keyboard.press("Escape") if False else b6.keyboard.press("Escape")
            b6.wait_for_timeout(300)
            cancel_btn = b6.locator('[role="dialog"]:visible button:has-text("取消")').first
            if cancel_btn.count() > 0:
                cancel_btn.click()
                b6.wait_for_timeout(400)
            still_col = b6.evaluate(f"""() => {{
                const el = document.querySelector('.kanban-card[data-card-key="{key_before}"]');
                return el ? el.closest('.kanban-column')?.dataset.columnKey : null;
            }}""")
            done_confirm_ok = modal > 0 and writes_after_select == before_w and still_col == cur_before

            # 500 rollback direct write: try non-done target columns until direct PATCH branch occurs
            inject_500["on"] = True
            rollback_ok = False
            tried = []
            for target_col in [k for k in status_opts["cols"] if k != done_col]:
                if rollback_ok:
                    break
                # pick a card not in target_col and not in done
                src_loc = b6.locator(f'.kanban-column:not([data-column-key="{target_col}"]):not([data-column-key="{done_col}"]) .kanban-card[data-card-key]').first
                if src_loc.count() == 0:
                    continue
                src_col = src_loc.evaluate("el => el.closest('.kanban-column').dataset.columnKey")
                card_key = src_loc.get_attribute("data-card-key")
                opts_here = src_loc.locator('[data-testid="card-move-select"] option:not([disabled])').evaluate_all("os => os.map(o => o.value)")
                if target_col not in opts_here:
                    continue
                src_loc.locator('[data-testid="card-move-select"]').select_option(target_col)
                b6.wait_for_timeout(1200)
                open_modals = b6.locator('[role="dialog"]:visible, .ui-dialog-panel:visible, dialog[open]').count()
                if open_modals > 0:
                    tried.append({"target": target_col, "branch": "modal_cancel"})
                    b6.keyboard.press("Escape")
                    b6.wait_for_timeout(300)
                    cb = b6.locator('[role="dialog"]:visible button:has-text("取消")').first
                    if cb.count() > 0:
                        cb.click()
                        b6.wait_for_timeout(300)
                    continue
                in_orig = b6.evaluate(f"""() => {{
                    const el = document.querySelector('.kanban-card[data-card-key="{card_key}"]');
                    return el ? el.closest('.kanban-column')?.dataset.columnKey : null;
                }}""")
                err_visible = b6.locator('.card-inline-error[role="alert"]:visible, [role="alert"]:visible').count()
                rollback_ok = (in_orig == src_col and err_visible > 0)
                tried.append({"target": target_col, "src": src_col, "after": in_orig, "errCount": err_visible, "rollback_ok": rollback_ok})
            inject_500["on"] = False

            # module group via direct URL navigation
            b6.goto(base + "/board?group=module")
            b6.locator('.kanban-card[data-card-key]').first.wait_for()
            b6.wait_for_timeout(1200)
            mod_opts = check_group_options(b6)
            b6_ctx.close()

            results["measurements"]["R-B6"] = {
                "status": status_opts, "module": mod_opts, "done_confirm": done_confirm_ok,
                "done_writes_before_cancel": writes_after_select - before_w,
                "rollback_ok": rollback_ok, "rollback_tried": tried,
            }
            results["checks"]["R-B6_move_select_contract"] = bool(
                status_opts["checked"] > 0 and status_opts["badCount"] == 0
                and mod_opts["checked"] > 0 and mod_opts["badCount"] == 0
                and done_confirm_ok and rollback_ok
            )

            # R-C4 column header sticky
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/board")
            page.locator(".kanban-column").first.wait_for()
            page.evaluate("""() => {
                const sc = document.querySelector('.kanban-board-scroll') || document.scrollingElement;
                if (sc.scrollHeight > sc.clientHeight) sc.scrollTop = 200;
                window.scrollTo(0, 200);
            }""")
            page.wait_for_timeout(300)
            cc_desktop = page.evaluate("""() => {
                const shell = document.querySelector('.ui-page-header-shell').getBoundingClientRect();
                const ch = document.querySelector('.kanban-col-header') || document.querySelector('.kanban-column-header');
                if (!ch) return {found: false};
                const r = ch.getBoundingClientRect();
                return {found: true, pos: getComputedStyle(ch).position, top: r.top, shellBottom: shell.bottom, headerTextOverlap: r.bottom < shell.bottom};
            }""")
            page.set_viewport_size({"width": 800, "height": 600})
            page.wait_for_timeout(300)
            cc_narrow = page.evaluate("""() => {
                const ch = document.querySelector('.kanban-col-header') || document.querySelector('.kanban-column-header');
                if (!ch) return {found: false};
                const cs = getComputedStyle(ch);
                const r = ch.getBoundingClientRect();
                return {pos: cs.position, cssTop: cs.top, top: r.top};
            }""")
            results["measurements"]["R-C4_col_header"] = {"desktop": cc_desktop, "w800": cc_narrow}
            c4_ok = (cc_desktop.get("found") and cc_desktop.get("top", 0) >= cc_desktop.get("shellBottom", 0) - 1)
            if cc_narrow.get("found"):
                c4_ok = c4_ok and not (cc_narrow.get("pos") == "sticky" and cc_narrow.get("cssTop") == "0px")
            results["checks"]["R-C4_col_header_sticky"] = c4_ok

            # R-F4 palette mutex & toggle close focus
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/board")
            page.locator('[data-testid="board-search"]').wait_for()
            page.locator('[data-testid="kanban-new-btn"]').click()
            page.locator('[data-testid="kanban-create-task"]').click()
            page.locator("[data-testid='v1-workspace']:visible").first.wait_for(state="visible")
            page.keyboard.press("Control+k")
            page.keyboard.press("Meta+k")
            page.wait_for_timeout(300)
            pal_while_drawer = page.locator('[data-testid="command-palette"]:visible, .command-palette:visible').count()
            for _ in range(6):
                page.keyboard.press("Escape")
                page.wait_for_timeout(350)
                dlg_vis = page.locator('[role="alertdialog"]:visible').count()
                if dlg_vis:
                    cancel_b = page.locator('[role="alertdialog"]:visible button:has-text("取消"), [role="alertdialog"]:visible button:has-text("继续编辑")').first
                    if cancel_b.count():
                        cancel_b.click()
                        page.wait_for_timeout(300)
                    continue
                open_panels = page.evaluate("() => Array.from(document.querySelectorAll('.board-create-drawer, [data-testid=v1-workspace], .ui-drawer-panel')).filter(e => getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0).length")
                if open_panels == 0:
                    break
            # open palette via Mod+K on /board and toggle-close via Mod+K
            page.locator('[data-testid="board-search"]').focus()
            page.keyboard.press("Control+k")
            page.wait_for_timeout(400)
            pal_opened = page.locator('[data-testid="command-palette"]:visible').count() > 0
            page.keyboard.press("Control+k")
            page.wait_for_timeout(400)
            pal_closed_after_toggle = page.locator('[data-testid="command-palette"]:visible').count() == 0
            results["checks"]["R-F4_palette_mutex_and_toggle"] = (pal_while_drawer == 0 and pal_opened and pal_closed_after_toggle)
            results["measurements"]["R-F4"] = {"pal_while_drawer": pal_while_drawer, "pal_opened": pal_opened, "pal_closed_after_toggle": pal_closed_after_toggle}

            # R-F5 Mac vs Linux UA kbd hint
            mac_ctx = browser.new_context(viewport={"width": 1280, "height": 800}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", locale="zh-CN")
            mac_page = mac_ctx.new_page()
            _install_api_mocks(mac_page)
            mac_page.goto(base + "/gantt")
            mac_page.locator(".palette-trigger kbd").first.wait_for()
            mac_kbd = mac_page.locator(".palette-trigger kbd").first.inner_text()
            page.goto(base + "/gantt")
            page.locator(".palette-trigger kbd").first.wait_for()
            lin_kbd = page.locator(".palette-trigger kbd").first.inner_text()
            mac_ctx.close()
            results["checks"]["R-F5_platform_shortcut_label"] = ("⌘" in mac_kbd and "Ctrl" in lin_kbd)
            results["measurements"]["shortcut_kbd"] = {"mac": mac_kbd, "linux": lin_kbd}

            # R-H1 / R-H2 / R-H4 basics on real home (real API bootstrap or mock)
            hp = ctx.new_page()
            hp.goto(base + "/")
            hp.wait_for_timeout(2000)
            home_info = hp.evaluate("""() => {
                const h1s = Array.from(document.querySelectorAll('h1')).map(e => ({text: e.textContent.trim(), cls: e.className}));
                const mains = document.querySelectorAll('main').length;
                const tog = document.querySelector('#gantt-toggle');
                const sc = document.querySelector('#gantt-scroll');
                const statTexts = Array.from(document.querySelectorAll('#stats .stat, #stats button.stat')).map(e => e.textContent.trim());
                return {
                    h1s, mains,
                    ganttToggleText: tog ? tog.textContent.trim() : null,
                    ganttToggleName: tog ? (tog.getAttribute('aria-label') || tog.textContent.trim()) : null,
                    ganttScrollTabindex: sc ? sc.getAttribute('tabindex') : null,
                    statTexts,
                    metricDialogLabel: document.querySelector('#metric-details')?.getAttribute('aria-labelledby'),
                };
            }""")
            results["measurements"]["home_basics"] = home_info
            results["checks"]["R-H1_home_landmark_h1"] = (len(home_info["h1s"]) >= 1 and all(h["text"] for h in home_info["h1s"]) and home_info["mains"] >= 1)
            results["checks"]["R-H2_gantt_basics"] = ("图例与工具" in (home_info["ganttToggleText"] or "") and home_info["ganttScrollTabindex"] == "0")

            # R-I2 save button double-click prevention during 1500ms pending save
            rp2 = ctx.new_page()
            rp2.set_default_timeout(10000)
            captured_posts = {"n": 0, "urls": []}
            def intercept_write(route):
                req = route.request
                if req.method == "POST" and ("/api/v2/requirements" in req.url or "/api/requirements" in req.url) and "link" not in req.url and "ai" not in req.url:
                    captured_posts["n"] += 1
                    captured_posts["urls"].append(req.url)
                    time.sleep(1.5)
                    route.fulfill(status=200, content_type="application/json", body='{"data":{"id":987654,"title":"防重复提交验证需求","revision":1},"revision":1}')
                else:
                    route.fallback()
            rp2.route(re.compile(r".*/api/(?:v2/)?requirements.*"), intercept_write)
            rp2.goto(base + "/requirements")
            rp2.locator('[data-testid="req-new-btn"]').click()
            rp2.locator('[data-testid="req-title"]').wait_for(state="visible")
            rp2.locator('[data-testid="req-title"]').fill("防重复提交验证需求")
            # fill required selects inside drawer (e.g. proposer / requester)
            for sel in rp2.locator('#drawer select:visible').all():
                try:
                    cur = sel.input_value()
                    if not cur or cur == "":
                        opts = sel.locator("option:not([disabled])").evaluate_all("os => os.map(o => ({v: o.value, disabled: o.disabled})).filter(x => x.v)")
                        if opts:
                            sel.select_option(opts[0]["v"])
                except Exception:
                    pass
            # type description into ProseMirror inside drawer if present
            pm = rp2.locator('#drawer .ProseMirror:visible').first
            if pm.count() > 0:
                pm.click()
                rp2.keyboard.type("防重复验证描述内容")
            rp2.wait_for_timeout(200)
            save_btn = rp2.locator('[data-testid="req-save-btn"]')
            save_btn.click(no_wait_after=True)
            rp2.wait_for_timeout(150)
            busy_state = save_btn.evaluate("b => ({disabled: b.disabled, text: b.textContent.trim()})") if save_btn.count() else {"missing": True}
            rp2.evaluate("""() => {
                const b = document.querySelector('[data-testid="req-save-btn"]');
                if (b) b.click();
            }""")
            rp2.keyboard.press("Enter")
            rp2.wait_for_timeout(2000)
            err_txt = rp2.locator('#editError:visible, [data-testid="req-error"]:visible').all_inner_texts()
            i2_info = {"busy_state": busy_state, "post_count": captured_posts["n"], "urls": captured_posts["urls"], "errText": err_txt}
            results["measurements"]["R-I2"] = i2_info
            results["checks"]["R-I2_save_pending_disable_no_duplicate"] = (busy_state.get("disabled") is True and busy_state.get("text") == "保存中…" and captured_posts["n"] == 1)
            rp2.close()

            # C3 max widths
            page.set_viewport_size({"width": 1440, "height": 900})
            widths_info = {}
            for path, sel, limit in (("/requirements", "main", 1650), ("/reports", ".rep-shell", 1040), ("/settings", ".settings-width", 1280)):
                page.goto(base + path)
                page.wait_for_timeout(300)
                w_rect = page.locator(sel).first.bounding_box()
                widths_info[path] = {"selector": sel, "width": w_rect["width"] if w_rect else None, "limit": limit}
            results["measurements"]["content_max_widths"] = widths_info
            results["checks"]["R-C3_content_max_widths"] = all(v["width"] is not None and v["width"] <= v["limit"] + 1 for v in widths_info.values())
            # visual first content block gaps (reports .gen-card, settings first content panel)
            gap_extra = {}
            for path, sel in (("/reports", ".rep-main > .gen-card, .rep-main > :first-child"), ("/settings", "main.settings-v1-content, .settings-width .tab-panel, .settings-width section")):
                page.goto(base + path)
                page.wait_for_timeout(400)
                g = page.evaluate("""(sel) => {
                    const shell = document.querySelector('.ui-page-header-shell').getBoundingClientRect();
                    const el = document.querySelector(sel);
                    return el ? el.getBoundingClientRect().top - shell.bottom : null;
                }""", sel)
                gap_extra[path] = g
            results["measurements"]["first_block_gap_extra"] = gap_extra

            # H1 axe landmark checks + H2 legend aria-labelledby + H4 metric dialog
            axe_src = (ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js").read_text(encoding="utf-8")
            hp.route("**/__axe_local__.js", lambda route: route.fulfill(status=200, content_type="application/javascript", body=axe_src))
            hp.goto(base + "/")
            hp.wait_for_timeout(1500)
            hp.add_script_tag(url=base + "/__axe_local__.js")
            hp_axe = hp.evaluate("""async () => {
                const r = await window.axe.run(document, {runOnly: {type: 'rule', values: ['landmark-one-main', 'page-has-heading-one']}, resultTypes: ['violations']});
                return r.violations.map(v => v.id);
            }""")
            hp.get_by_role("button", name=re.compile("图例与工具")).click()
            hp.wait_for_timeout(300)
            legend_info = hp.evaluate("""() => {
                const tog = document.querySelector('#gantt-toggle');
                const panel = document.querySelector('#gantt-actions');
                if (!panel || !tog) return {exists: false};
                const lb = panel.getAttribute('aria-labelledby');
                const t = lb ? document.getElementById(lb) : null;
                return {exists: true, visible: panel.getClientRects().length > 0, expanded: tog.getAttribute('aria-expanded'), labelledby: lb, labelText: t ? t.textContent.trim() : null};
            }""")
            hp.keyboard.press("Escape")
            hp.wait_for_timeout(300)
            metric_res = hp.evaluate("""async () => {
                const btn = document.querySelector('#stats button.stat');
                if (!btn) return {btn: false};
                btn.focus();
                btn.click();
                await new Promise(r => setTimeout(r, 300));
                const dlg = document.querySelector('#metric-details');
                const open = !!(dlg && dlg.open);
                const lb = dlg ? dlg.getAttribute('aria-labelledby') : null;
                const t = lb ? document.getElementById(lb) : null;
                return {btn: true, open, labelledby: lb, labelText: t ? t.textContent.trim() : null};
            }""")
            hp.keyboard.press("Escape")
            hp.wait_for_timeout(300)
            metric_closed = hp.evaluate("() => !document.querySelector('#metric-details') || !document.querySelector('#metric-details').open")

            hp.goto(base + "/board")
            hp.locator(".ui-page-header-shell").wait_for()
            hp.add_script_tag(url=base + "/__axe_local__.js")
            board_axe = hp.evaluate("""async () => {
                const r = await window.axe.run(document, {runOnly: {type: 'rule', values: ['landmark-one-main', 'page-has-heading-one']}, resultTypes: ['violations']});
                return r.violations.map(v => v.id);
            }""")
            results["measurements"]["h1_h2_h4_extra"] = {"home_axe": hp_axe, "board_axe": board_axe, "legend": legend_info, "metric_dialog": metric_res, "metric_closed_esc": metric_closed}
            results["checks"]["R-H1_axe_main_h1"] = (hp_axe == [] and board_axe == [] and home_info["mains"] == 1)
            results["checks"]["R-H2_gantt_panel_aria"] = bool(legend_info.get("exists") and legend_info.get("visible") and legend_info.get("expanded") == "true" and legend_info.get("labelText"))
            results["checks"]["R-H4_metric_dialog_contract"] = bool(metric_res.get("open") and metric_res.get("labelText") and metric_closed)

            # R-G2 manual reduce motion via settings UI across routes & system true precedence
            mp = ctx.new_page()
            mp.set_default_timeout(10000)
            mp.goto(base + "/settings")
            rm_check = mp.locator('[data-testid="reduced-motion-check"]')
            rm_check.wait_for(state="visible")
            if not rm_check.is_checked():
                rm_check.check()
            mp.wait_for_timeout(200)
            rm_on_settings = mp.evaluate("() => document.documentElement.classList.contains('reduce-motion') && document.documentElement.getAttribute('data-reduced-motion') === '1'")
            mp.goto(base + "/board")
            mp.locator(".ui-page-header-shell").wait_for()
            rm_persists = mp.evaluate("() => document.documentElement.classList.contains('reduce-motion') && document.documentElement.getAttribute('data-reduced-motion') === '1'")
            mp.goto(base + "/settings")
            mp.locator('[data-testid="reduced-motion-check"]').wait_for(state="visible")
            rm2 = mp.locator('[data-testid="reduced-motion-check"]')
            if rm2.is_checked():
                rm2.uncheck()
            mp.emulate_media(reduced_motion="reduce")
            mp.wait_for_timeout(200)
            rm_manual_false_sys_true = mp.evaluate("() => document.documentElement.classList.contains('reduce-motion') && document.documentElement.getAttribute('data-reduced-motion') === '1'")
            mp.emulate_media(reduced_motion="no-preference")
            mp.evaluate("() => localStorage.removeItem('tm2.reducedMotion.manual')")
            mp.close()
            results["measurements"]["R-G2_manual_rm"] = {"on": rm_on_settings, "persist": rm_persists, "sys_true_wins": rm_manual_false_sys_true}
            results["checks"]["R-G2_manual_settings_reduce_motion"] = rm_on_settings and rm_persists and rm_manual_false_sys_true

            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_f.close()
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.rmtree(tmp_root, ignore_errors=True)
        shutil.rmtree(chrome_tmp, ignore_errors=True)

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: v for k, v in results["checks"].items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

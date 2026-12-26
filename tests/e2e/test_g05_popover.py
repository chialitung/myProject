"""S-05 / G-05：UiPopover 键盘焦点契约、外部点击不抢焦点、抽屉/弹窗内浮层层级。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
NODE_BIN_DIR = Path("/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin")
NODE_BIN = str(NODE_BIN_DIR / "node") if (NODE_BIN_DIR / "node").is_file() else "node"
EVIDENCE_DIR = Path(os.environ["TM2_G05_SAVE"]) if os.environ.get("TM2_G05_SAVE") else ROOT / "UI验收" / "G01-G11" / "G-05"

PANEL_FOCUSABLE_JS = """
const selector = 'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
function visible(el) {
  if (!(el instanceof HTMLElement)) return false;
  const r = el.getBoundingClientRect();
  if (r.width === 0 || r.height === 0) return false;
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    const cs = getComputedStyle(n);
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
  }
  return true;
}
function pageList() { return Array.from(document.querySelectorAll(selector)).filter(visible); }
function panelList() { const p = document.querySelector('.ui-popover-panel'); return p ? Array.from(p.querySelectorAll(selector)).filter(visible) : []; }
"""

HARNESS_JS = """
import { createApp, h, ref } from 'vue';
import { UiDialog, UiDrawer, UiDropdownMenu, UiPopover, UiSelect } from './src/components/ui/index.ts';
import './src/styles/tokens.css';
import './src/styles/themes.css';
import './src/styles/motion.css';
import './src/styles/base.css';
import './src/styles/v1/theme.css';
import './src/styles/materials.css';
import './src/components/ui/ui.css';

const params = new URLSearchParams(location.search);
const host = params.get('host') || 'drawer';

function renderControls() {
  return h('div', { style: 'display:flex;flex-direction:column;gap:12px;padding:4px;min-width:280px;' }, [
    h('input', { 'data-testid': 'host-input', type: 'text', 'aria-label': '宿主输入' }),
    h(UiPopover, { ariaLabel: '宿主Popover', placement: 'bottom-start' }, {
      reference: () => h('button', { type: 'button', 'data-testid': 'h-pop-trigger' }, '宿主Popover触发'),
      default: () => [
        h('button', { type: 'button', 'data-testid': 'p-item-1' }, '选项一'),
        h('button', { type: 'button', 'data-testid': 'p-item-2' }, '选项二'),
        h('input', { 'data-testid': 'p-input-3', 'aria-label': '浮层输入三' }),
      ],
    }),
    h(UiSelect, {
      id: 'h-select',
      modelValue: 'a',
      options: [{ value: 'a', label: '选项 A' }, { value: 'b', label: '选项 B' }, { value: 'c', label: '选项 C' }],
    }),
    h(UiDropdownMenu, {
      label: '宿主下拉菜单',
      items: [{ key: 'k1', label: '菜单第一项' }, { key: 'k2', label: '菜单第二项' }],
    }),
  ]);
}

const App = {
  setup() {
    const drawerOpen = ref(host !== 'dialog');
    const dialogOpen = ref(host === 'dialog');
    return () => {
      if (host === 'edge') {
        return h('div', { style: 'min-height:100vh;background:var(--bg);' }, [
          h('div', { style: 'position:fixed;right:2px;bottom:2px;' }, [
            h(UiPopover, { ariaLabel: '右下角浮层', placement: 'bottom-end' }, {
              reference: () => h('button', { type: 'button', 'data-testid': 'edge-pop-btn' }, '右下角Popover'),
              default: () => h('div', { style: 'width:260px;height:150px;padding:8px;' }, '靠近右下角边缘的浮层内容，需要 flip/shift 保持在视口内'),
            }),
          ]),
          h('div', { style: 'position:fixed;left:2px;bottom:2px;' }, [
            h(UiSelect, {
              id: 'edge-select',
              modelValue: 'a',
              placement: 'bottom-start',
              options: Array.from({ length: 8 }, (_, i) => ({ value: String(i), label: '边缘下拉选项 ' + (i + 1) })),
            }),
          ]),
          h('div', { style: 'position:fixed;right:2px;top:2px;' }, [
            h(UiDropdownMenu, {
              label: '右上菜单',
              placement: 'bottom-end',
              items: Array.from({ length: 8 }, (_, i) => ({ key: 'e' + i, label: '右上菜单项 ' + (i + 1) })),
            }),
          ]),
        ]);
      }
      return h('main', { style: 'min-height:100vh;padding:16px;' }, [
        h('button', { type: 'button', 'data-testid': 'page-outside' }, '页面外部按钮'),
        host === 'dialog'
          ? h(UiDialog, { open: dialogOpen.value, title: '宿主弹窗', size: 'lg', 'onUpdate:open': (v) => { dialogOpen.value = v; } }, { default: () => renderControls() })
          : h(UiDrawer, { open: drawerOpen.value, title: '宿主抽屉', size: 'md', 'onUpdate:open': (v) => { drawerOpen.value = v; } }, { default: () => renderControls() }),
      ]);
    };
  },
};
createApp(App).mount('#app');
"""

VITE_LAUNCH_JS = """
import { createServer } from 'vite';
const server = await createServer({
  root: process.cwd(),
  appType: 'custom',
  logLevel: 'error',
  plugins: [{
    name: 'm7-g05-harness-html',
    configureServer(s) {
      s.middlewares.use((req, res, next) => {
        const u = (req.url || '').split('?')[0];
        if (u === '/__m7_g05_harness.html') {
          res.setHeader('Content-Type', 'text/html; charset=utf-8');
          res.end('<!doctype html><html lang="zh-CN" data-theme="jade"><head><meta charset="utf-8"><link rel="icon" href="data:,"><title>M7 G-05 Harness</title></head><body><div id="app"></div><script type="module" src="/' + process.env.ENTRY_NAME + '"></script></body></html>');
          return;
        }
        next();
      });
    },
  }],
  server: { host: '127.0.0.1', port: Number(process.env.VITE_PORT), strictPort: true, proxy: { '/api': process.env.API_TARGET } },
});
await server.listen();
console.log('VITE_READY');
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def harness_server(server) -> str:
    entry_name = f"__m7_g05_harness_{os.getpid()}_{uuid.uuid4().hex[:6]}.mjs"
    entry_path = WEB_DIR / entry_name
    entry_path.write_text(HARNESS_JS, encoding="utf-8")
    port = _free_port()
    env = os.environ.copy()
    env["PATH"] = f"{NODE_BIN_DIR}:{env.get('PATH', '')}"
    env.update({"ENTRY_NAME": entry_name, "VITE_PORT": str(port), "API_TARGET": server["base_url"]})
    log_path = ROOT / ".runtime" / f"m7-g05-vite-{port}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [NODE_BIN, "--input-type=module", "-e", VITE_LAUNCH_JS],
            cwd=str(WEB_DIR),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    try:
        import urllib.request

        deadline = time.time() + 40
        base_url = f"http://127.0.0.1:{port}"
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Vite dev 进程退出：{log_path.read_text(encoding='utf-8')[-2000:]}")
            try:
                if urllib.request.urlopen(f"{base_url}/src/styles/tokens.css", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            raise RuntimeError(f"Vite dev 未就绪：{log_path.read_text(encoding='utf-8')[-2000:]}")
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        entry_path.unlink(missing_ok=True)
        log_path.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _ensure_evidence_dir():
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)


def _save_json(name: str, data) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _open_board_compact(page: Page, base_url: str) -> None:
    page.set_viewport_size({"width": 1024, "height": 768})
    page.goto(f"{base_url}/board", wait_until="domcontentloaded")
    page.locator('[data-testid="kanban-filter-btn"]').wait_for(state="visible", timeout=15000)
    page.wait_for_timeout(350)


def test_s05a_b_board_trigger_aria_and_keyboard_open(page: Page, server) -> None:
    _open_board_compact(page, server["base_url"])
    trig = page.locator('[data-testid="kanban-filter-btn"]')
    assert trig.evaluate("(el) => el.tagName") == "BUTTON"
    assert trig.get_attribute("aria-expanded") == "false"
    controls_id = trig.get_attribute("aria-controls")
    assert controls_id

    page.locator('[data-testid="board-search"]').click()
    page.keyboard.press("Tab")
    assert page.evaluate("(sel) => document.activeElement === document.querySelector(sel)", '[data-testid="kanban-filter-btn"]')

    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")
    m = page.evaluate(
        PANEL_FOCUSABLE_JS
        + """
        () => {
          const btn = document.querySelector('[data-testid="kanban-filter-btn"]');
          const p = document.querySelector('.ui-popover-panel');
          const fl = panelList();
          return {
            expanded: btn.getAttribute('aria-expanded'),
            controls: btn.getAttribute('aria-controls'),
            panelId: p.id,
            role: p.getAttribute('role'),
            ariaModal: p.getAttribute('aria-modal'),
            overflow: document.body.style.overflow,
            activeInside: p.contains(document.activeElement),
            isFirstFocusable: document.activeElement === fl[0],
            focusableCount: fl.length,
          };
        }"""
    )
    assert m["expanded"] == "true"
    assert m["controls"] == m["panelId"] and m["panelId"]
    assert m["role"] == "dialog"
    assert m["ariaModal"] != "true"
    assert m["overflow"] != "hidden"
    assert m["activeInside"] and m["isFirstFocusable"]
    assert m["focusableCount"] >= 3

    page.screenshot(path=str(EVIDENCE_DIR / "board-filter-popover-keyboard-1024x768.png"), animations="disabled")

    page.evaluate("() => document.querySelector('[data-testid=\"kanban-filter-btn\"]').focus()")
    scroll_before = page.evaluate("() => window.scrollY")
    page.keyboard.press(" ")
    page.wait_for_timeout(80)
    assert trig.get_attribute("aria-expanded") == "false"
    assert page.evaluate("(sel) => document.activeElement === document.querySelector(sel)", '[data-testid="kanban-filter-btn"]')

    page.keyboard.press(" ")
    page.wait_for_timeout(80)
    assert trig.get_attribute("aria-expanded") == "true"
    assert page.evaluate("() => document.querySelector('.ui-popover-panel').contains(document.activeElement)")
    assert page.evaluate("() => window.scrollY") == scroll_before


def test_s05c_board_tab_order_and_boundaries(page: Page, server) -> None:
    _open_board_compact(page, server["base_url"])
    trig_sel = '[data-testid="kanban-filter-btn"]'

    page.locator('[data-testid="board-search"]').click()
    page.keyboard.press("Tab")
    assert page.evaluate(f"() => document.activeElement === document.querySelector('{trig_sel}')")
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")

    n = page.evaluate(PANEL_FOCUSABLE_JS + "() => panelList().length")
    assert n >= 3
    steps = []
    for idx in range(1, n):
        page.keyboard.press("Tab")
        active_idx = page.evaluate(PANEL_FOCUSABLE_JS + "() => panelList().indexOf(document.activeElement)")
        steps.append(active_idx)
        assert active_idx == idx

    page.keyboard.press("Tab")
    page.wait_for_timeout(80)
    assert page.locator(".ui-popover-panel").count() == 0
    after_idx = page.evaluate(
        PANEL_FOCUSABLE_JS
        + """
        () => {
          const all = pageList();
          const i = all.indexOf(document.querySelector('[data-testid="kanban-filter-btn"]'));
          return { activeIdx: all.indexOf(document.activeElement), triggerIdx: i };
        }"""
    )
    assert after_idx["activeIdx"] == after_idx["triggerIdx"] + 1

    page.evaluate(f"() => document.querySelector('{trig_sel}').focus()")
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")
    assert page.evaluate(PANEL_FOCUSABLE_JS + "() => document.activeElement === panelList()[0]")

    page.keyboard.press("Shift+Tab")
    assert page.evaluate(f"() => document.activeElement === document.querySelector('{trig_sel}')")
    page.keyboard.press("Shift+Tab")
    page.wait_for_timeout(80)
    assert page.locator(".ui-popover-panel").count() == 0
    prev_idx = page.evaluate(
        PANEL_FOCUSABLE_JS
        + """
        () => {
          const all = pageList();
          const i = all.indexOf(document.querySelector('[data-testid="kanban-filter-btn"]'));
          return { activeIdx: all.indexOf(document.activeElement), triggerIdx: i };
        }"""
    )
    assert prev_idx["activeIdx"] == prev_idx["triggerIdx"] - 1

    page.evaluate(f"() => document.querySelector('{trig_sel}').focus()")
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")
    page.evaluate("() => document.querySelector('[data-testid=\"board-search\"]').focus()")
    page.wait_for_timeout(80)
    assert page.locator(".ui-popover-panel").count() == 0
    assert page.evaluate("() => document.activeElement === document.querySelector('[data-testid=\"board-search\"]')")


def test_s05d_board_escape_exact_focus_and_dev_smoke(page: Page, server) -> None:
    _open_board_compact(page, server["base_url"])
    trig_sel = '[data-testid="kanban-filter-btn"]'
    page.evaluate(f"() => document.querySelector('{trig_sel}').focus()")
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")
    page.keyboard.press("Tab")
    assert page.evaluate(PANEL_FOCUSABLE_JS + "() => document.activeElement === panelList()[1]")
    page.keyboard.press("Escape")
    page.wait_for_timeout(80)
    m = page.evaluate(
        f"""() => {{
          const b = document.querySelector('{trig_sel}');
          return {{ open: !!document.querySelector('.ui-popover-panel'), expanded: b.getAttribute('aria-expanded'), exact: document.activeElement === b, tag: document.activeElement.tagName }};
        }}"""
    )
    assert m == {"open": False, "expanded": "false", "exact": True, "tag": "BUTTON"}

    page.goto(f"{server['base_url']}/dev/components", wait_until="domcontentloaded")
    dev_btn = page.locator("button", has_text="打开 Popover")
    dev_btn.wait_for(state="visible")
    dev_btn.scroll_into_view_if_needed()
    dev_btn.focus()
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")
    assert page.evaluate("() => document.querySelector('.ui-popover-panel').contains(document.activeElement)")
    page.keyboard.press("Escape")
    page.locator(".ui-popover-panel").wait_for(state="detached")
    is_exact = page.evaluate("() => document.activeElement === Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('打开 Popover'))")
    assert is_exact


def test_s05e_pointer_outside_clicks_never_steal_focus(page: Page, server) -> None:
    _open_board_compact(page, server["base_url"])
    trig = page.locator('[data-testid="kanban-filter-btn"]')
    search = page.locator('[data-testid="board-search"]')

    def click_center(sel: str) -> None:
        pos = page.locator(sel).evaluate(
            """el => {
              const r = el.getBoundingClientRect();
              const x = r.left + r.width / 2, y = r.top + r.height / 2;
              const hit = document.elementFromPoint(x, y);
              return { x, y, hitOk: hit === el || el.contains(hit) };
            }"""
        )
        assert pos["hitOk"], f"目标中心被遮挡：{sel} -> {pos}"
        page.mouse.click(pos["x"], pos["y"])

    trig.click()
    page.locator(".ui-popover-panel").wait_for(state="visible")
    page.locator('[data-testid="kanban-date-from"]').focus()
    click_center('[data-testid="board-search"]')
    assert page.locator(".ui-popover-panel").count() == 0
    m1_now = page.evaluate(
        """() => ({
          isSearch: document.activeElement === document.querySelector('[data-testid="board-search"]'),
          isTrig: document.activeElement === document.querySelector('[data-testid="kanban-filter-btn"]'),
        })"""
    )
    page.wait_for_timeout(220)
    m1_later = page.evaluate(
        """() => ({
          open: !!document.querySelector('.ui-popover-panel'),
          expanded: document.querySelector('[data-testid="kanban-filter-btn"]').getAttribute('aria-expanded'),
          isSearch: document.activeElement === document.querySelector('[data-testid="board-search"]'),
          isTrig: document.activeElement === document.querySelector('[data-testid="kanban-filter-btn"]'),
          isSpan: document.activeElement?.classList?.contains('ui-popover-reference'),
        })"""
    )
    assert m1_now == {"isSearch": True, "isTrig": False}
    assert m1_later == {"open": False, "expanded": "false", "isSearch": True, "isTrig": False, "isSpan": False}

    trig.click()
    page.locator(".ui-popover-panel").wait_for(state="visible")
    page.locator('[data-testid="kanban-date-from"]').focus()
    click_center('[data-testid="kanban-refresh-btn"]')
    page.wait_for_timeout(80)
    assert page.locator(".ui-popover-panel").count() == 0
    assert not page.evaluate("() => document.activeElement === document.querySelector('[data-testid=\"kanban-filter-btn\"]')")

    trig.click()
    page.locator(".ui-popover-panel").wait_for(state="visible")
    blank = page.evaluate(
        """() => {
          const p = document.querySelector('.ui-popover-panel').getBoundingClientRect();
          for (let y = 40; y < window.innerHeight - 20; y += 13) {
            for (let x = 6; x < 80; x += 7) {
              if (x > p.left - 4 && x < p.right + 4 && y > p.top - 4 && y < p.bottom + 4) continue;
              const el = document.elementFromPoint(x, y);
              if (el && !el.closest('button, a, input, select, textarea, [tabindex], .ui-popover-panel')) return { x, y };
            }
          }
          return null;
        }"""
    )
    assert blank is not None
    page.mouse.click(blank["x"], blank["y"])
    page.wait_for_timeout(80)
    assert page.locator(".ui-popover-panel").count() == 0
    assert not page.evaluate("() => document.activeElement === document.querySelector('[data-testid=\"kanban-filter-btn\"]')")

    trig.click()
    page.locator(".ui-popover-panel").wait_for(state="visible")
    trig.click()
    page.locator(".ui-popover-panel").wait_for(state="detached")
    trig.focus()
    page.keyboard.press("Enter")
    page.locator(".ui-popover-panel").wait_for(state="visible")


def _first_menu_item_and_panel_js(kind: str) -> str:
    if kind == "popover":
        return """() => {
          const panel = document.querySelector('.ui-popover-panel');
          const item = panel && panel.querySelector('[data-testid="p-item-1"]');
          return _measure(item, panel);
        }"""
    if kind == "select":
        return """() => {
          const panel = document.querySelector('.ui-select-menu');
          const item = panel && panel.querySelector('.ui-select-option');
          return _measure(item, panel);
        }"""
    return """() => {
      const panel = document.querySelector('.ui-menu-list');
      const item = panel && panel.querySelector('.ui-menu-item');
      return _measure(item, panel);
    }"""


MEASURE_PRELUDE_JS = """
window._measure = (item, panel) => {
  if (!item || !panel) return { ok: false, reason: 'missing' };
  const r = item.getBoundingClientRect();
  const pr = panel.getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const hit = document.elementFromPoint(cx, cy);
  return {
    ok: hit === item || item.contains(hit),
    cx, cy,
    hitTag: hit ? hit.tagName : null,
    panelRect: { left: pr.left, top: pr.top, right: pr.right, bottom: pr.bottom },
    z: Number(getComputedStyle(panel).zIndex || 0),
  };
};
"""


def test_s05d_and_s05f_host_drawer_and_dialog(browser: Browser, harness_server: str) -> None:
    results = {"drawer": {}, "dialog": {}}
    for host in ("drawer", "dialog"):
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
        page = ctx.new_page()
        try:
            page.goto(f"{harness_server}/__m7_g05_harness.html?host={host}", wait_until="domcontentloaded")
            host_sel = ".ui-drawer-panel" if host == "drawer" else ".ui-dialog-panel"
            page.locator(host_sel).wait_for(state="visible")
            page.wait_for_timeout(400)

            trig = page.locator('[data-testid="h-pop-trigger"]')
            trig.focus()
            page.keyboard.press("Enter")
            page.locator(".ui-popover-panel").wait_for(state="visible")
            page.keyboard.press("Tab")
            assert page.locator('[data-testid="p-item-2"]').evaluate("(el) => document.activeElement === el")
            page.keyboard.press("Escape")
            page.wait_for_timeout(120)
            esc_res = page.evaluate(
                f"""() => ({{
                  popOpen: !!document.querySelector('.ui-popover-panel'),
                  hostOpen: !!document.querySelector('{host_sel}'),
                  focusExact: document.activeElement === document.querySelector('[data-testid="h-pop-trigger"]'),
                }})"""
            )
            assert esc_res == {"popOpen": False, "hostOpen": True, "focusExact": True}, (host, esc_res)
            results[host]["escape_in_host"] = esc_res

            open_specs = [
                ("popover", '[data-testid="h-pop-trigger"]', ".ui-popover-panel"),
                ("select", "#h-select", ".ui-select-menu"),
                ("dropdown", None, ".ui-menu-list"),
            ]
            host_z = page.locator(host_sel).evaluate("el => Number(getComputedStyle(el).zIndex) || 0")
            if host == "dialog":
                host_z = page.locator(".ui-overlay").evaluate("el => Number(getComputedStyle(el).zIndex) || host_z")

            for kind, btn_sel, panel_sel in open_specs:
                page.evaluate(f"() => document.querySelector('{host_sel}').focus()")
                if kind == "dropdown":
                    page.locator(f"{host_sel} .ui-dropdown > button.ui-btn").click()
                else:
                    page.locator(btn_sel).click()
                page.locator(panel_sel).wait_for(state="visible")
                page.wait_for_timeout(120)
                m = page.evaluate(MEASURE_PRELUDE_JS + _first_menu_item_and_panel_js(kind))
                assert m["ok"], f"{host} {kind} 菜单被遮挡: {m}"
                assert m["z"] > host_z, f"{host} {kind} z={m['z']} 不高于宿主 {host_z}"
                pr = m["panelRect"]
                assert pr["left"] >= -1 and pr["right"] <= 1280 + 1 and pr["top"] >= -1 and pr["bottom"] <= 800 + 1
                if kind == "popover":
                    page.locator('[data-testid="p-item-1"]').focus()
                    page.keyboard.press("Tab")
                    assert page.evaluate("() => document.activeElement === document.querySelector('[data-testid=\"p-item-2\"]')")
                results[host][kind] = {**m, "host_z": host_z}
                page.keyboard.press("Escape")
                page.wait_for_timeout(100)
                assert page.locator(host_sel).count() == 1 and page.locator(host_sel).is_visible()

            page.screenshot(path=str(EVIDENCE_DIR / f"s05f-{host}-floating-zorder.png"), animations="disabled")
        finally:
            ctx.close()

    _save_json("s05d_s05f_host_results.json", results)


def test_s05f_edge_flip_and_shift_keeps_menus_inside_viewport(browser: Browser, harness_server: str) -> None:
    ctx = browser.new_context(viewport={"width": 1024, "height": 768}, locale="zh-CN")
    page = ctx.new_page()
    out = {}
    try:
        page.goto(f"{harness_server}/__m7_g05_harness.html?host=edge", wait_until="domcontentloaded")
        page.locator('[data-testid="edge-pop-btn"]').wait_for(state="visible")
        page.wait_for_timeout(300)
        cases = [
            ("popover", '[data-testid="edge-pop-btn"]', ".ui-popover-panel"),
            ("select", "#edge-select", ".ui-select-menu"),
            ("dropdown", "button:has-text('右上菜单')", ".ui-menu-list"),
        ]
        for name, trig_sel, panel_sel in cases:
            page.locator(trig_sel).first.click()
            page.locator(panel_sel).wait_for(state="visible")
            page.wait_for_timeout(150)
            m = page.locator(panel_sel).evaluate(
                """el => {
                  const r = el.getBoundingClientRect();
                  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, w: r.width, h: r.height, vw: window.innerWidth, vh: window.innerHeight };
                }"""
            )
            out[name] = m
            assert m["left"] >= 7.5, (name, m)
            assert m["right"] <= m["vw"] - 7.5, (name, m)
            assert m["top"] >= -1 and m["bottom"] <= m["vh"] + 1, (name, m)
            page.keyboard.press("Escape")
            page.wait_for_timeout(100)
    finally:
        ctx.close()
    _save_json("s05f_edge_reflow.json", out)

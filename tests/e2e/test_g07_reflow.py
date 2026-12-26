"""S-07 / G-07：200% 文字放大、去 122px 自适应 Header、200%/400% 回流、焦点防遮挡。"""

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
EVIDENCE_DIR = Path(os.environ["TM2_G07_SAVE"]) if os.environ.get("TM2_G07_SAVE") else ROOT / "UI验收" / "G01-G11" / "G-07"

PAGES = [
    ("/board", "工作看板", '[data-testid="kanban-new-btn"]', '[data-testid="board-search"]'),
    ("/requirements", "需求管理", '[data-testid="req-new-btn"]', '[data-testid="req-search"]'),
    ("/reports", "周报中心", '[data-testid="generate-weekly-btn"]', "#report-date"),
    ("/settings", "配置中心", "#settings-nav button:not([disabled])", 'main.settings-v1-content input:not([type="hidden"]), main.settings-v1-content select'),
]

VIEWPORTS_5 = [(1440, 900), (1280, 800), (1024, 768), (800, 600), (390, 844)]
ZOOM_VIEWPORTS = [(1440, 900), (800, 600), (390, 844)]

FONT_ZOOM_JS = """() => {
  window.__fontZoomBackup = [];
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('svg') || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(el.tagName)) continue;
    if (!Array.from(el.childNodes).some(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim())) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const px = parseFloat(cs.fontSize);
    if (!Number.isFinite(px)) continue;
    window.__fontZoomBackup.push([el, el.style.fontSize]);
    el.style.fontSize = (px * 2) + 'px';
  }
}"""

FONT_RESTORE_JS = """() => {
  if (window.__fontZoomBackup) {
    for (const [el, size] of window.__fontZoomBackup) el.style.fontSize = size;
    window.__fontZoomBackup = null;
  }
}"""


def _save_json(name: str, data) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _page_text_zoom_metrics(page: Page, primary_sel: str, search_sel: str) -> dict:
    return page.evaluate(
        """({ primarySel, searchSel }) => {
          const leafSel = 'button, a, input, select, textarea, [role="button"]';
          const isVis = (el) => {
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) return false;
            for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
              const cs = getComputedStyle(n);
              if (cs.display === 'none' || cs.visibility === 'hidden') return false;
            }
            return true;
          };
          const leaves = Array.from(document.querySelectorAll(leafSel)).filter(el => isVis(el) && !el.querySelector(leafSel));
          const overlaps = [];
          const interArea = (a, b) => {
            const ix = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
            const iy = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
            return ix * iy;
          };
          for (let i = 0; i < leaves.length; i++) {
            for (let j = i + 1; j < leaves.length; j++) {
              const a = leaves[i], b = leaves[j];
              if (a.contains(b) || b.contains(a)) continue;
              const area = interArea(a.getBoundingClientRect(), b.getBoundingClientRect());
              if (area > 2) overlaps.push({ a: a.textContent?.trim().slice(0, 12) || a.className, b: b.textContent?.trim().slice(0, 12) || b.className, area });
            }
          }
          const h1 = document.querySelector('h1');
          const back = document.querySelector('.ui-back-link');
          const h1r = h1.getBoundingClientRect(), br = back.getBoundingClientRect();
          let h1Trunc = false;
          for (let n = h1; n; n = n.parentElement) {
            if (getComputedStyle(n).overflow === 'hidden') { h1Trunc = h1.scrollWidth > h1.clientWidth + 1; break; }
          }
          const hitOk = (el) => {
            if (!el || !isVis(el)) return false;
            el.scrollIntoView({ block: 'center', inline: 'nearest' });
            const r = el.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return hit === el || el.contains(hit);
          };
          const pickFirstVisible = (sel) => Array.from(document.querySelectorAll(sel)).find(isVis) || null;
          const primary = pickFirstVisible(primarySel) || pickFirstVisible('main button:not([disabled]), .panel button:not([disabled])');
          const search = pickFirstVisible(searchSel) || pickFirstVisible('input[type="search"], main input:not([type="hidden"]), main select');
          return {
            overlapCount: overlaps.length,
            overlaps: overlaps.slice(0, 6),
            h1BackArea: interArea(h1r, br),
            h1Trunc,
            scrollW: document.documentElement.scrollWidth,
            innerW: window.innerWidth,
            primaryOk: hitOk(primary),
            searchOk: hitOk(search),
            backOk: hitOk(back),
            backTag: back.tagName,
            backPos: getComputedStyle(back).position,
            h1FontSize: getComputedStyle(h1).fontSize,
          };
        }""",
        {"primarySel": primary_sel, "searchSel": search_sel},
    )


def test_s07a_five_viewports_and_200pct_text_zoom(browser: Browser, server) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    baseline_out = []
    zoom_out = []
    footer_zoom_out = []
    try:
        for w, h in VIEWPORTS_5:
            for path, _title, primary, _search in PAGES:
                page.set_viewport_size({"width": w, "height": h})
                page.goto(server["base_url"] + path, wait_until="domcontentloaded")
                page.locator(".ui-page-header-shell").wait_for(state="visible", timeout=15000)
                page.wait_for_timeout(250)
                m = page.evaluate(
                    """() => {
                      const h1 = document.querySelector('.ui-page-header-main h1').getBoundingClientRect();
                      const back = document.querySelector('.ui-back-link').getBoundingClientRect();
                      const main = document.querySelector('.ui-page-header-main');
                      const backEl = document.querySelector('.ui-back-link');
                      return {
                        h1BackOverlap: Math.max(0, Math.min(h1.right, back.right) - Math.max(h1.left, back.left)) * Math.max(0, Math.min(h1.bottom, back.bottom) - Math.max(h1.top, back.top)),
                        backRight: back.right, innerW: window.innerWidth,
                        backPos: getComputedStyle(backEl).position,
                        mainWrap: getComputedStyle(main).flexWrap,
                        scrollW: document.documentElement.scrollWidth,
                      };
                    }"""
                )
                baseline_out.append({"path": path, "viewport": [w, h], **m})
                assert m["h1BackOverlap"] == 0, (path, w, m)
                assert m["backRight"] <= w + 1, (path, w, m)
                assert m["backPos"] == "static", (path, w, m)
                assert m["mainWrap"] == "wrap", (path, w, m)
                assert m["scrollW"] <= w, (path, w, m)

        for w, h in ZOOM_VIEWPORTS:
            for path, title, primary, search in PAGES:
                page.set_viewport_size({"width": w, "height": h})
                page.goto(server["base_url"] + path, wait_until="domcontentloaded")
                page.locator(".ui-page-header-shell").wait_for(state="visible", timeout=15000)
                page.wait_for_timeout(300)
                h1_font_before = page.locator("h1").first.evaluate("el => getComputedStyle(el).fontSize")
                page.evaluate(FONT_ZOOM_JS)
                page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                m = _page_text_zoom_metrics(page, primary, search)
                entry = {"path": path, "viewport": [w, h], "h1FontBefore": h1_font_before, **m}
                zoom_out.append(entry)
                assert m["overlapCount"] == 0, f"{path}@{w} 文字2x重叠: {m['overlaps']}"
                assert m["h1BackArea"] == 0
                assert not m["h1Trunc"]
                assert m["primaryOk"] and m["searchOk"] and m["backOk"], f"{path}@{w} 关键控件不可命中: {m}"
                assert m["scrollW"] <= m["innerW"] + 1, f"{path}@{w} 页面横向溢出: {m['scrollW']} > {m['innerW']}"
                assert m["backTag"] == "A" and m["backPos"] != "absolute"
                if (w, h) == (1440, 900):
                    page.screenshot(path=str(EVIDENCE_DIR / f"s07a-zoom2x-{title}-{w}x{h}.png"), animations="disabled")
                page.evaluate(FONT_RESTORE_JS)
                page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                h1_font_after = page.locator("h1").first.evaluate("el => getComputedStyle(el).fontSize")
                assert h1_font_after == h1_font_before

        # Open Drawer and Dialog on /dev/components with 2x text zoom: footer buttons must not overlap or exceed panel
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(server["base_url"] + "/dev/components", wait_until="domcontentloaded")
        page.get_by_test_id("open-drawer-md").wait_for(state="visible")
        page.wait_for_timeout(300)
        for open_tid, panel_sel, cancel_tid, primary_tid in (
            ("open-drawer-md", ".ui-drawer-panel", "drawer-cancel-btn", "drawer-primary-btn"),
            ("open-dialog-md", ".ui-dialog-panel", "dialog-cancel-btn", "dialog-confirm-btn"),
        ):
            for w, h in ZOOM_VIEWPORTS:
                page.set_viewport_size({"width": w, "height": h})
                page.get_by_test_id(open_tid).click()
                page.locator(panel_sel).wait_for(state="visible")
                page.wait_for_timeout(300)
                page.evaluate(FONT_ZOOM_JS)
                page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                fm = page.evaluate(
                    """({ panelSel, cancelTid, primaryTid }) => {
                      const p = document.querySelector(panelSel);
                      const pr = p.getBoundingClientRect();
                      const c = document.querySelector(`[data-testid="${cancelTid}"]`);
                      const b = document.querySelector(`[data-testid="${primaryTid}"]`);
                      const cr = c.getBoundingClientRect(), br = b.getBoundingClientRect();
                      const ix = Math.max(0, Math.min(cr.right, br.right) - Math.max(cr.left, br.left));
                      const iy = Math.max(0, Math.min(cr.bottom, br.bottom) - Math.max(cr.top, br.top));
                      return { area: ix * iy, cancelRight: cr.right, primaryRight: br.right, panelRight: pr.right, cancelH: cr.height, primaryH: br.height };
                    }""",
                    {"panelSel": panel_sel, "cancelTid": cancel_tid, "primaryTid": primary_tid},
                )
                footer_zoom_out.append({"panel": panel_sel, "viewport": [w, h], **fm})
                assert fm["area"] <= 2, f"{panel_sel}@{w} 底栏按钮重叠: {fm}"
                assert fm["cancelRight"] <= fm["panelRight"] + 1 and fm["primaryRight"] <= fm["panelRight"] + 1
                page.evaluate(FONT_RESTORE_JS)
                page.locator(f"{panel_sel} .ui-close-btn").click()
                page.locator(panel_sel).wait_for(state="detached")
                page.wait_for_timeout(200)
    finally:
        ctx.close()

    _save_json("s07a_baseline_5viewports.json", baseline_out)
    _save_json("s07a_text_zoom_2x.json", zoom_out)
    _save_json("s07a_overlay_footer_zoom.json", footer_zoom_out)


def test_s07b_static_and_wrapped_header_back(page: Page, server) -> None:
    ui_css = (ROOT / "web/src/components/ui/ui.css").read_text(encoding="utf-8")
    assert "122px" not in ui_css

    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(server["base_url"] + "/board", wait_until="domcontentloaded")
    page.locator(".ui-page-header-shell").wait_for(state="visible")
    page.wait_for_timeout(300)
    page.evaluate(FONT_ZOOM_JS)
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    m = page.evaluate(
        """() => {
          const back = document.querySelector('.ui-back-link');
          const gs = document.querySelector('.group-switch');
          const h1 = document.querySelector('h1');
          const r = el => el.getBoundingClientRect();
          const overlap = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
          const br = r(back);
          const hit = document.elementFromPoint(br.left + br.width / 2, br.top + br.height / 2);
          return {
            tag: back.tagName, pos: getComputedStyle(back).position,
            overlapGroup: overlap(br, r(gs)), overlapH1: overlap(br, r(h1)),
            clickable: hit === back || back.contains(hit),
          };
        }"""
    )
    page.evaluate(FONT_RESTORE_JS)
    assert m["tag"] == "A" and m["pos"] != "absolute"
    assert m["overlapGroup"] == 0 and m["overlapH1"] == 0 and m["clickable"]


def test_s07c_200_and_400_percent_reflow(page: Page, server) -> None:
    results = []
    for w, h in [(640, 720), (320, 720)]:
        for path, _title, primary_sel, _search in PAGES:
            page.set_viewport_size({"width": w, "height": h})
            page.goto(server["base_url"] + path, wait_until="domcontentloaded")
            page.locator(".ui-page-header-shell").wait_for(state="visible", timeout=15000)
            page.wait_for_timeout(300)
            sw = page.evaluate("() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth })")
            assert sw["scrollW"] <= w + 1, f"{path}@{w} 横向溢出: {sw}"

            # Reach primary command or back link via keyboard
            found_primary = False
            found_back = False
            for _ in range(140):
                page.keyboard.press("Tab")
                st = page.evaluate(
                    f"""() => {{
                      const a = document.activeElement;
                      return {{ isPrimary: !!a?.closest('{primary_sel}') || a?.matches('{primary_sel}'), isBack: a?.classList?.contains('ui-back-link') || false }};
                    }}"""
                )
                found_primary = found_primary or st["isPrimary"]
                found_back = found_back or st["isBack"]
                if found_primary and found_back:
                    break
            assert found_back, f"{path}@{w} 键盘无法到达返回链接"
            assert found_primary, f"{path}@{w} 键盘无法到达主操作 {primary_sel}"
            results.append({"path": path, "viewport": [w, h], **sw, "keyboardPrimary": found_primary, "keyboardBack": found_back})
            if w == 320:
                page.screenshot(path=str(EVIDENCE_DIR / f"s07c-reflow-320-{path.strip('/')}.png"), animations="disabled")
    _save_json("s07c_reflow.json", results)


DIALOG_HARNESS_JS = """
import { createApp, h, ref } from 'vue';
import { UiDialog, UiDrawer } from './src/components/ui/index.ts';
import './src/styles/tokens.css';
import './src/styles/themes.css';
import './src/styles/motion.css';
import './src/styles/base.css';
import './src/styles/v1/theme.css';
import './src/styles/materials.css';
import './src/components/ui/ui.css';

const kind = new URLSearchParams(location.search).get('kind') || 'dialog';

const App = {
  setup() {
    const open = ref(true);
    const fields = h('div', { style: 'display:flex;flex-direction:column;gap:18px;padding:8px 0;' }, [
      ...Array.from({ length: 24 }, (_, i) => h('label', { style: 'display:flex;flex-direction:column;gap:4px;' }, [
        `字段 ${i + 1}`,
        h('input', { 'data-testid': 'dlg-field-' + i, 'aria-label': '字段 ' + (i + 1) }),
      ])),
    ]);
    const footer = () => [
      h('button', { type: 'button', style: 'min-height:34px;padding:0 14px;', 'data-testid': 'dlg-cancel' }, '取消'),
      h('button', { type: 'button', style: 'min-height:34px;padding:0 14px;', 'data-testid': 'dlg-save' }, '保存'),
    ];
    return () => kind === 'drawer'
      ? h(UiDrawer, { open: open.value, title: '长表单抽屉', size: 'md', 'onUpdate:open': (v) => { open.value = v; } }, { default: () => fields, footer })
      : h(UiDialog, { open: open.value, title: '长表单弹窗', size: 'lg', 'onUpdate:open': (v) => { open.value = v; } }, { default: () => fields, footer });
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
    name: 'm7-g07-harness-html',
    configureServer(s) {
      s.middlewares.use((req, res, next) => {
        const u = (req.url || '').split('?')[0];
        if (u === '/__m7_g07_harness.html') {
          res.setHeader('Content-Type', 'text/html; charset=utf-8');
          res.end('<!doctype html><html lang="zh-CN" data-theme="jade"><head><meta charset="utf-8"><link rel="icon" href="data:,"><title>M7 G-07 Harness</title></head><body><div id="app"></div><script type="module" src="/' + process.env.ENTRY_NAME + '"></script></body></html>');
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
def dialog_harness_url(server) -> str:
    entry_name = f"__m7_g07_harness_{os.getpid()}_{uuid.uuid4().hex[:6]}.mjs"
    entry_path = WEB_DIR / entry_name
    entry_path.write_text(DIALOG_HARNESS_JS, encoding="utf-8")
    port = _free_port()
    env = os.environ.copy()
    env["PATH"] = f"{NODE_BIN_DIR}:{env.get('PATH', '')}"
    env.update({"ENTRY_NAME": entry_name, "VITE_PORT": str(port), "API_TARGET": server["base_url"]})
    log_path = ROOT / ".runtime" / f"m7-g07-vite-{port}.log"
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

        base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 40
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Vite dev 进程退出：{log_path.read_text(encoding='utf-8')[-2000:]}")
            try:
                if urllib.request.urlopen(f"{base_url}/src/styles/tokens.css", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            raise RuntimeError("Vite dev 未就绪")
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        entry_path.unlink(missing_ok=True)
        log_path.unlink(missing_ok=True)


TAB_SAMPLE_JS = """({ panelSel }) => {
  const a = document.activeElement;
  if (!a || a === document.body || !(a instanceof HTMLElement)) return { skip: true };
  const cs = getComputedStyle(a);
  const r = a.getBoundingClientRect();
  if (r.width === 0 || r.height === 0 || cs.display === 'none' || cs.visibility === 'hidden') return { skip: true };
  let panel = null, headerBottom = 0, footerTop = window.innerHeight;
  if (panelSel) {
    panel = document.querySelector(panelSel);
    if (!panel || !panel.contains(a)) return { skip: true };
    const hdr = panel.querySelector('.ui-dialog-header, .ui-drawer-header');
    const ftr = panel.querySelector('.ui-dialog-footer, .ui-drawer-footer');
    if ((hdr && hdr.contains(a)) || (ftr && ftr.contains(a))) return { skip: true };
    headerBottom = hdr ? hdr.getBoundingClientRect().bottom : 0;
    footerTop = ftr ? ftr.getBoundingClientRect().top : window.innerHeight;
  } else {
    if (a.closest('.ui-page-header-shell') || a.closest('.global-test-banner')) return { skip: true };
    const shell = document.querySelector('.ui-page-header-shell');
    const banner = document.querySelector('.global-test-banner');
    headerBottom = Math.max(shell ? shell.getBoundingClientRect().bottom : 0, banner ? banner.getBoundingClientRect().bottom : 0);
  }
  const sx = r.left + r.width / 2;
  const sy = r.top + Math.min(3, r.height / 2);
  let hit = document.elementFromPoint(sx, sy);
  let hitOk = !!hit && (hit === a || a.contains(hit));
  if (!hitOk && hit && hit.tagName === 'LABEL' && a.tagName === 'INPUT') {
    const midHit = document.elementFromPoint(sx, r.top + r.height / 2);
    hitOk = midHit === a || a.contains(midHit);
  }
  return { skip: false, top: r.top, bottom: r.bottom, headerBottom, footerTop, vh: window.innerHeight, hitOk };
}"""


def test_s07d_tab_focus_unoccluded_both_banner_states(browser: Browser, server, dialog_harness_url: str) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for banner_on in (False, True):
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        if banner_on:
            ctx.route(
                "**/api/v2/environment",
                lambda route: route.fulfill(
                    status=200,
                    json={"data": {"environment": "test", "label": "测试环境", "switchable": True, "active_db": "test.sqlite3", "production_db": "board.sqlite3", "test_db": "test.sqlite3", "test_db_exists": True}},
                ),
            )
        page = ctx.new_page()
        try:
            for path, _title, _primary, _search in PAGES:
                for pos in ("middle", "bottom"):
                    page.set_viewport_size({"width": 1440, "height": 900})
                    page.goto(server["base_url"] + path, wait_until="domcontentloaded")
                    page.locator(".ui-page-header-shell").wait_for(state="visible", timeout=15000)
                    page.wait_for_timeout(300)
                    if banner_on:
                        page.locator(".global-test-banner").wait_for(state="visible", timeout=5000)
                    else:
                        assert page.locator(".global-test-banner").count() == 0
                    page.evaluate(
                        """(p) => {
                          const max = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
                          window.scrollTo(0, p === 'middle' ? max / 2 : max);
                          if (document.activeElement) document.activeElement.blur();
                        }""",
                        pos,
                    )
                    page.wait_for_timeout(120)
                    checked = 0
                    presses = 0
                    fails = []
                    while checked < 60 and presses < 260:
                        page.keyboard.press("Tab")
                        presses += 1
                        s = page.evaluate(TAB_SAMPLE_JS, {"panelSel": None})
                        if s.get("skip"):
                            continue
                        checked += 1
                        ok = s["top"] >= s["headerBottom"] - 1 and s["bottom"] <= s["vh"] + 1 and s["hitOk"]
                        if not ok:
                            fails.append({"step": checked, **s})
                    assert presses >= 60
                    assert checked >= 50, f"{path} {pos} 有效焦点样本不足: {checked}"
                    assert not fails, f"banner={banner_on} {path} {pos} 焦点被遮挡: {fails[:4]}"
                    results.append({"banner": banner_on, "path": path, "scroll": pos, "presses": presses, "checked": checked, "fails": len(fails)})
        finally:
            ctx.close()

    # Drawer and Dialog inner Tab focus 30 steps each
    overlay_results = []
    for kind, panel_sel in (("drawer", ".ui-drawer-panel"), ("dialog", ".ui-dialog-panel")):
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
        page = ctx.new_page()
        try:
            page.goto(f"{dialog_harness_url}/__m7_g07_harness.html?kind={kind}", wait_until="domcontentloaded")
            page.locator(panel_sel).wait_for(state="visible")
            page.wait_for_timeout(350)
            page.evaluate(f"() => document.querySelector('{panel_sel} [data-testid=\"dlg-field-0\"]')?.focus() || document.querySelector('[data-testid=\"dlg-field-0\"]').focus()")
            checked = 0
            presses = 0
            fails = []
            visited_fields = set()
            for _ in range(140):
                if checked >= 30:
                    break
                page.keyboard.press("Tab")
                presses += 1
                s = page.evaluate(TAB_SAMPLE_JS, {"panelSel": panel_sel})
                if s.get("skip"):
                    continue
                checked += 1
                fid = page.evaluate("() => document.activeElement.getAttribute('data-testid')")
                visited_fields.add(fid)
                ok = s["top"] >= s["headerBottom"] - 1 and s["bottom"] <= s["footerTop"] + 1 and s["hitOk"]
                if not ok:
                    fails.append({"step": checked, **s})
            assert checked >= 30, f"{kind} 有效样本 {checked} 不足 30"
            assert len(visited_fields) >= 24, f"{kind} 遍历字段不足: {len(visited_fields)}"
            assert not fails, f"{kind} 内焦点被标题栏/底栏遮挡: {fails[:4]}"
            overlay_results.append({"kind": kind, "checked": checked, "visitedFields": len(visited_fields), "fails": len(fails)})
        finally:
            ctx.close()

    _save_json("s07d_focus_unoccluded.json", {"pages": results, "overlays": overlay_results})

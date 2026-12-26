"""S-09 / G-09：共享组件脱离 v1 令牌别名、正式 z 层级与无 v1/theme.css 渲染一致性。"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

import pytest
from playwright.sync_api import Browser

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
NODE_BIN_DIR = Path("/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin")
NODE_BIN = str(NODE_BIN_DIR / "node") if (NODE_BIN_DIR / "node").is_file() else "node"
EVIDENCE_DIR = Path(os.environ["TM2_G09_SAVE"]) if os.environ.get("TM2_G09_SAVE") else ROOT / "UI验收" / "G01-G11" / "G-09"

PAGES = ["/board", "/requirements", "/reports", "/settings"]

MEASURE_JS = """() => {
  const shell = document.querySelector('.ui-page-header-shell');
  const back = document.querySelector('.ui-back-link');
  const scs = getComputedStyle(shell);
  const bcs = getComputedStyle(back);
  const rootCs = getComputedStyle(document.documentElement);
  return {
    shell: {
      position: scs.position,
      backgroundColor: scs.backgroundColor,
      backgroundImage: scs.backgroundImage,
      backdropFilter: scs.backdropFilter,
      borderBottomColor: scs.borderBottomColor,
      borderBottomWidth: scs.borderBottomWidth,
      boxShadow: scs.boxShadow,
      zIndex: scs.zIndex,
    },
    back: {
      color: bcs.color,
      backgroundColor: bcs.backgroundColor,
      borderColor: bcs.borderColor,
      borderWidth: bcs.borderWidth,
      boxShadow: bcs.boxShadow,
    },
    rootZSticky: rootCs.getPropertyValue('--z-sticky').trim(),
    rootZPopover: rootCs.getPropertyValue('--z-popover').trim(),
  };
}"""

VITE_SPA_JS = """
import { createServer } from 'vite';
const server = await createServer({
  root: process.cwd(),
  appType: 'spa',
  logLevel: 'error',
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
def vite_spa_url(server) -> str:
    port = _free_port()
    env = os.environ.copy()
    env["PATH"] = f"{NODE_BIN_DIR}:{env.get('PATH', '')}"
    env.update({"VITE_PORT": str(port), "API_TARGET": server["base_url"]})
    log_path = ROOT / ".runtime" / f"m7-g09-vite-{port}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [NODE_BIN, "--input-type=module", "-e", VITE_SPA_JS],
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
                if urllib.request.urlopen(f"{base_url}/src/main.ts", timeout=1).status == 200:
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
        log_path.unlink(missing_ok=True)


def test_s09a_static_formal_tokens_and_z_layers() -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    ui_css = (WEB_DIR / "src/components/ui/ui.css").read_text(encoding="utf-8")
    tokens_css = (WEB_DIR / "src/styles/tokens.css").read_text(encoding="utf-8")
    theme_refs = ui_css.count("var(--theme-")
    assert theme_refs == 0
    assert "--theme-z-sticky" not in ui_css
    assert "var(--tint" not in ui_css
    assert re.search(r"\.ui-page-header-shell\s*\{[^}]*z-index:\s*var\(--z-sticky\);", ui_css)
    assert re.search(r"--z-sticky:\s*500\s*;", tokens_css)

    vue_theme_refs = {}
    for vue_file in (WEB_DIR / "src/components/ui").glob("*.vue"):
        text = vue_file.read_text(encoding="utf-8")
        styles = "\n".join(m.group(1) for m in re.finditer(r"<style[^>]*>([\s\S]*?)</style>", text))
        cnt = len(re.findall(r"var\(\s*--theme-", styles))
        if cnt:
            vue_theme_refs[vue_file.name] = cnt
    assert not vue_theme_refs

    _save_json_static = {
        "ui_css_var_theme_count": theme_refs,
        "shared_vue_style_var_theme": vue_theme_refs,
        "z_sticky_definition": 500,
        "header_shell_z": "var(--z-sticky)",
    }
    (EVIDENCE_DIR / "s09a_static.json").write_text(json.dumps(_save_json_static, ensure_ascii=False, indent=2), encoding="utf-8")


def test_s09b_without_v1_theme_css_styles_identical(browser: Browser, server, vite_spa_url: str) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    ctx_normal = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    ctx_plain = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")

    intercepted = {"count": 0, "urls": []}

    def block_v1_theme(route):
        intercepted["count"] += 1
        intercepted["urls"].append(route.request.url)
        route.fulfill(status=200, content_type="application/javascript", body="export default {};\n")

    ctx_plain.route(re.compile(r".*/src/styles/v1/theme\.css.*"), block_v1_theme)

    normal_res = {}
    plain_res = {}
    popover_z = {}
    try:
        for path in PAGES:
            p1 = ctx_normal.new_page()
            p1.goto(vite_spa_url + path, wait_until="networkidle")
            p1.locator(".ui-page-header-shell").wait_for(state="visible", timeout=20000)
            p1.wait_for_function("() => { const b = document.querySelector('.ui-back-link'); return b && b.getBoundingClientRect().width > 0 && getComputedStyle(b).borderTopWidth === '1px'; }", timeout=15000)
            p1.wait_for_timeout(200)
            normal_res[path] = p1.evaluate(MEASURE_JS)
            p1.close()

            p2 = ctx_plain.new_page()
            p2.goto(vite_spa_url + path, wait_until="networkidle")
            p2.locator(".ui-page-header-shell").wait_for(state="visible", timeout=20000)
            p2.wait_for_function("() => { const b = document.querySelector('.ui-back-link'); return b && b.getBoundingClientRect().width > 0 && getComputedStyle(b).borderTopWidth === '1px'; }", timeout=15000)
            p2.wait_for_timeout(200)
            plain_res[path] = p2.evaluate(MEASURE_JS)
            if path == "/board":
                p2.screenshot(path=str(EVIDENCE_DIR / "s09b-board-no-v1-theme.png"), animations="disabled")
            p2.close()

        for name, ctx in (("normal", ctx_normal), ("plain", ctx_plain)):
            page = ctx.new_page()
            page.goto(vite_spa_url + "/dev/components", wait_until="networkidle")
            page.locator("button", has_text="打开 Popover").wait_for(state="visible", timeout=20000)
            page.wait_for_timeout(300)
            btn = page.locator("button", has_text="打开 Popover")
            btn.scroll_into_view_if_needed()
            btn.click()
            page.locator(".ui-popover-panel").wait_for(state="visible")
            page.wait_for_timeout(200)
            pz = page.locator(".ui-popover-panel").evaluate(
                "el => ({ z: Number(getComputedStyle(el).zIndex), bg: getComputedStyle(el).backgroundColor, bc: getComputedStyle(el).borderColor, color: getComputedStyle(el).color })"
            )
            popover_z[name] = pz["z"]
            if name == "plain":
                page.screenshot(path=str(EVIDENCE_DIR / "s09b-dev-popover-no-v1-theme.png"), animations="disabled")
            page.keyboard.press("Escape")
            page.locator(".ui-popover-panel").wait_for(state="detached")

            page.get_by_test_id("open-drawer-md").click()
            page.locator(".ui-drawer-panel").wait_for(state="visible")
            page.wait_for_timeout(250)
            drawer_m = page.locator(".ui-drawer-panel").evaluate(
                "el => ({ z: Number(getComputedStyle(el).zIndex), w: el.getBoundingClientRect().width, bg: getComputedStyle(el).backgroundColor })"
            )
            page.keyboard.press("Escape")
            page.locator(".ui-drawer-panel").wait_for(state="detached")

            page.get_by_test_id("open-dialog-md").click()
            page.locator(".ui-dialog-panel").wait_for(state="visible")
            page.wait_for_timeout(250)
            dialog_m = page.evaluate(
                """() => ({
                  overlayZ: Number(getComputedStyle(document.querySelector('.ui-overlay')).zIndex),
                  bg: getComputedStyle(document.querySelector('.ui-dialog-panel')).backgroundColor,
                  radius: getComputedStyle(document.querySelector('.ui-dialog-panel')).borderRadius,
                })"""
            )
            page.keyboard.press("Escape")
            page.locator(".ui-dialog-panel").wait_for(state="detached")
            if name == "normal":
                overlays_normal = {"popover": pz, "drawer": drawer_m, "dialog": dialog_m}
            else:
                overlays_plain = {"popover": pz, "drawer": drawer_m, "dialog": dialog_m}
            page.close()

        assert overlays_normal == overlays_plain, (overlays_normal, overlays_plain)
        assert overlays_plain["popover"]["bg"] not in ("rgba(0, 0, 0, 0)", "transparent")
        assert overlays_plain["drawer"]["z"] == 1101 and abs(overlays_plain["drawer"]["w"] - 560) <= 1
        assert overlays_plain["dialog"]["overlayZ"] == 1200

        assert intercepted["count"] >= len(PAGES), f"v1/theme.css 未全部拦截：{intercepted}"
        for path in PAGES:
            n = normal_res[path]
            p = plain_res[path]
            assert n == p, f"{path} 无 v1/theme.css 计算样式不一致：\n normal={n}\n plain={p}"
            assert p["rootZSticky"] == "500"
            assert p["shell"]["zIndex"] == "500"
            assert p["shell"]["backgroundColor"] not in ("rgba(0, 0, 0, 0)", "transparent")
            assert p["shell"]["borderBottomColor"] not in ("rgba(0, 0, 0, 0)", "transparent")
            assert p["shell"]["borderBottomWidth"] != "0px"
            assert p["back"]["color"] != "rgb(0, 0, 0)"
            assert p["back"]["backgroundColor"] not in ("rgba(0, 0, 0, 0)", "transparent")
            assert p["back"]["borderColor"] not in ("rgba(0, 0, 0, 0)", "transparent")

        assert popover_z["normal"] == popover_z["plain"] == 1250

        assert popover_z["plain"] > 1101
    finally:
        ctx_normal.close()
        ctx_plain.close()

    (EVIDENCE_DIR / "s09b_no_v1_theme_styles.json").write_text(
        json.dumps({"normal": normal_res, "without_v1_theme": plain_res, "popoverZ": popover_z, "overlays": overlays_plain, "intercepted": intercepted}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

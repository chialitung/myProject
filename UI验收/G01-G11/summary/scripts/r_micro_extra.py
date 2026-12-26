from __future__ import annotations
import json, os, shutil, socket, subprocess, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
chrome_tmp = tempfile.mkdtemp(prefix="tm2pw-mic-", dir="/tmp")
os.environ["TMPDIR"] = chrome_tmp
tmp_root = Path(tempfile.mkdtemp(prefix="tm2-m10-mic-", dir="/tmp"))
db_path = tmp_root / "db" / "board.sqlite3"
db_path.parent.mkdir(parents=True, exist_ok=True)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = int(s.getsockname()[1])
env = os.environ.copy()
env.update({"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "XDG_STATE_HOME": str(tmp_root/"state"), "XDG_CONFIG_HOME": str(tmp_root/"config"), "XDG_CACHE_HOME": str(tmp_root/"cache"), "TMPDIR": str(tmp_root/"tmp")})
for k in ("TM_BOARD_DB", "DEEPSEEK_API_KEY"): env.pop(k, None)
log_f = open(ROOT / ".runtime/m10-logs/r-micro-server.log", "w", encoding="utf-8")
proc = subprocess.Popen(["/home/chialitung/.local/share/tm-board2-dev/venv/bin/python", "-m", "app", "--db", str(db_path), "serve", "--port", str(port)], cwd=str(ROOT), env=env, stdout=log_f, stderr=subprocess.STDOUT)
base = f"http://127.0.0.1:{port}"
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(f"{base}/readyz", timeout=1) as r:
            if r.status == 200: break
    except Exception:
        time.sleep(0.2)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        ctx = b.new_context(viewport={"width": 1280, "height": 800}, locale="zh-CN")
        pg = ctx.new_page()
        pg.goto(base + "/dev/components")
        pg.get_by_test_id("open-long-drawer").wait_for()
        pg.wait_for_timeout(400)
        before_box = pg.locator(".ui-page-header, main, body").first.bounding_box()
        before_w = pg.evaluate("() => (document.querySelector('main') || document.body).getBoundingClientRect().width")

        pg.get_by_test_id("open-long-drawer").click()
        pg.locator(".ui-drawer-panel").wait_for(state="visible")
        pg.wait_for_timeout(300)
        last = pg.get_by_test_id("long-body-last-field").locator("input, textarea").first
        if last.count() == 0: last = pg.locator("#long-body-last-input input, #long-body-last-input").first
        drawer_geom = pg.evaluate("""() => {
            const body = document.querySelector('.ui-drawer-body');
            body.scrollTop = body.scrollHeight;
            const f = document.querySelector('[data-testid="long-body-last-field"] input, #long-body-last-input');
            f.focus(); f.scrollIntoView({block: 'nearest'});
            const r = f.getBoundingClientRect();
            const ft = document.querySelector('.ui-drawer-footer').getBoundingClientRect();
            const hd = document.querySelector('.ui-drawer-header').getBoundingClientRect();
            return {bottom: r.bottom, top: r.top, footerTop: ft.top, headerBottom: hd.bottom};
        }""")
        drawer_ok = drawer_geom["bottom"] <= drawer_geom["footerTop"] + 1 and drawer_geom["top"] >= drawer_geom["headerBottom"] - 1
        pg.get_by_test_id("long-drawer-confirm").click()
        pg.wait_for_timeout(300)
        confirm_closed = pg.locator(".ui-drawer-panel:visible").count() == 0
        action1 = pg.locator('[data-testid="dev-overlay-examples"]').get_attribute("data-demo-action")
        after_w = pg.evaluate("() => (document.querySelector('main') || document.body).getBoundingClientRect().width")

        pg.get_by_test_id("open-long-drawer").click()
        pg.locator(".ui-drawer-panel").wait_for(state="visible")
        pg.wait_for_timeout(250)
        pg.get_by_test_id("long-drawer-cancel").click()
        pg.wait_for_timeout(300)
        cancel_closed = pg.locator(".ui-drawer-panel:visible").count() == 0
        action2 = pg.locator('[data-testid="dev-overlay-examples"]').get_attribute("data-demo-action")

        # Long Dialog body non-occlusion via real UiDialog DOM
        pg.get_by_test_id("open-dialog-md").click()
        pg.locator(".ui-dialog-panel").wait_for(state="visible")
        pg.wait_for_timeout(300)
        dlg_geom = pg.evaluate("""async () => {
            const body = document.querySelector('.ui-dialog-body');
            for (let i = 0; i < 30; i++) {
                const inp = document.createElement('input');
                inp.type = 'text'; inp.value = 'row-' + i; inp.style.display = 'block'; inp.style.margin = '8px';
                body.appendChild(inp);
            }
            const last = document.createElement('input'); last.id = 'm10-dlg-last'; last.style.display = 'block'; last.style.margin = '8px';
            body.appendChild(last);
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
            body.scrollTop = body.scrollHeight;
            last.focus(); last.scrollIntoView({block: 'nearest'});
            const r = last.getBoundingClientRect();
            const ft = document.querySelector('.ui-dialog-footer').getBoundingClientRect();
            const hd = document.querySelector('.ui-dialog-header').getBoundingClientRect();
            return {bottom: r.bottom, top: r.top, footerTop: ft.top, headerBottom: hd.bottom};
        }""")
        dlg_ok = dlg_geom["bottom"] <= dlg_geom["footerTop"] + 1 and dlg_geom["top"] >= dlg_geom["headerBottom"] - 1
        b.close()
        res = {
            "checks": {"R-E3_long_drawer_and_dialog_scroll_and_buttons": drawer_ok and confirm_closed and cancel_closed and dlg_ok and action1 == "long-confirmed" and action2 != "long-confirmed", "R-F1_layout_width_stable": abs(after_w - before_w) <= 1},
            "measurements": {"drawer_geom": drawer_geom, "dialog_geom": dlg_geom, "confirm_closed": confirm_closed, "cancel_closed": cancel_closed, "action_after_confirm": action1, "action_after_cancel": action2, "main_width_before_after": [before_w, after_w]},
        }
        (ROOT / ".runtime/m10-logs/r-micro-extra.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=2))
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()
    log_f.close()
    shutil.rmtree(tmp_root, ignore_errors=True)
    shutil.rmtree(chrome_tmp, ignore_errors=True)

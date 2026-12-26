from __future__ import annotations
import json, os, re, shutil, sys, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.e2e.test_m6_views import RealApi

chrome_tmp = tempfile.mkdtemp(prefix="tm2pw-i2-", dir="/tmp")
os.environ["TMPDIR"] = chrome_tmp
tmp_root = Path(tempfile.mkdtemp(prefix="tm2-m10-i2-", dir="/tmp"))
db_path = tmp_root / "db" / "board.sqlite3"
db_path.parent.mkdir(parents=True, exist_ok=True)
import socket
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = int(s.getsockname()[1])
venv_py = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
env = os.environ.copy()
env.update({"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "XDG_STATE_HOME": str(tmp_root/"state"), "XDG_CONFIG_HOME": str(tmp_root/"config"), "XDG_CACHE_HOME": str(tmp_root/"cache"), "TMPDIR": str(tmp_root/"tmp")})
for k in ("TM_BOARD_DB", "DEEPSEEK_API_KEY"): env.pop(k, None)
log_f = open(ROOT / ".runtime/m10-logs/r-i2-server.log", "w", encoding="utf-8")
import subprocess
proc = subprocess.Popen([str(venv_py), "-m", "app", "--db", str(db_path), "serve", "--port", str(port)], cwd=str(ROOT), env=env, stdout=log_f, stderr=subprocess.STDOUT)
base = f"http://127.0.0.1:{port}"
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(f"{base}/readyz", timeout=1) as r:
            if r.status == 200: break
    except Exception:
        time.sleep(0.2)
api = RealApi(base)
mod = api.create_module("防重复模块")
api.create_stage(mod["id"], "防重复阶段", "dev")
api.req("POST", "/api/v2/stakeholders", {"name": "防重复提出人", "role": "测试", "enabled": True}, ok=(201,))

out_path = ROOT / ".runtime/m10-logs/r-supplement.json"
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = ctx.new_page()
        posts = {"n": 0, "urls": []}
        def handle_save(route):
            if route.request.method != "POST":
                return route.continue_()
            posts["n"] += 1
            posts["urls"].append(route.request.url)
            time.sleep(1.5)
            route.continue_()
        page.route(re.compile(r".*/api/v2/requirements/save(\?.*)?$"), handle_save)
        page.goto(f"{base}/requirements")
        page.get_by_test_id("req-new-btn").click()
        page.get_by_test_id("req-title").wait_for(state="visible")
        page.get_by_test_id("req-title").fill("防重复提交验证需求")
        page.get_by_test_id("req-requester").select_option("防重复提出人")
        page.get_by_test_id("req-module").click()
        page.locator("#req-module-select-listbox").get_by_text("防重复模块", exact=True).click()
        page.wait_for_timeout(200)
        for st_sel in page.locator("#drawer select:visible").all():
            if st_sel.get_attribute("id") not in ("req-requester-select", "req-module-select"):
                opts = st_sel.locator("option:not([disabled])").evaluate_all("os => os.map(o => ({v: o.value})).filter(x => x.v)")
                if opts and not st_sel.input_value():
                    st_sel.select_option(opts[0]["v"])
        desc = page.locator("#req-description.ProseMirror")
        desc.click()
        page.keyboard.insert_text("防重复验证描述内容")
        page.wait_for_timeout(200)
        save_btn = page.get_by_test_id("req-save-btn")
        save_btn.click(no_wait_after=True)
        page.wait_for_timeout(150)
        busy = save_btn.evaluate("b => ({disabled: b.disabled, text: b.textContent.trim(), ariaBusy: b.getAttribute('aria-busy')})")
        page.wait_for_timeout(850)
        page.evaluate("() => { const b = document.querySelector('[data-testid=req-save-btn]'); if (b) b.click(); }")
        page.keyboard.press("Enter")
        page.wait_for_timeout(2500)
        post_count = posts["n"]
        errs = page.locator(".req-field-error:visible, #editError:visible").all_inner_texts()
        print("VALIDATION_ERRORS:", errs, flush=True)
        drawer_closed = page.locator('[data-testid="req-drawer"]:visible').count() == 0
        ok = (busy["disabled"] is True and busy["text"] == "保存中…" and post_count == 1)
        d = json.loads(out_path.read_text(encoding="utf-8"))
        d["measurements"]["R-I2"] = {"busy_state": busy, "post_count": post_count, "urls": posts["urls"], "drawer_closed_after_200": drawer_closed, "method": "route sleep 1.5s then continue_ to real backend; script re-click at ~1s + Enter; post-200 wait 2.5s"}
        d["checks"]["R-I2_save_pending_disable_no_duplicate"] = ok
        out_path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": ok, "busy": busy, "post_count": post_count, "drawer_closed": drawer_closed}, ensure_ascii=False))
        browser.close()
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()
    log_f.close()
    shutil.rmtree(tmp_root, ignore_errors=True)
    shutil.rmtree(chrome_tmp, ignore_errors=True)

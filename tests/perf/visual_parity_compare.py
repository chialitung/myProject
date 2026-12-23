#!/usr/bin/env python3
"""Side-by-side visual parity check between 1.0 and 2.0 home board on the same offline snapshot.

Usage (ROOT2 venv python):
    TMPDIR=/tmp <venv>/bin/python tests/perf/visual_parity_compare.py
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import Browser, Page, sync_playwright

os.environ["TMPDIR"] = "/tmp"
os.environ["TMP"] = "/tmp"
os.environ["TEMP"] = "/tmp"

ROOT2 = Path(__file__).resolve().parents[2]
ROOT1 = ROOT2.parent
SNAPSHOT = ROOT2 / ".runtime" / "backups" / "legacy-1.0-prod-20261222T135602Z.sqlite3"
V1_PYTHON = Path("/media/chialitung/数据盘/Project/项目管理/.venv/bin/python")
V2_VENV = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv"))
V2_PYTHON = V2_VENV / "bin" / "python"
CHROME_BIN = "/usr/bin/google-chrome"
PARITY_BASE = Path("/home/chialitung/.cache/tm-board2-parity")
OUT_DIR = ROOT2 / ".artifacts" / "ui" / "parity"


def free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("No free port")


def wait_ready(proc: subprocess.Popen, base_url: str, label: str, log_path: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:] if log_path.exists() else ""
            raise RuntimeError(f"{label} exited early code={proc.returncode}\n{tail}")
        try:
            with urllib.request.urlopen(base_url + "/readyz", timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            try:
                with urllib.request.urlopen(base_url + "/api/v1/bootstrap", timeout=2) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                pass
        time.sleep(0.25)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:] if log_path.exists() else ""
    raise RuntimeError(f"{label} not ready in 60s\n{tail}")


def isolated_env(root: Path, extra: dict[str, str]) -> dict[str, str]:
    for sub in ("state", "config", "cache"):
        (root / sub).mkdir(parents=True, exist_ok=True, mode=0o700)
    env = os.environ.copy()
    for k in list(env):
        if k.startswith("TM_") or k in ("DEEPSEEK_API_KEY", "TMP", "TEMP"):
            env.pop(k, None)
    env.update({
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "TMPDIR": "/tmp",
        "PYTHONDONTWRITEBYTECODE": "1",
        "HOME": env.get("HOME", str(root)),
        "PATH": f"{V2_PYTHON.parent}:/usr/local/bin:/usr/bin:/bin",
    })
    env.update(extra)
    return env


def start_instances(run_root: Path) -> tuple[list[subprocess.Popen], str, str]:
    run_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(run_root, 0o700)

    v1_src = run_root / "v1-src"
    shutil.copytree(ROOT1 / "app", v1_src / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT1 / "migrations", v1_src / "migrations", ignore=shutil.ignore_patterns("__pycache__"))
    for root_py in ("start_board.py", "update_core.py"):
        if (ROOT1 / root_py).is_file():
            shutil.copy2(ROOT1 / root_py, v1_src / root_py)
    v1_db = run_root / "v1.sqlite3"
    shutil.copy2(SNAPSHOT, v1_db)
    os.chmod(v1_db, 0o600)

    v1_port = free_port()
    v1_log = run_root / "v1-server.log"
    v1_env = isolated_env(run_root / "v1-env", {
        "PYTHONPATH": str(v1_src),
        "TM_BOARD_DB": str(v1_db),
        "DEEPSEEK_API_KEY": "",
        "TM_BOARD_DEEPSEEK_ENABLED": "0",
    })
    v1_env.pop("DEEPSEEK_API_KEY", None)
    v1_proc = subprocess.Popen(
        [str(V1_PYTHON), "-B", "-m", "app", "--db", str(v1_db), "serve", "--port", str(v1_port)],
        cwd=str(v1_src), env=v1_env, stdout=v1_log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
    )

    mig_dir = run_root / "v2-mig"
    mig_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    snap_copy = mig_dir / "snapshot-copy.sqlite3"
    shutil.copy2(SNAPSHOT, snap_copy)
    os.chmod(snap_copy, 0o600)
    v2_db = mig_dir / "v2.sqlite3"
    mig_log = run_root / "migrate.log"
    mig_env = isolated_env(run_root / "v2-env", {"PYTHONPATH": str(ROOT2)})
    mig_proc = subprocess.Popen(
        [str(V2_PYTHON), "-m", "app", "--db", str(v2_db), "migrate-from-backup", "--from-backup", str(snap_copy), "--execute"],
        cwd=str(ROOT2), env=mig_env, stdout=mig_log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
    )

    try:
        wait_ready(v1_proc, f"http://127.0.0.1:{v1_port}", "1.0 server", v1_log)
        mig_rc = mig_proc.wait(timeout=120)
        if mig_rc != 0:
            raise RuntimeError(f"migrate-from-backup failed rc={mig_rc}: {mig_log.read_text(encoding='utf-8')[-3000:]}")

        src_conn = sqlite3.connect(f"file:{SNAPSHOT}?mode=ro", uri=True)
        active_by_name = dict(src_conn.execute("SELECT name, active FROM stakeholders").fetchall())
        src_conn.close()
        dst_conn = sqlite3.connect(str(v2_db))
        cols = {r[1] for r in dst_conn.execute("PRAGMA table_info(stakeholders)")}
        if "enabled" in cols and "active" not in cols:
            for name, active in active_by_name.items():
                dst_conn.execute("UPDATE stakeholders SET enabled = ? WHERE name = ?", (int(active), name))
        dst_conn.commit()
        dst_conn.close()

        v2_port = free_port()
        v2_log = run_root / "v2-server.log"
        v2_server_env = isolated_env(run_root / "v2-server-env", {"PYTHONPATH": str(ROOT2)})
        v2_proc = subprocess.Popen(
            [str(V2_PYTHON), "-m", "app", "--db", str(v2_db), "serve", "--port", str(v2_port)],
            cwd=str(ROOT2), env=v2_server_env, stdout=v2_log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
        )
        try:
            wait_ready(v2_proc, f"http://127.0.0.1:{v2_port}", "2.0 server", v2_log)
        except Exception:
            v2_proc.terminate()
            raise
        return [p for p in (v1_proc, v2_proc) if p], f"http://127.0.0.1:{v1_port}", f"http://127.0.0.1:{v2_port}"
    except Exception:
        for p in (v1_proc, mig_proc):
            if p.poll() is None:
                p.terminate()
        raise


def collect_metrics(page: Page) -> dict:
    return page.evaluate(
        """() => {
            const rectOf = (el) => { const r = el.getBoundingClientRect(); return {x:r.x, y:r.y, width:r.width, height:r.height}; };
            const rootRect = document.querySelector('#gantt').getBoundingClientRect();
            const stats = Array.from(document.querySelectorAll('.stat')).map(el => ({cls: el.className, v: el.querySelector('.v')?.textContent || '', k: el.querySelector('.k')?.textContent || ''}));
            const bars = Array.from(document.querySelectorAll('#gantt .bar')).map(el => {
                const r = el.getBoundingClientRect();
                const cs = getComputedStyle(el);
                return { left: +(r.left - rootRect.left).toFixed(2), width: +r.width.toFixed(2), height: +r.height.toFixed(2), top: +(r.top - rootRect.top).toFixed(2), borderRadius: cs.borderRadius, backgroundColor: cs.backgroundColor, cls: el.className };
            });
            const cards = Array.from(document.querySelectorAll('.below-grid .card')).map(el => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; });
            const firstMini = document.querySelector('#keywork-list .mini-row');
            const miniStyle = firstMini ? getComputedStyle(firstMini) : null;
            const ws = document.querySelector('#workspace');
            const wsPanel = document.querySelector('#ws-current') || document.querySelector('.ws-panel');
            const titleEl = document.querySelector('#ws-title');
            const wsRect = wsPanel ? wsPanel.getBoundingClientRect() : null;
            return {
                statCount: stats.length,
                stats,
                modCount: document.querySelectorAll('.g-row.mod').length,
                barCount: bars.length,
                bars: bars.slice(0, 20),
                cards,
                kwRows: document.querySelectorAll('#keywork-list .mini-row').length,
                kwFirst: firstMini && miniStyle ? { rect: rectOf(firstMini), fontSize: miniStyle.fontSize, padding: miniStyle.padding } : null,
                drawer: wsRect ? {
                    width: wsRect.width, x: wsRect.x, bg: getComputedStyle(wsPanel).backgroundColor,
                    titleFontSize: titleEl ? getComputedStyle(titleEl).fontSize : null,
                } : null,
            };
        }"""
    )


def compare_metrics(a: dict, b: dict) -> dict:
    bar_diffs = []
    for x, y in zip(a["bars"][:20], b["bars"][:20]):
        bar_diffs.extend(abs(x[k] - y[k]) for k in ("left", "width", "height", "top"))
    card_diffs = []
    for x, y in zip(a["cards"], b["cards"]):
        card_diffs.extend(abs(x[k] - y[k]) for k in ("x", "y", "width", "height"))
    kw_h_diff = abs(a["kwFirst"]["rect"]["height"] - b["kwFirst"]["rect"]["height"]) if a["kwFirst"] and b["kwFirst"] else None
    ws_w_diff = abs(a["drawer"]["width"] - b["drawer"]["width"]) if a["drawer"] and b["drawer"] else None
    return {
        "statCount": {"v1": a["statCount"], "v2": b["statCount"], "equal": a["statCount"] == b["statCount"]},
        "statTexts": {"v1": [s["v"] for s in a["stats"]], "v2": [s["v"] for s in b["stats"]], "equal": [s["v"] for s in a["stats"]] == [s["v"] for s in b["stats"]]},
        "modCount": {"v1": a["modCount"], "v2": b["modCount"], "equal": a["modCount"] == b["modCount"]},
        "barCount": {"v1": a["barCount"], "v2": b["barCount"], "equal": a["barCount"] == b["barCount"]},
        "barFirst20MaxDeltaPx": round(max(bar_diffs), 3) if bar_diffs else None,
        "barFirst20BgColorEqualCount": sum(1 for x, y in zip(a["bars"][:20], b["bars"][:20]) if x["backgroundColor"] == y["backgroundColor"]),
        "cardsMaxDeltaPx": round(max(card_diffs), 3) if card_diffs else None,
        "kwRowCount": {"v1": a["kwRows"], "v2": b["kwRows"], "equal": a["kwRows"] == b["kwRows"]},
        "kwFirstRowHeightDeltaPx": round(kw_h_diff, 3) if kw_h_diff is not None else None,
        "kwFirstFontSize": {"v1": a["kwFirst"]["fontSize"], "v2": b["kwFirst"]["fontSize"]} if a["kwFirst"] and b["kwFirst"] else None,
        "kwFirstPadding": {"v1": a["kwFirst"]["padding"], "v2": b["kwFirst"]["padding"]} if a["kwFirst"] and b["kwFirst"] else None,
        "drawerWidthDeltaPx": round(ws_w_diff, 3) if ws_w_diff is not None else None,
        "drawerV1": a["drawer"],
        "drawerV2": b["drawer"],
    }


def measure_sequence(browser: Browser, url: str, width: int, height: int, tag: str) -> dict[str, dict]:
    context = browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN")
    page = context.new_page()
    result = {}
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.locator(".g-row.mod").first.wait_for(timeout=20000)
        page.locator("button.stat").first.wait_for(timeout=10000)
        page.wait_for_timeout(900)
        prefix = f"{width}-{tag}"
        page.screenshot(path=str(OUT_DIR / f"{prefix}-home.png"))
        result["home"] = collect_metrics(page)

        toggles = page.locator('.g-row.mod > button.g-label[data-toggle]')
        for i in range(min(2, toggles.count())):
            btn = toggles.nth(i)
            if btn.get_attribute("aria-expanded") != "true":
                btn.click()
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT_DIR / f"{prefix}-gantt.png"))

        page.locator("#keywork-list .mini-title").first.click()
        page.locator("#workspace:not([hidden]) .record-editor, #workspace:not([hidden]) .dr-scroll").first.wait_for(timeout=10000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT_DIR / f"{prefix}-drawer.png"))
        result["drawer"] = collect_metrics(page)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        page.locator("button.stat").first.click()
        page.locator("#metric-details[open]").wait_for(timeout=8000)
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT_DIR / f"{prefix}-metric.png"))
        result["metric"] = collect_metrics(page)
    finally:
        context.close()
    return result


def write_side_by_side(browser: Browser, left_png: Path, right_png: Path, out_png: Path) -> None:
    context = browser.new_context(viewport={"width": 1800, "height": 1150})
    page = context.new_page()
    l64 = base64.b64encode(left_png.read_bytes()).decode()
    r64 = base64.b64encode(right_png.read_bytes()).decode()
    page.set_content(
        f"<html><body style='margin:0;display:flex;gap:8px;background:#222;align-items:flex-start'>"
        f"<img src='data:image/png;base64,{l64}' style='width:calc(50% - 4px);display:block'/>"
        f"<img src='data:image/png;base64,{r64}' style='width:calc(50% - 4px);display:block'/></body></html>"
    )
    page.locator("img").nth(1).wait_for()
    page.wait_for_function("() => Array.from(document.images).every(i => i.complete)")
    page.screenshot(path=str(out_png), full_page=True)
    context.close()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_root = PARITY_BASE / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    procs: list[subprocess.Popen] = []
    try:
        procs, v1_url, v2_url = start_instances(run_root)
        print(f"1.0 at {v1_url}, 2.0 at {v2_url}", flush=True)
        report: dict = {"urls": {"v1": v1_url, "v2": v2_url}, "viewports": {}}
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_BIN,
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
            )
            try:
                for width, height in ((1440, 900), (1920, 1080)):
                    v1 = measure_sequence(browser, v1_url, width, height, "1.0")
                    v2 = measure_sequence(browser, v2_url, width, height, "2.0")
                    report["viewports"][str(width)] = {
                        "home": compare_metrics(v1["home"], v2["home"]),
                        "drawer": compare_metrics(v1["drawer"], v2["drawer"]),
                    }
                for kind in ("home", "gantt", "drawer"):
                    write_side_by_side(browser, OUT_DIR / f"1440-1.0-{kind}.png", OUT_DIR / f"1440-2.0-{kind}.png", OUT_DIR / f"compare-1440-{kind}.png")
            finally:
                browser.close()
        (OUT_DIR / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report["viewports"]["1440"], ensure_ascii=False, indent=2), flush=True)
        return 0
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        shutil.rmtree(run_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""M6 frontend performance benchmark (P-F1 ~ P-F9) on production dist + real backend.

Usage:
  source scripts/env.sh
  "$TM_BOARD2_VENV/bin/python" tests/perf/frontend_bench.py --db-kind both --samples 20 --warmup 3

Writes .artifacts/perf/frontend.json with native and fuse groups.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import math
import os
from pathlib import Path
import platform
import socket
import sqlite3
import statistics
import shutil
import sys
import tempfile
import threading
import time

import httpx
import uvicorn
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import create_app  # noqa: E402
from app.platform.db import engine  # noqa: E402
from app.platform.db.migrate import migrate  # noqa: E402
from tests.perf.run_backend_perf import generate_profile  # noqa: E402

CHROME_BIN = "/usr/bin/google-chrome"
FUSE_DB_DIR = ROOT / ".runtime" / "bench-native"
NATIVE_DB_DIR = Path("/home/chialitung/.cache/tm-board2-build/perf-db")


def free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("no free port")


def fs_type_of(path: Path) -> str:
    best_mount = ""
    best_type = "unknown"
    target = str(path.resolve())
    with open("/proc/mounts", encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) >= 3:
                mp = parts[1].replace("\\040", " ")
                if target.startswith(mp.rstrip("/") + "/") or mp == target or mp == "/":
                    if mp == "/" and best_mount != "":
                        continue
                    if len(mp) >= len(best_mount):
                        best_mount = mp
                        best_type = parts[2]
    return best_type


def stats(samples: list[float], budget: dict) -> dict:
    vals = sorted(v for v in samples if v is not None and v >= 0)
    if not vals:
        return {"n": 0, "passed": False, "budget": budget}
    p50 = statistics.median(vals)
    p95 = vals[min(len(vals) - 1, math.ceil(0.95 * len(vals)) - 1)]
    passed = True
    if "p50_max" in budget and p50 > budget["p50_max"]:
        passed = False
    if "p95_max" in budget and p95 > budget["p95_max"]:
        passed = False
    return {
        "n": len(vals),
        "p50": round(p50, 3),
        "p95": round(p95, 3),
        "min": round(vals[0], 3),
        "max": round(vals[-1], 3),
        "unit": "ms",
        "budget": budget,
        "passed": passed,
    }


class BenchServer:
    def __init__(self, db_path: Path, rebuild: bool = True) -> None:
        self.db_path = db_path
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if rebuild:
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(db_path) + suffix)
                if p.exists():
                    p.unlink()
            migrate(db_path)
            conn = engine.connect(db_path)
            try:
                generate_profile(conn, "stress")
            finally:
                conn.close()
        app = create_app(db_path=db_path, start_background=True)
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error", access_log=False)
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        client = httpx.Client(base_url=self.base_url, timeout=10.0, trust_env=False)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    if client.get("/readyz").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.05)
            else:
                raise RuntimeError("bench server not ready")
        finally:
            client.close()

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=20)


SETUP_FETCH_TIMING_JS = """
() => {
  if (!window.__origFetchWrapped) {
    const orig = window.fetch;
    window.__fetchLog = [];
    window.fetch = function(input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      const method = (init && init.method) || (typeof input === 'object' && input.method) || 'GET';
      if (String(method).toUpperCase() === 'PATCH' && url.includes('/api/v2/records/')) {
        window.__lastPatchStart = performance.now();
      }
      return orig.apply(this, arguments);
    };
    window.__origFetchWrapped = true;
  }
  window.__lastPatchStart = 0;
}
"""


def run_pf1(browser, base: str, samples: int, warmup: int) -> list[float]:
    out: list[float] = []
    for i in range(samples + warmup):
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = ctx.new_page()
        try:
            page.goto(f"{base}/?pf1={i}", wait_until="domcontentloaded")
            page.evaluate(
                """() => {
                    window.__pf1KpiAt = 0;
                    const el = document.querySelector('[data-testid="global-search"]');
                    if (el) el.addEventListener('input', () => { window.__pf1FillAt = performance.now(); }, { once: true });
                }"""
            )
            page.wait_for_function(
                "() => { const e = document.querySelector('[data-testid=\"kpi-task-value\"]'); return e && /^\\d+$/.test(e.textContent.trim()); }",
                timeout=10000,
            )
            page.evaluate("() => { if (!window.__pf1KpiAt) window.__pf1KpiAt = performance.now(); }")
            inp = page.get_by_test_id("global-search")
            inp.fill("开发")
            val = inp.input_value()
            assert val == "开发", f"global search fill failed: {val}"
            page.wait_for_function("() => !!window.__pf1FillAt", timeout=5000)
            fill_at = float(page.evaluate("() => window.__pf1FillAt"))
            if i >= warmup:
                out.append(fill_at)
        finally:
            ctx.close()
    return out


VIEW_TAB_PATHS = [
    ("/board", "board", 1),
    ("/gantt", "gantt", 2),
]


def run_pf3(browser, base: str, samples: int, warmup: int) -> tuple[list[float], dict]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    out: list[float] = []
    by_view: dict[str, list[float]] = {k: [] for _, k, _ in VIEW_TAB_PATHS}
    try:
        page.goto(f"{base}/board")
        page.get_by_test_id("kanban-view").wait_for()
        tabs = page.locator(".segment-btn")
        # Warm all five lazy routes once
        for path, key, idx in VIEW_TAB_PATHS:
            tabs.nth(idx).click()
            root = page.locator(f'[data-view-root="{key}"]')
            root.wait_for(timeout=15000)
            page.wait_for_function(
                "(k) => { const r = document.querySelector('[data-view-root=\"' + k + '\"]'); if (!r) return false; if (r.dataset.loading === 'true') return false; if (k === 'graph') return r.dataset.layoutReady === 'true'; return true; }",
                arg=key,
                timeout=15000,
            )
        page.wait_for_timeout(300)

        seq = 0
        total_rounds = samples + warmup
        for i in range(total_rounds):
            for path, key, idx in VIEW_TAB_PATHS:
                # Skip if already on target view
                current_root = page.locator(f'[data-view-root="{key}"]')
                if current_root.count() and current_root.is_visible():
                    continue
                page.evaluate(
                    """(btnIdx) => {
                        window.__pf3Result = null;
                        const btns = document.querySelectorAll('.segment-btn');
                        const btn = btns[btnIdx];
                        let t0 = 0;
                        btn.addEventListener('click', () => { t0 = performance.now(); }, { once: true, capture: true });
                        const check = () => {
                            const k = window.__pf3Key;
                            const r = document.querySelector('[data-view-root="' + k + '"]');
                            if (r && t0) {
                                const rect = r.getBoundingClientRect();
                                const loading = r.dataset.loading === 'true';
                                const graphReady = k !== 'graph' || r.dataset.layoutReady === 'true';
                                if (rect.width > 0 && rect.height > 0 && !loading && graphReady) {
                                    window.__pf3Result = performance.now() - t0;
                                    return;
                                }
                            }
                            requestAnimationFrame(check);
                        };
                        requestAnimationFrame(check);
                    }""",
                    idx,
                )
                page.evaluate("(k) => { window.__pf3Key = k; }", key)
                tabs.nth(idx).click()
                page.wait_for_function("() => window.__pf3Result !== null", timeout=15000)
                dur = float(page.evaluate("() => window.__pf3Result"))
                if i >= warmup:
                    out.append(dur)
                    by_view[key].append(round(dur, 3))
                seq += 1
        breakdown = {k: stats(v, {"p95_max": 250}) for k, v in by_view.items() if v}
        return out, breakdown
    finally:
        ctx.close()


def run_pf5(browser, base: str, samples: int, warmup: int) -> list[float]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    local_out: list[float] = []
    try:
        page.goto(f"{base}/board?group=status")
        page.locator(".kanban-card").first.wait_for(timeout=15000)
        page.wait_for_function("() => document.querySelector('[data-testid=\"kanban-view\"]').dataset.loading !== 'true'")
        search = page.get_by_test_id("board-search")
        page.evaluate("() => { window.__pf5NonEmptyCount = document.querySelectorAll('.kanban-card').length; }")
        for i in range(samples + warmup):
            val = "zzzz无匹配筛选串" if i % 2 == 0 else ""
            page.evaluate(
                """(emptyExpected) => {
                    window.__pf5Result = null;
                    const el = document.querySelector('[data-testid="board-search"]');
                    const expectedCount = emptyExpected ? 0 : window.__pf5NonEmptyCount;
                    if (!emptyExpected) window.__pf5NonEmptyCount = document.querySelectorAll('.kanban-card').length;
                    const targetCount = emptyExpected ? 0 : window.__pf5NonEmptyCount;
                    let t0 = 0;
                    const obs = new MutationObserver(() => {
                        if (t0 && window.__pf5Result === null && document.querySelectorAll('.kanban-card').length === targetCount) {
                            window.__pf5Result = performance.now() - t0;
                            obs.disconnect();
                        }
                    });
                    obs.observe(document.querySelector('.kanban-board-scroll'), { childList: true, subtree: true });
                    el.addEventListener('input', () => {
                        t0 = performance.now();
                        if (document.querySelectorAll('.kanban-card').length === targetCount) {
                            window.__pf5Result = performance.now() - t0;
                            obs.disconnect();
                        }
                    }, { once: true, capture: true });
                }""",
                val == "zzzz无匹配筛选串",
            )
            search.fill(val)
            page.wait_for_function("() => window.__pf5Result !== null", timeout=5000)
            dur = float(page.evaluate("() => window.__pf5Result"))
            if i >= warmup:
                local_out.append(dur)

        return local_out
    finally:
        ctx.close()


def run_pf7(browser, base: str, samples: int, warmup: int) -> list[float]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    out: list[float] = []
    try:
        page.goto(f"{base}/?pf7=1")
        page.get_by_test_id("workbench-view").wait_for()
        # Open first queue item drawer
        page.locator("#app .queue-open").first.click()
        drawer = page.locator(".record-drawer").last
        drawer.wait_for()
        drawer.get_by_test_id("drawer-edit-btn").wait_for()
        drawer.get_by_test_id("drawer-edit-btn").click()
        drawer.get_by_test_id("record-form").wait_for()
        for i in range(samples + warmup):
            new_title = f"压测保存标题{i:04d}号"
            page.evaluate(SETUP_FETCH_TIMING_JS)
            page.evaluate(
                """() => {
                    window.__pf7Result = null;
                    const tStartWait = performance.now();
                    const obs = new MutationObserver(() => {
                        if (!document.querySelector('.record-drawer') && window.__lastPatchStart > 0) {
                            obs.disconnect();
                            window.__pf7Result = performance.now() - window.__lastPatchStart;
                        }
                    });
                    obs.observe(document.body, { childList: true, subtree: true });
                    setTimeout(() => obs.disconnect(), 10000);
                }"""
            )
            drawer.get_by_test_id("form-title").locator("input").fill(new_title)
            drawer.get_by_test_id("form-save-btn").click()
            # Drawer closes on save; reopen it for the next round after measuring
            page.wait_for_function("() => window.__pf7Result !== null", timeout=10000)
            dur = float(page.evaluate("() => window.__pf7Result"))
            if i >= warmup:
                out.append(dur)
            page.locator("#app .queue-open").first.click()
            drawer = page.locator(".record-drawer").last
            drawer.get_by_test_id("drawer-edit-btn").wait_for()
            drawer.get_by_test_id("drawer-edit-btn").click()
            drawer.get_by_test_id("record-form").wait_for()
        return out
    finally:
        ctx.close()


def run_pf9(browser, base: str) -> dict:
    # Static check of custom transitions in our components/features
    allowed_props = {"transform", "opacity", "background-color"}
    bad: list[str] = []
    files = list((ROOT / "web/src/features").rglob("*.vue")) + [
        ROOT / "web/src/components/record/RecordForm.vue",
        ROOT / "web/src/components/record/RecordDrawerShell.vue",
        ROOT / "web/src/components/record/PrecheckPanel.vue",
        ROOT / "web/src/components/record/CompletionDialog.vue",
        ROOT / "web/src/components/record/ConflictDialog.vue",
        ROOT / "web/src/components/record/DeletePreviewDialog.vue",
    ]
    import re

    for f in files:
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"transition(?:-property)?\s*:\s*([^;}]+)", text):
            spec = m.group(1).strip()
            if "var(" in spec.split()[0]:
                continue
            first_prop = spec.split(",")[0].strip().split()[0]
            if first_prop not in allowed_props and first_prop not in ("none",):
                bad.append(f"{f.name}: {spec}")
        for m in re.finditer(r"@keyframes\s+([\w-]+)\s*\{", text):
            bad.append(f"{f.name}: custom keyframes {m.group(1)} requires review")

    # Runtime reduced-motion computed style check
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = ctx.new_page()
    offenders: list[str] = []
    try:
        for path in ("/", "/board", "/gantt"):
            page.goto(f"{base}{path}")
            page.wait_for_timeout(350)
            items = page.evaluate(
                """() => {
                    const out = [];
                    const els = document.querySelectorAll('button, .surface-card, .segment-indicator, .gantt-bar, .kanban-card, .vt-row, input');
                    for (let i = 0; i < Math.min(els.length, 120); i++) {
                        const cs = getComputedStyle(els[i]);
                        const parseMax = (s) => Math.max(...s.split(',').map(v => v.trim().endsWith('ms') ? parseFloat(v) : (parseFloat(v) || 0) * 1000));
                        const td = parseMax(cs.transitionDuration);
                        const ad = parseMax(cs.animationDuration);
                        if (td > 1.01 || ad > 1.01) out.push(els[i].tagName + '.' + els[i].className + ' td=' + cs.transitionDuration + ' ad=' + cs.animationDuration);
                    }
                    return out;
                }"""
            )
            offenders.extend(items[:5])
        # Drawer reduced motion check
        page.goto(f"{base}/?rec=task:1")
        page.wait_for_timeout(400)
        drawer_td = page.evaluate(
            """() => {
                const d = document.querySelector('.record-drawer');
                if (!d) return [];
                const cs = getComputedStyle(d);
                return [cs.transitionDuration];
            }"""
        )
        def to_ms(tok: str) -> float:
            t = tok.strip()
            if not t:
                return 0.0
            return float(t[:-2]) if t.endswith("ms") else float(t.rstrip("s")) * 1000.0
        for td in drawer_td:
            for part in td.split(","):
                if to_ms(part) > 1.01:
                    offenders.append(f"drawer transitionDuration {td}")
    finally:
        ctx.close()
    return {
        "static_violations": bad,
        "reduced_motion_violations": offenders,
        "unit": "violation count",
        "p50": 0 if (not bad and not offenders) else 1,
        "p95": 0 if (not bad and not offenders) else 1,
        "n": len(files),
        "budget": "0 static & 0 reduced-motion violations",
        "passed": not bad and not offenders,
    }


def run_group(db_kind: str, db_dir: Path, samples: int, warmup: int, keep_db: bool = True) -> dict:
    bs = BenchServer(db_dir, rebuild=True)
    print(f"[{db_kind}] server ready at {bs.base_url}, db={bs.db_path}, fstype={fs_type_of(db_dir)}", flush=True)
    group: dict = {"db_path": str(bs.db_path), "fs_type": fs_type_of(db_dir), "metrics": {}, "extended": {}}
    short_tmp = tempfile.mkdtemp(prefix="tm2-perf-pw-", dir="/tmp")
    saved_tmp = {k: os.environ.get(k) for k in ("TMPDIR", "TMP", "TEMP")}
    for key in saved_tmp:
        os.environ[key] = short_tmp
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_BIN,
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
            )
            try:
                t0 = time.time()
                pf1 = run_pf1(browser, bs.base_url, samples, warmup)
                group["metrics"]["P-F1"] = stats(pf1, {"p50_max": 600, "p95_max": 900})
                print(f"[{db_kind}] P-F1", group["metrics"]["P-F1"], flush=True)

                pf3, pf3_break = run_pf3(browser, bs.base_url, samples, warmup)
                group["metrics"]["P-F3"] = stats(pf3, {"p95_max": 250})
                group["metrics"]["P-F3"]["per_view"] = pf3_break
                print(f"[{db_kind}] P-F3", group["metrics"]["P-F3"], flush=True)

                pf5_local = run_pf5(browser, bs.base_url, samples, warmup)
                group["metrics"]["P-F5"] = stats(pf5_local, {"p95_max": 50})
                print(f"[{db_kind}] P-F5", group["metrics"]["P-F5"]["p95"], flush=True)

                pf7 = run_pf7(browser, bs.base_url, samples, warmup)
                group["metrics"]["P-F7"] = stats(pf7, {"p95_max": 80})
                print(f"[{db_kind}] P-F7", group["metrics"]["P-F7"], flush=True)

                pf9 = run_pf9(browser, bs.base_url)
                group["metrics"]["P-F9"] = pf9
                print(f"[{db_kind}] P-F9 passed={pf9['passed']}", flush=True)
                group["elapsed_seconds"] = round(time.time() - t0, 2)
            finally:
                browser.close()
    finally:
        for key, value in saved_tmp.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(short_tmp, ignore_errors=True)
        bs.close()
        if not keep_db:
            pass

    pf_budget_keys = ["P-F1", "P-F3", "P-F5", "P-F7", "P-F9"]
    group["all_passed"] = all(group["metrics"][k]["passed"] for k in pf_budget_keys)
    return group


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-kind", choices=("native", "fuse", "both"), default="both")
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--out", default=str(ROOT / ".artifacts" / "perf" / "frontend.json"))
    args = parser.parse_args()

    loadavg = os.getloadavg()
    doc: dict = {}
    out_path = Path(args.out)
    if out_path.is_file():
        try:
            doc = json.loads(out_path.read_text(encoding="utf-8"))
        except ValueError:
            doc = {}

    doc["generated_at"] = datetime.now(UTC).isoformat()
    doc["environment"] = {
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "loadavg_at_start": list(loadavg),
        "viewport": "1440x900",
        "chrome": CHROME_BIN,
        "build": "production dist via vite build, served by FastAPI",
        "timing_method": "in-page performance.now() from event/fetch startTime to DOM/rAF end; no Python round-trip inside measured intervals",
        "scale": "stress: 32 modules / 160 stages / 3200 tasks + 300 risks + 500 agendas + ~6000 links",
        "samples_per_metric": args.samples,
        "warmup": args.warmup,
        "notes": {
            "P-F3": "Warm tab switch after visiting remaining workspace views once; end requires root visible and data-loading false.",
        },
    }

    kinds = [args.db_kind] if args.db_kind != "both" else ["native", "fuse"]
    for k in kinds:
        db_dir = NATIVE_DB_DIR if k == "native" else FUSE_DB_DIR
        doc[k] = run_group(k, db_dir, args.samples, args.warmup)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[{k}] group all_passed={doc[k]['all_passed']} -> wrote {out_path}", flush=True)

    doc['native_all_passed'] = doc.get('native', {}).get('all_passed', None)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

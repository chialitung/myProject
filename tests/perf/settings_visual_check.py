#!/usr/bin/env python3
"""Capture 2.0 settings tabs on an isolated temp server and check layout invariants."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import Browser, Page, sync_playwright

os.environ["TMPDIR"] = "/tmp"
os.environ["TMP"] = "/tmp"
os.environ["TEMP"] = "/tmp"

ROOT2 = Path(__file__).resolve().parents[2]
V2_VENV = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv"))
V2_PYTHON = V2_VENV / "bin" / "python"
CHROME_BIN = "/usr/bin/google-chrome"
OUT_DIR = ROOT2 / ".artifacts" / "ui" / "settings-v1-fixed"
DESKTOP_TABS = (
    "appearance",
    "ai",
    "smtp",
    "reminders",
    "stakeholders",
    "data",
    "knowledge",
    "diagnostics",
)
MOBILE_TABS = ("appearance", "ai", "smtp")


def free_port() -> int:
    for _ in range(40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("未能分配空闲端口")


def server_env(run_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("TM_") or key in ("DEEPSEEK_API_KEY", "TMP", "TEMP", "TMPDIR"):
            env.pop(key, None)
    for sub in ("state", "config", "cache", "tmp"):
        (run_root / sub).mkdir(parents=True, exist_ok=True, mode=0o700)
    env.update(
        {
            "PYTHONPATH": str(ROOT2),
            "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_STATE_HOME": str(run_root / "state"),
            "XDG_CONFIG_HOME": str(run_root / "config"),
            "XDG_CACHE_HOME": str(run_root / "cache"),
            "TMPDIR": str(run_root / "tmp"),
            "TMP": str(run_root / "tmp"),
            "TEMP": str(run_root / "tmp"),
            "PATH": f"{V2_PYTHON.parent}:/usr/local/bin:/usr/bin:/bin",
        }
    )
    return env


def wait_ready(proc: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = (
                log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                if log_path.exists()
                else ""
            )
            raise RuntimeError(f"2.0 临时服务提前退出 code={proc.returncode}\n{tail}")
        try:
            with urllib.request.urlopen(f"{base_url}/readyz", timeout=2) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:] if log_path.exists() else ""
    raise RuntimeError(f"2.0 临时服务 60 秒内未就绪\n{tail}")


def inspect_tab(page: Page, tab: str, width: int) -> dict:
    page.wait_for_timeout(450)
    metrics = page.evaluate(
        """(expectedTab) => {
            const visible = (el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden';
            };
            const labelSpans = Array.from(document.querySelectorAll('.settings-v1 .field-label > span, .settings-v1 .kb-label > span'))
                .filter(visible)
                .map((el) => {
                    const cs = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return { text: el.textContent, height: r.height, lineHeight: parseFloat(cs.lineHeight) || 20 };
                });
            const inputs = Array.from(document.querySelectorAll('.settings-v1 main input, .settings-v1 main select, .settings-v1 main textarea'))
                .filter((el) => visible(el) && !['checkbox', 'radio', 'file', 'hidden'].includes(el.type))
                .map((el) => {
                    const cs = getComputedStyle(el);
                    return { bg: cs.backgroundColor, height: el.getBoundingClientRect().height };
                });
            const actions = Array.from(document.querySelectorAll('.settings-v1 .form-actions'))
                .filter(visible)
                .map((el) => ({ justify: getComputedStyle(el).justifyContent }));
            const bodyText = document.querySelector('.settings-v1')?.innerText || '';
            return {
                activeTab: document.querySelector('.settings-v1 main')?.getAttribute('data-active-tab'),
                bodyClass: document.body.className,
                hasOldShell: Boolean(document.querySelector('.app-shell, .side-nav, [data-testid="view-tabs"]')),
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                wrappedLabels: labelSpans.filter((x) => x.height > x.lineHeight * 1.5).map((x) => x.text),
                nonWhiteInputs: inputs.filter((x) => x.bg !== 'rgb(255, 255, 255)').length,
                inputHeights: [...new Set(inputs.map((x) => Math.round(x.height * 10) / 10))],
                actionJustify: actions.map((x) => x.justify),
                rightAlignedActions: actions.filter((x) => !['flex-start', 'start', 'flow-start'].includes(x.justify)).length,
                hasRawFieldLabels: bodyText.includes('base_url') || bodyText.includes('allowed_hosts'),
                expectedTab,
            };
        }"""
    )
    problems: list[str] = []
    if metrics["activeTab"] != tab:
        problems.append(f"activeTab={metrics['activeTab']} != {tab}")
    if "v1-home-page" in metrics["bodyClass"]:
        problems.append("非首页仍带 v1-home-page")
    if metrics["scrollWidth"] > metrics["innerWidth"]:
        problems.append(
            f"横向溢出 scrollWidth={metrics['scrollWidth']} innerWidth={metrics['innerWidth']}"
        )
    if metrics["wrappedLabels"]:
        problems.append(f"标签换行: {metrics['wrappedLabels']}")
    if metrics["nonWhiteInputs"]:
        problems.append(f"非白底输入框数量: {metrics['nonWhiteInputs']}")
    if metrics["rightAlignedActions"]:
        problems.append(f"非左对齐 form-actions 数量: {metrics['rightAlignedActions']}")
    if metrics["hasRawFieldLabels"]:
        problems.append("页面含 base_url/allowed_hosts 裸字段名")
    if width < 860:
        nav_box = page.locator("#settings-nav").bounding_box()
        if nav_box and nav_box["width"] > width:
            problems.append(f"移动菜单超宽: {nav_box['width']}")
    metrics["problems"] = problems
    return metrics


def run_checks(
    browser: Browser, base_url: str, console_errors: list[str], page_errors: list[str]
) -> dict:
    results: dict[str, dict] = {}
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = context.new_page()
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    try:
        for tab in DESKTOP_TABS:
            page.goto(f"{base_url}/settings?tab={tab}", wait_until="domcontentloaded")
            page.locator(f'[data-testid="settings-tab-{tab}"]').wait_for(timeout=15000)
            page.locator(".settings-v1 main").wait_for(timeout=15000)
            results[f"{tab}-1440"] = inspect_tab(page, tab, 1440)
            page.screenshot(path=str(OUT_DIR / f"{tab}-1440.png"), full_page=False)
    finally:
        context.close()

    mobile_context = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN")
    mobile_page = mobile_context.new_page()
    mobile_page.on(
        "console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None
    )
    mobile_page.on("pageerror", lambda err: page_errors.append(str(err)))
    try:
        for tab in MOBILE_TABS:
            mobile_page.goto(f"{base_url}/settings?tab={tab}", wait_until="domcontentloaded")
            mobile_page.locator(f'[data-testid="settings-tab-{tab}"]').wait_for(timeout=15000)
            mobile_page.locator(".settings-v1 main").wait_for(timeout=15000)
            results[f"{tab}-390"] = inspect_tab(mobile_page, tab, 390)
            mobile_page.screenshot(path=str(OUT_DIR / f"{tab}-390.png"), full_page=False)
    finally:
        mobile_context.close()
    return results


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_root = Path("/tmp") / f"tm2-settings-ui-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    run_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(run_root, 0o700)
    db_path = run_root / "board.sqlite3"
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = run_root / "server.log"
    proc: subprocess.Popen | None = None
    console_errors: list[str] = []
    page_errors: list[str] = []
    results: dict[str, dict] = {}
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                [str(V2_PYTHON), "-B", "-m", "app", "--db", str(db_path), "serve", "--port", str(port)],
                cwd=str(ROOT2),
                env=server_env(run_root),
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            wait_ready(proc, base_url, log_path)
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=CHROME_BIN,
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
                )
                try:
                    results = run_checks(browser, base_url, console_errors, page_errors)
                finally:
                    browser.close()
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        shutil.rmtree(run_root, ignore_errors=True)

    failures = {name: data["problems"] for name, data in results.items() if data.get("problems")}
    report = {
        "base_url_port": port,
        "screenshots": sorted(str(p.name) for p in OUT_DIR.glob("*.png")),
        "console_errors": console_errors,
        "page_errors": page_errors,
        "failures": failures,
        "metrics": results,
    }
    (OUT_DIR / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "shots": len(results),
                "console_errors": console_errors,
                "page_errors": page_errors,
                "failures": failures,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if (failures or console_errors or page_errors or len(results) != 11) else 0


if __name__ == "__main__":
    raise SystemExit(main())

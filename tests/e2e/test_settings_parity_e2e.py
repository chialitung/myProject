"""2.0 配置中心完整覆盖 1.0 功能点的端到端验证（独立监督进程 + 临时数据库）。"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect

ROOT = Path(__file__).resolve().parents[2]
AXE_FILE = Path("/home/chialitung/.cache/tm-board2-build/web/node_modules/axe-core/axe.min.js")


def _free_port() -> int:
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("无可用端口")


def _next_weekday_iso(weekday_py: int) -> str:
    d = date.today() + timedelta(days=1)
    while d.weekday() != weekday_py:
        d += timedelta(days=1)
    return d.isoformat()


def _run_axe(page: Page, label: str) -> None:
    page.add_script_tag(path=str(AXE_FILE))
    violations = page.evaluate(
        """async () => {
            const r = await window.axe.run(document, { resultTypes: ['violations'] });
            return r.violations.filter(v => v.impact === 'critical' || v.impact === 'serious')
              .map(v => ({ id: v.id, impact: v.impact, help: v.help,
                           targets: v.nodes.slice(0, 4).map(n => n.target) }));
        }"""
    )
    assert not violations, f"axe critical/serious on {label}: {violations}"


@pytest.fixture
def parity_server(tmp_path):
    base_port = _free_port()
    root_dir = tmp_path
    env = os.environ.copy()
    log_file = open(root_dir / "sup.log", "ab")
    proc = subprocess.Popen(
        [
            sys.executable, "-B", str(ROOT / "start_board2.py"),
            "--python", sys.executable, "--db", str(root_dir / "db/board.sqlite3"),
            "--port", str(base_port), "--runtime-dir", str(root_dir / "runtime"),
            "--lock-file", str(root_dir / "runtime/locks/service.lock"),
            "--log-file", str(root_dir / "runtime/logs/service.log"),
        ],
        cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True,
    )
    base = f"http://127.0.0.1:{base_port}"
    deadline = time.monotonic() + 40
    ready = False
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/readyz", timeout=1) as r:
                if r.status == 200:
                    ready = True
                    break
        except Exception:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    if not ready:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
        proc.wait(timeout=5)
        raise RuntimeError(f"服务未就绪\n{(root_dir / 'sup.log').read_text()[-2000:]}\n{(root_dir / 'runtime/logs/service.log').read_text()[-2000:]}")
    try:
        yield base, root_dir
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=12)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3)
            except Exception:
                pass
        log_file.close()


def test_settings_full_parity_e2e(parity_server, browser) -> None:
    base, root_dir = parity_server
    api = httpx.Client(base_url=base, trust_env=False, timeout=30.0)
    sess = api.get("/api/v2/session").json()["data"]
    csrf = sess["csrf_token"]
    api.headers.update({"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest", "Origin": base})

    mod = api.post("/api/v2/modules", json={"name": "偏好测试模块"}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert mod.status_code in (200, 201), mod.text
    sh = api.post("/api/v2/stakeholders", json={
        "name": "Alex Parity", "role": "测试负责人", "email": "alex.parity@example.com", "note": "对齐测试", "enabled": True,
    }, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert sh.status_code in (201, 200), sh.text
    sh_id = sh.json()["data"]["id"]

    context = browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN", bypass_csp=True)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(base + "/settings")
        expect(page.locator(".settings-content")).to_be_visible()
        expect(page.locator(".settings-nav-link")).to_have_count(12)

        # 1. 邮件模板 CRUD + 用模板建计划
        page.get_by_test_id("settings-tab-templates").click()
        expect(page.get_by_test_id("tpl-item")).to_have_count(3, timeout=10000)
        _run_axe(page, "templates-tab")
        page.get_by_test_id("tpl-new").click()
        page.get_by_test_id("tpl-name").fill("自定义周报提醒模板")
        page.get_by_test_id("tpl-subject").fill("【{{project}}】自定义提醒")
        page.get_by_test_id("tpl-body").fill("日期 {{date}}，共 {{count}} 项：\n{{items}}")
        page.get_by_test_id("tpl-save").click()
        expect(page.get_by_test_id("tpl-item")).to_have_count(4, timeout=10000)
        use_buttons = page.locator('[data-testid^="tpl-use-"]')
        custom_btn = use_buttons.nth(3)
        tpl_tid = (custom_btn.get_attribute("data-testid") or "").removeprefix("tpl-use-")
        custom_btn.click()

        # 2. 提醒计划自选星期、模板变量、按日预览（不发信）与保存
        expect(page.get_by_test_id("reminder-form")).to_be_visible(timeout=10000)
        assert f"template={tpl_tid}" in page.url
        expect(page.get_by_test_id("reminder-subject")).to_have_value("【{{project}}】自定义提醒")
        page.get_by_test_id("reminder-name").fill("周三自定义计划")
        page.get_by_test_id("reminder-kind").select_option("custom")
        target_day = date.fromisoformat(_next_weekday_iso(2)).weekday() + 1
        preview_iso = _next_weekday_iso(2)
        boxes = page.locator('[data-testid^="reminder-day-"]')
        for i in range(boxes.count()):
            b = boxes.nth(i)
            val = int((b.get_attribute("data-testid") or "reminder-day-0").removeprefix("reminder-day-"))
            if val != target_day and b.is_checked():
                b.uncheck()
        page.get_by_test_id(f"reminder-day-{target_day}").check()
        page.get_by_test_id("reminder-scope-mode").select_option("explicit")
        page.get_by_test_id("reminder-recipients").fill("boss@example.com")
        page.get_by_test_id("reminder-preview-date").fill(preview_iso)
        page.get_by_test_id("reminder-preview-btn").click()
        expect(page.get_by_test_id("reminder-preview-panel")).to_be_visible(timeout=10000)
        before_deliveries = api.get("/api/v2/reminders/deliveries").json()["data"]["items"]
        assert before_deliveries == []
        page.get_by_test_id("reminder-save-btn").click()
        expect(page.get_by_test_id("reminder-plan-card")).to_have_count(1, timeout=10000)
        expect(page.get_by_test_id("delivery-panel")).to_be_visible()
        page.get_by_test_id("delivery-status-filter").select_option("sent")
        expect(page.get_by_test_id("delivery-panel")).to_contain_text("共 0 条")
        page.get_by_test_id("delivery-status-filter").select_option("")

        # 3. 周报邮件专用名单、抄送与独立开关
        page.get_by_test_id("settings-tab-weekly-mail").click()
        expect(page.get_by_test_id("weekly-mail-save")).to_be_enabled()
        expect(page.get_by_test_id("weekly-mail-to")).to_be_enabled()
        page.get_by_test_id("weekly-mail-to").fill("boss@example.com")
        page.get_by_test_id("weekly-mail-cc").fill("cc@example.com")
        page.get_by_test_id("weekly-mail-enabled").uncheck()
        page.get_by_test_id("weekly-mail-save").click()
        expect(page.get_by_test_id("weekly-mail-status")).to_have_text("周报邮件配置已保存", timeout=10000)
        wm = api.get("/api/v2/settings/weekly-mail").json()["data"]
        assert wm["enabled"] is False and "cc@example.com" in wm["cc"]
        page.get_by_test_id("weekly-mail-enabled").check()
        page.get_by_test_id("weekly-mail-save").click()

        # 4. 周报背景持久化并进入生成事实
        page.get_by_test_id("settings-tab-report-context").click()
        expect(page.get_by_test_id("report-context-save")).to_be_enabled()
        page.get_by_test_id("report-context-purpose").fill("面向管理层汇报研发进度")
        page.get_by_test_id("report-context-scope").fill("包含三个核心产品交付线")
        page.get_by_test_id("report-context-focus").fill("优先保障按期上线")
        page.get_by_test_id("report-context-save").click()
        expect(page.get_by_test_id("report-context-notice")).not_to_have_text("")
        page.reload()
        expect(page.get_by_test_id("report-context-purpose")).to_have_value("面向管理层汇报研发进度", timeout=10000)
        rc = api.get("/api/v2/settings/report-context").json()["data"]
        assert rc["scope"] == "包含三个核心产品交付线" and rc["focus"] == "优先保障按期上线"
        run = api.post("/api/v2/reports/runs", json={"report_date": date.today().isoformat()}, headers={"Idempotency-Key": uuid.uuid4().hex})
        assert run.status_code in (200, 201), run.text
        run_id = run.json()["data"]["id"]
        detail = api.get(f"/api/v2/reports/runs/{run_id}").json()["data"]
        assert detail["facts"]["report_context"]["purpose"] == "面向管理层汇报研发进度"

        # 5. 看板偏好保存与恢复默认、时区信息
        page.get_by_test_id("settings-tab-appearance").click()
        expect(page.get_by_test_id("pref-save")).to_be_enabled()
        expect(page.get_by_test_id("pref-timezone-info")).to_contain_text("Asia/Shanghai")
        page.get_by_test_id("pref-work-scope").select_option("week")
        page.get_by_test_id("pref-agenda-order").select_option("due")
        page.get_by_test_id("pref-save").click()
        expect(page.get_by_test_id("pref-notice")).to_have_text("看板偏好已保存", timeout=10000)
        bp = api.get("/api/v2/settings/board-preferences").json()["data"]
        assert bp["workScope"] == "week" and bp["agendaOrder"] == "due"

        # 6. 干系人搜索与每周汇报人
        page.get_by_test_id("settings-tab-stakeholders").click()
        page.get_by_test_id("stakeholder-search").fill("alex.parity@")
        expect(page.get_by_test_id(f"stakeholder-set-reporter-{sh_id}")).to_be_visible()
        page.get_by_test_id(f"stakeholder-set-reporter-{sh_id}").click()
        expect(page.get_by_test_id(f"stakeholder-reporter-badge-{sh_id}")).to_have_text("每周汇报人")
        page.get_by_test_id("stakeholder-search").fill("不存在的姓名xyz")
        expect(page.get_by_test_id(f"stakeholder-set-reporter-{sh_id}")).to_have_count(0)
        page.get_by_test_id("stakeholder-search").fill("")

        # 7. 数据库自检与表结构目录（不展示业务数据）
        page.get_by_test_id("settings-tab-database").click()
        page.get_by_test_id("db-admin-run-check").click()
        expect(page.locator('[data-testid="db-admin-check-table"] tbody tr')).to_have_count(8, timeout=15000)
        page.get_by_test_id("db-admin-table-select-records").click()
        expect(page.locator('[data-testid="db-admin-column-table"] tbody tr').first).to_be_visible()
        expect(page.get_by_test_id("db-admin-tab")).not_to_contain_text("偏好测试模块")
        page.get_by_test_id("db-admin-table-search").fill("records")
        expect(page.get_by_test_id("db-admin-table-select-records")).to_be_visible()
        _run_axe(page, "database-tab")

        # 8. 知识库索引与向量控制
        page.get_by_test_id("settings-tab-knowledge").click()
        expect(page.get_by_test_id("kb-index-controls")).to_be_visible(timeout=15000)
        page.get_by_test_id("kb-toggle-vector").click()
        expect(page.get_by_test_id("kb-degradation-reason")).to_contain_text("BM25", timeout=15000)
        page.get_by_test_id("kb-toggle-vector").click()
        expect(page.get_by_test_id("kb-index-controls")).to_contain_text("", timeout=15000)
        page.get_by_test_id("kb-toggle-pause").click()
        expect(page.get_by_test_id("kb-toggle-pause")).to_contain_text("继续构建", timeout=10000)
        page.get_by_test_id("kb-toggle-pause").click()
        expect(page.get_by_test_id("kb-toggle-pause")).to_contain_text("暂停构建", timeout=10000)
        _run_axe(page, "knowledge-controls")

        # 9. AI 用量卡片与清除密钥按钮、运行诊断版本信息
        page.get_by_test_id("settings-tab-ai").click()
        expect(page.get_by_test_id("ai-usage-card")).to_be_visible(timeout=10000)
        expect(page.locator('[data-testid="ai-usage-table"] tbody tr')).to_have_count(14)
        expect(page.get_by_test_id("ai-clear-key")).to_be_visible()
        expect(page.get_by_test_id("ai-model-select")).to_be_visible()
        _run_axe(page, "ai-usage")

        page.get_by_test_id("settings-tab-diagnostics").click()
        expect(page.get_by_test_id("version-info-card")).to_be_visible()
        expect(page.get_by_test_id("current-version")).to_contain_text("2.0.0")

        # 10. 1.0 hash 书签映射
        page.goto(base + "/settings#database")
        expect(page.locator('.settings-content[data-active-tab="database"]')).to_be_visible(timeout=10000)

        assert errors == [], f"pageerror: {errors}"
    finally:
        context.close()

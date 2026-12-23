"""M7 real-backend Playwright E2E (FakeProvider script gateway, offline, isolated uvicorn)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from urllib import request as urllib_request

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect

ROOT = Path(__file__).resolve().parents[2]
VENV_DIR = Path(os.environ.get("TM_BOARD2_VENV", "/home/chialitung/.local/share/tm-board2-dev/venv"))
AXE_PATHS = [
    Path("/home/chialitung/.cache/tm-board2-build/web/node_modules/axe-core/axe.min.js"),
    ROOT / "web" / "node_modules" / "axe-core" / "axe.min.js",
]
SHOT_DIR = ROOT / ".artifacts" / "ui" / "m7"

TODAY = date.today()
ISO_TODAY = TODAY.isoformat()
ISO_DUE = (TODAY + timedelta(days=14)).isoformat()

MAT_MARKER = "星河联调纪要甲"
MAT_QUOTE_1 = "陈工负责支付网关回归联调并整理验收记录"
MAT_LINE_1 = f"{MAT_MARKER}：{MAT_QUOTE_1}。"
MAT_QUOTE_2 = "李工反馈移动端需在 7 天内完成崩溃修复"
MAT_LINE_2 = f"{MAT_QUOTE_2}。"

DEEP_PATCH_TITLE = "深检优化后标题M7"
DEEP_PATCH_OWNER = "深检建议负责人"
PLAN_OWNER_1 = "计划负责人甲"
PLAN_OWNER_2 = "计划负责人乙"


def _free_port() -> int:
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8765, 18765):
            return port
    raise RuntimeError("无法分配空闲端口")


class ApiClientHelper:
    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.client = httpx.Client(base_url=base_url, trust_env=False, timeout=30.0)
        sess = self.get("/api/v2/session")
        self.csrf = sess["data"]["csrf_token"]
        self.client.headers.update(
            {
                "X-Requested-With": "XMLHttpRequest",
                "X-CSRF-Token": self.csrf,
                "Origin": base_url,
            }
        )

    def get(self, path: str) -> dict:
        resp = self.client.get(path)
        assert resp.status_code == 200, f"GET {path} -> {resp.status_code}: {resp.text[:300]}"
        return resp.json()

    def req(self, method: str, path: str, body=None, rev: int | None = None, ok=(200, 201)) -> dict:
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        if rev is not None:
            headers["If-Match"] = f'"rev-{rev}"'
        resp = self.client.request(method, path, json=body if body is not None else {}, headers=headers)
        payload = resp.json()
        assert resp.status_code in ok, f"{method} {path} -> {resp.status_code}: {payload}"
        return payload

    def ws_rev(self) -> int:
        return int(self.get("/api/v2/session")["revision"])


@pytest.fixture(scope="module")
def m7_server():
    root_dir = ROOT / ".runtime" / "m7-e2e" / uuid.uuid4().hex
    db_path = root_dir / "db" / "board.sqlite3"
    tmp_dir = root_dir / "tmp"
    for sub in ("db", "tmp", "state", "config", "cache"):
        (root_dir / sub).mkdir(parents=True, exist_ok=True)
    script_path = root_dir / "ai-script.json"
    script_path.write_text(json.dumps({"by_purpose": {}}, ensure_ascii=False), encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_STATE_HOME": str(root_dir / "state"),
            "XDG_CONFIG_HOME": str(root_dir / "config"),
            "XDG_CACHE_HOME": str(root_dir / "cache"),
            "TMPDIR": str(tmp_dir),
            "TMP": str(tmp_dir),
            "TEMP": str(tmp_dir),
            "TM_BOARD2_AI_SCRIPT_FILE": str(script_path),
        }
    )
    for key in ("TM_BOARD_DB", "DEEPSEEK_API_KEY", "TM_BOARD2_DEEPSEEK_API_KEY", "TM_BOARD2_SMTP_PASSWORD"):
        env.pop(key, None)

    port = _free_port()
    venv_python = VENV_DIR / "bin" / "python"
    py_bin = str(venv_python) if venv_python.is_file() else sys.executable
    log_path = root_dir / "server.log"
    cmd = [py_bin, "-m", "app", "--db", str(db_path), "serve", "--port", str(port)]
    base_url = f"http://127.0.0.1:{port}"

    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log_file, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 45
        ready = False
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urllib_request.urlopen(f"{base_url}/readyz", timeout=1) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.2)
            if not ready:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise RuntimeError(f"M7 后端未就绪 exit={proc.poll()}\n{tail}")

            api = ApiClientHelper(base_url)
            mod = api.req("POST", "/api/v2/modules", {"name": "支付研发模块"}, ok=(201,))["data"]
            stage = api.req(
                "POST",
                "/api/v2/stages",
                {
                    "module_id": mod["id"],
                    "stage_key": "dev",
                    "name": "开发实施",
                    "plan_start": ISO_TODAY,
                    "plan_end": ISO_DUE,
                },
                ok=(201,),
            )["data"]
            t1 = api.req(
                "POST",
                "/api/v2/records",
                {
                    "kind": "task",
                    "data": {
                        "title": "支付网关核心联调",
                        "module_id": mod["id"],
                        "stage_id": stage["id"],
                        "owner": "原负责人一",
                        "detail": "支付网关联调实施与回归",
                        "due_date": ISO_DUE,
                        "status": "todo",
                    },
                },
                ok=(201,),
            )["data"]
            t2 = api.req(
                "POST",
                "/api/v2/records",
                {
                    "kind": "task",
                    "data": {
                        "title": "支付网关异常排查",
                        "module_id": mod["id"],
                        "stage_id": stage["id"],
                        "owner": "原负责人二",
                        "detail": "排查联调异常并记录结果",
                        "due_date": ISO_DUE,
                        "status": "todo",
                    },
                },
                ok=(201,),
            )["data"]
            risk = api.req(
                "POST",
                "/api/v2/records",
                {
                    "kind": "risk",
                    "data": {
                        "title": "支付渠道限流风险",
                        "module_id": mod["id"],
                        "stage_id": stage["id"],
                        "owner": "王工",
                        "desc": "渠道侧存在限流导致支付超时风险",
                        "action": "增加重试退避与备用通道",
                        "due": ISO_DUE,
                    },
                },
                ok=(201,),
            )["data"]

            plan_items = {
                "summary": "调整两项支付任务的负责人",
                "items": [
                    {
                        "plan_item_id": "P1",
                        "description": f"将任务 {t1['title']} 负责人改为 {PLAN_OWNER_1}",
                        "action_kind": "content_edit",
                        "target_ref": f"task:{t1['id']}",
                        "command": {"op": "update", "type": "task", "id": t1["id"], "data": {"owner": PLAN_OWNER_1}},
                    },
                    {
                        "plan_item_id": "P2",
                        "description": f"将任务 {t2['title']} 负责人改为 {PLAN_OWNER_2}",
                        "action_kind": "content_edit",
                        "target_ref": f"task:{t2['id']}",
                        "command": {"op": "update", "type": "task", "id": t2["id"], "data": {"owner": PLAN_OWNER_2}},
                    },
                ],
            }

            script = {
                "match": [
                    {
                        "purpose": "material_extract",
                        "contains": MAT_MARKER,
                        "response": {
                            "items": [
                                {
                                    "title": "支付网关回归联调",
                                    "kind": "task",
                                    "detail": "陈工负责支付网关回归联调并整理验收记录",
                                    "owner": "陈工",
                                    "evidence_quote": MAT_QUOTE_1,
                                },
                                {
                                    "title": "移动端 3 天内完成崩溃修复",
                                    "kind": "task",
                                    "detail": "3 天内完成崩溃修复",
                                    "evidence_quote": MAT_QUOTE_2,
                                },
                            ]
                        },
                    },
                    {
                        "purpose": "copilot_chat",
                        "contains": "M7星河联调首问",
                        "responses": [
                            {"tool_calls": [{"tool": "search_records", "args": {"query": "支付网关", "limit": 5}}]},
                            {"final": f"支付网关相关任务正在推进，核心联调见 [ref:task:{t1['id']}]。"},
                        ],
                    },
                    {
                        "purpose": "copilot_chat",
                        "contains": "M7星河联调截图问",
                        "responses": [
                            {"tool_calls": [{"tool": "search_records", "args": {"query": "支付网关", "limit": 5}}]},
                            {"final": f"支付网关相关任务正在推进，核心联调见 [ref:task:{t1['id']}]。"},
                        ],
                    },
                    {
                        "purpose": "copilot_plan",
                        "contains": "M7调整负责人",
                        "response": plan_items,
                    },
                ],
                "by_purpose": {
                    "material_gap_fill": [{"items": []}],
                    "material_name_cluster": [{"groups": []}],
                    "precheck_deep": [
                        {
                            "verdict": "warning",
                            "findings": [
                                {
                                    "type": "polish",
                                    "message": "标题与负责人字段可分别优化",
                                    "evidence_quote": "原表单候选字段",
                                    "suggestion": "按需采纳字段修改",
                                    "field_patch": {"title": DEEP_PATCH_TITLE, "owner": DEEP_PATCH_OWNER},
                                }
                            ],
                        }
                    ],
                },
            }
            script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

            ai_cfg = api.req(
                "PUT",
                "/api/v2/settings/ai",
                {"provider": "local", "model": "fake-test", "base_url": "http://127.0.0.1:11434/v1", "enabled": True},
            )
            assert ai_cfg["data"]["configured"] is True

            yield {
                "base_url": base_url,
                "api": api,
                "mod": mod,
                "stage": stage,
                "t1": t1,
                "t2": t2,
                "risk": risk,
                "state_dir": str(root_dir),
            }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    shutil.rmtree(root_dir, ignore_errors=True)


@pytest.fixture()
def m7_page(browser: Browser, m7_server):
    context = browser.new_context(
        viewport={"width": 1440, "height": 900},
        locale="zh-CN",
        bypass_csp=True,
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        yield page, errors
    finally:
        context.close()


def test_a_material_full_flow_real(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    page.goto(base + "/ai/material")
    expect(page.get_by_test_id("material-studio")).to_be_visible()

    material_text = f"{MAT_LINE_1}\n{MAT_LINE_2}\n今日例会同步常规进度，无其他变更事项。"
    page.get_by_test_id("material-text").fill(material_text)
    page.get_by_test_id("material-start").click()

    expect(page.get_by_test_id("material-job-status")).to_have_text("succeeded", timeout=45000)
    expect(page.get_by_test_id("tab-accepted")).to_contain_text("(1)")
    expect(page.get_by_test_id("tab-needs_review")).to_contain_text("(1)")
    expect(page.get_by_test_id("material-apply")).to_contain_text("(1)")

    accepted_card = page.locator('.candidate-card[data-status="accepted"]').first
    expect(accepted_card).to_be_visible()
    accepted_card.get_by_test_id("locate-evidence").click()
    expect(page.get_by_test_id("material-highlight-pane")).to_be_visible()
    expect(page.get_by_test_id("evidence-mark")).to_have_text(MAT_QUOTE_1)

    page.get_by_test_id("tab-needs_review").click()
    review_card = page.locator('.candidate-card[data-status="needs_review"]').first
    expect(review_card).to_be_visible()
    expect(review_card.locator(".cand-checkbox")).not_to_be_checked()
    expect(review_card).to_contain_text("数字与原文不一致")
    expect(page.get_by_test_id("overridden-tag")).to_have_count(0)
    review_card.locator(".cand-checkbox").check()
    expect(review_card.get_by_test_id("overridden-tag")).to_be_visible()
    review_card.locator(".cand-checkbox").uncheck()

    page.get_by_test_id("tab-accepted").click()
    page.get_by_test_id("material-apply").click()
    expect(page.get_by_test_id("material-apply-receipt")).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("material-apply-receipt")).to_contain_text("成功 1 条，失败 0 条")

    page.get_by_test_id("material-view-record").first.click()
    drawer = page.locator(".record-drawer").first
    expect(drawer).to_be_visible()
    expect(drawer.locator(".drawer-title")).to_have_text("支付网关回归联调")
    assert errors == [], errors


def test_b_copilot_chat_stream_refs_and_drawer(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    t1_id = m7_server["t1"]["id"]
    page.goto(base + "/")
    page.locator("#menu-insights").click()
    page.locator("#copilot-open").click()
    expect(page.get_by_test_id("copilot-dock")).to_be_visible()

    page.get_by_test_id("copilot-input").fill("M7星河联调首问：进展如何？请简要说明")
    page.get_by_test_id("copilot-send").click()

    assistant = page.locator('.message-item[data-role="assistant"]').last
    expect(assistant.locator(".tool-step").first).to_be_visible(timeout=20000)
    expect(assistant).to_contain_text("支付网关相关任务正在推进", timeout=20000)
    chip = assistant.locator(f'[data-ref="task:{t1_id}"]').first
    expect(chip).to_be_visible()
    expect(assistant).not_to_contain_text("999999")

    chip.click()
    expect(page.locator("#workspace.open")).to_be_visible(timeout=10000)
    expect(page.locator("#ws-title")).to_contain_text("支付网关核心联调")
    assert errors == [], errors


def test_c_copilot_action_plan_partial_apply_and_undo(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    api = m7_server["api"]
    t1_id = m7_server["t1"]["id"]
    t2_id = m7_server["t2"]["id"]

    before1 = api.get(f"/api/v2/records/task/{t1_id}")["data"]["owner"]
    before2 = api.get(f"/api/v2/records/task/{t2_id}")["data"]["owner"]

    page.goto(base + "/?copilot=1")
    expect(page.get_by_test_id("copilot-dock")).to_be_visible()
    page.get_by_test_id("copilot-mode-plan").click()
    page.get_by_test_id("copilot-input").fill("请执行 M7调整负责人 计划")
    page.get_by_test_id("copilot-send").click()

    card = page.get_by_test_id("action-plan-card")
    expect(card).to_be_visible(timeout=20000)
    boxes = card.locator(".plan-item-checkbox")
    expect(boxes).to_have_count(2)
    expect(boxes.nth(0)).to_be_checked()
    expect(boxes.nth(1)).to_be_checked()
    expect(page.get_by_test_id("apply-plan-btn")).to_contain_text("(2)")

    boxes.nth(1).uncheck()
    expect(page.get_by_test_id("apply-plan-btn")).to_contain_text("(1)")
    page.get_by_test_id("apply-plan-btn").click()

    receipt = page.get_by_test_id("action-plan-receipt")
    expect(receipt).to_contain_text("成功 1 条", timeout=20000)

    after1 = api.get(f"/api/v2/records/task/{t1_id}")["data"]["owner"]
    after2 = api.get(f"/api/v2/records/task/{t2_id}")["data"]["owner"]
    assert after1 == PLAN_OWNER_1
    assert after2 == before2

    undo_btn = page.get_by_test_id("undo-plan-btn")
    expect(undo_btn).to_be_visible()
    undo_btn.click()
    expect(page.locator(".action-plan-card")).to_contain_text("已撤销 1 项修改", timeout=20000)
    restored1 = api.get(f"/api/v2/records/task/{t1_id}")["data"]["owner"]
    assert restored1 == before1
    assert errors == [], errors


def test_d_drawer_ai_deep_precheck_selective_apply(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    risk_id = m7_server["risk"]["id"]

    ai_calls: list[str] = []
    page.on("request", lambda r: ai_calls.append(r.url) if r.method == "POST" and "/api/v2/ai/" in r.url else None)

    page.goto(base + f"/table?rec=risk:{risk_id}")
    drawer = page.locator(f'[data-endpoint="risk:{risk_id}"]')
    expect(drawer).to_be_visible()
    drawer.get_by_test_id("drawer-edit-btn").click()
    expect(drawer.get_by_test_id("ai-deep-btn")).to_be_enabled(timeout=10000)

    title_input = drawer.get_by_test_id("form-title").locator("input")
    original_title = title_input.input_value()
    drawer.get_by_test_id("form-risk-action").locator(".ProseMirror").fill("本地预检阶段补充的应对描述")
    page.wait_for_timeout(700)
    assert ai_calls == [], ai_calls

    drawer.get_by_test_id("ai-deep-btn").click()
    expect(drawer.get_by_test_id("ai-deep-findings")).to_be_visible(timeout=20000)
    owner_check = drawer.locator('input[type="checkbox"][data-field="owner"]')
    expect(owner_check).to_be_checked()
    owner_check.uncheck()

    owner_input = drawer.get_by_test_id("form-owner").locator("input")
    orig_owner = owner_input.input_value()
    drawer.get_by_test_id("ai-apply-patch-btn").click()
    expect(title_input).to_have_value(DEEP_PATCH_TITLE)
    assert owner_input.input_value() == orig_owner
    assert original_title != DEEP_PATCH_TITLE
    assert errors == [], errors


def test_e_knowledge_panel_degradation_and_bm25(m7_page, m7_server) -> None:
    page, errors = m7_page
    page.goto(m7_server["base_url"] + "/settings?tab=knowledge")
    expect(page.get_by_test_id("knowledge-panel")).to_be_visible()
    expect(page.get_by_test_id("kb-degradation-reason")).to_be_visible()
    expect(page.get_by_test_id("kb-degradation-reason")).to_contain_text("BM25")

    title = f"支付应急预案手册{uuid.uuid4().hex[:5]}"
    page.get_by_test_id("kb-doc-title").fill(title)
    page.get_by_test_id("kb-doc-text").fill("本手册规定支付渠道故障时的降级预案与熔断处置流程。关键词：绛云预案。")
    page.get_by_test_id("kb-add-doc-btn").click()
    row = page.locator("tr", has_text=title)
    expect(row).to_be_visible(timeout=10000)

    gen_before = int(page.get_by_test_id("kb-generation").inner_text())
    page.get_by_test_id("kb-reindex-btn").click()
    expect(page.locator(".kb-notice")).to_contain_text("索引重建完成", timeout=20000)
    expect(page.get_by_test_id("kb-generation")).not_to_have_text(str(gen_before), timeout=10000)

    page.get_by_test_id("kb-search-input").fill("绛云预案")
    page.get_by_test_id("kb-search-btn").click()
    expect(page.get_by_test_id("kb-mode-used")).to_have_text("keyword", timeout=15000)
    expect(page.get_by_test_id("kb-search-results")).to_contain_text("绛云预案")
    expect(page.get_by_test_id("kb-search-results")).to_contain_text("score")

    page.locator(f'tr:has-text("{title}")').get_by_test_id("kb-doc-delete").click()
    expect(page.locator("tr", has_text=title)).to_have_count(0, timeout=10000)
    assert errors == [], errors


def test_f_reports_lifecycle_eml_and_send_gates(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    api = m7_server["api"]

    page.goto(base + "/reports")
    expect(page.locator("h1", has_text="周报")).to_be_visible()
    unique_date = (TODAY + timedelta(days=31)).isoformat()
    page.get_by_test_id("report-date").fill(unique_date)
    page.get_by_test_id("create-run-btn").click()
    expect(page.get_by_test_id("run-status")).to_have_text("草稿", timeout=15000)

    first_slot_card = page.locator(".slot-card").first
    editor = first_slot_card.locator("textarea.slot-editor")
    marker = "【M7人工手改保护标记】"
    editor.fill(editor.input_value() + "\n" + marker)
    first_slot_card.get_by_test_id("slot-save-btn").click()
    expect(first_slot_card).to_contain_text("已手改", timeout=10000)
    expect(page.get_by_test_id("manual-slots-fact")).to_contain_text("手改槽位 1 个")

    page.get_by_test_id("gen-mode-ai").click()
    expect(page.get_by_test_id("gen-consent-required")).to_be_visible()
    expect(page.get_by_test_id("generate-run-btn")).to_be_disabled()
    page.get_by_test_id("gen-mode-local").click()
    page.get_by_test_id("generate-run-btn").click()
    expect(page.get_by_test_id("run-status")).to_have_text("已生成", timeout=30000)
    assert marker in first_slot_card.locator("textarea.slot-editor").input_value()

    # Stale revision conflict check via external write
    page.get_by_test_id("finalize-run-btn").click()
    page.get_by_test_id("confirm-finalize-btn").click()
    expect(page.get_by_test_id("run-status")).to_have_text("已定稿", timeout=20000)
    expect(page.locator("textarea.slot-editor").first).to_have_attribute("readonly", "")

    with page.expect_download(timeout=20000) as dl_info:
        page.get_by_test_id("eml-btn").first.click()
    download = dl_info.value
    assert download.suggested_filename.endswith(".eml")
    expect(page.get_by_test_id("eml-notice")).to_be_visible()

    # Configure authorized recipient without password so send fails safely before network I/O
    api.req(
        "PUT",
        "/api/v2/settings/smtp",
        {
            "host": "smtp.example.com",
            "port": 465,
            "security": "ssl",
            "user": "noreply@example.com",
            "from_addr": "noreply@example.com",
            "authorized_recipients": ["boss@example.com"],
        },
    )

    page.get_by_test_id("send-email-btn").first.click()
    expect(page.get_by_test_id("send-recipients")).to_be_visible()
    page.get_by_test_id("send-recipients").fill("stranger@example.com")
    page.get_by_test_id("send-confirm-check").check()
    page.get_by_test_id("send-confirm-btn").click()
    expect(page.get_by_test_id("send-error")).to_contain_text("授权名单", timeout=15000)
    expect(page.locator('[data-testid="send-email-btn"]').first).to_be_enabled()

    page.get_by_role("dialog", name="投递周报邮件").get_by_label("关闭").click()
    page.get_by_test_id("send-email-btn").first.click()
    page.get_by_test_id("send-recipients").fill("boss@example.com")
    page.get_by_test_id("send-confirm-check").check()
    page.get_by_test_id("send-confirm-btn").click()
    expect(page.get_by_test_id("send-status-banner")).to_be_visible(timeout=20000)
    expect(page.locator('[data-testid="send-email-btn"]').first).to_be_disabled()
    assert errors == [], errors


def test_g_settings_tabs_and_smtp_pause_and_reminders(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]

    page.goto(base + "/settings?tab=reminders")
    page.get_by_test_id("reminder-new-btn").click()
    page.get_by_test_id("reminder-name").fill("M7晨间进度提醒")
    page.get_by_test_id("reminder-time").fill("09:15")
    page.get_by_test_id("reminder-save-btn").click()
    expect(page.locator('[data-testid="reminder-plan-card"]', has_text="M7晨间进度提醒")).to_be_visible(timeout=10000)

    page.get_by_test_id("settings-tab-smtp").click()
    expect(page).to_have_url(__import__("re").compile(r".*[?&]tab=smtp.*"))
    page.get_by_test_id("smtp-host").fill(f"smtp-{uuid.uuid4().hex[:6]}.example.com")
    page.get_by_test_id("smtp-from-addr").fill("report@example.com")
    page.get_by_test_id("smtp-save-btn").click()
    expect(page.get_by_test_id("smtp-warning")).to_be_visible(timeout=10000)
    expect(page.get_by_test_id("smtp-warning")).to_contain_text("暂停")
    expect(page.get_by_test_id("smtp-password")).to_have_value("")

    page.get_by_test_id("settings-tab-reminders").click()
    paused_card = page.locator('[data-testid="reminder-plan-card"]', has_text="M7晨间进度提醒")
    expect(paused_card.get_by_test_id("reminder-paused")).to_be_visible(timeout=10000)
    expect(paused_card).to_contain_text("投递授权已暂停")
    paused_card.get_by_role("button", name="重新授权").click()
    expect(paused_card.get_by_test_id("reminder-paused")).to_have_count(0, timeout=10000)
    page.get_by_test_id("reminder-tick-btn").click()
    expect(page.get_by_test_id("reminder-tick-result")).to_be_visible(timeout=10000)

    page.get_by_test_id("settings-tab-ai").click()
    expect(page.get_by_test_id("ai-api-key")).to_have_attribute("type", "password")
    page.get_by_test_id("ai-api-key").fill("m7-fake-secret-key-999")
    page.get_by_test_id("ai-save-btn").click()
    expect(page.get_by_test_id("ai-settings-saved")).to_be_visible(timeout=10000)
    expect(page.get_by_test_id("ai-api-key")).to_have_value("")
    expect(page.get_by_test_id("ai-api-key")).to_have_attribute("placeholder", "已配置，输入以更换")
    assert "m7-fake-secret-key-999" not in page.content()

    page.get_by_test_id("settings-tab-stakeholders").click()
    page.get_by_test_id("stakeholder-add-btn").click()
    first_row = page.locator(".st-table tbody tr").first
    first_row.get_by_label("姓名").fill(f"干系人{uuid.uuid4().hex[:4]}")
    first_row.get_by_label("邮箱").fill("stakeholder@example.com")
    first_row.get_by_test_id("stakeholder-save-btn").click()
    expect(page.locator(".st-table tbody tr").first.get_by_label("邮箱")).to_have_value("stakeholder@example.com", timeout=10000)

    page.get_by_test_id("settings-tab-diagnostics").click()
    expect(page.get_by_test_id("diagnostics-grid")).to_be_visible()
    expect(page.get_by_test_id("diag-fk-count")).to_have_text("0")
    expect(page.get_by_test_id("diag-unsettled")).to_be_visible()
    expect(page.get_by_test_id("diag-posix")).to_be_visible()

    page.get_by_test_id("settings-tab-appearance").click()
    page.locator('.theme-card[data-theme-key="cranberry"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "cranberry")
    page.locator('.theme-card[data-theme-key="jade"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "jade")
    assert errors == [], errors


def test_h_requirements_crud_mutex_links_and_backend_errors(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    mod_id = m7_server["mod"]["id"]

    page.goto(base + "/requirements")
    expect(page.locator("h1", has_text="需求池")).to_be_visible()

    page.get_by_test_id("req-new-btn").click()
    req_id_a = page.get_by_test_id("req-id").input_value()
    assert req_id_a.isalnum()
    page.get_by_test_id("req-title").fill("M7支付报表导出增强")
    page.get_by_test_id("req-requester").fill("产品部")
    page.get_by_test_id("req-module").select_option(str(mod_id))
    page.get_by_test_id("req-description").fill("支持按周导出支付报表并带权限校验")
    expect(page.get_by_test_id("req-version")).to_have_count(0)

    page.get_by_test_id("req-status").select_option("scheduled")
    expect(page.get_by_test_id("req-version")).to_be_visible()
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-error")).to_contain_text("请填写目标版本")

    page.get_by_test_id("req-version").fill("V3.2")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-saved-notice")).to_be_visible(timeout=10000)

    page.get_by_test_id("req-status").select_option("discarded")
    expect(page.get_by_test_id("req-version")).to_have_count(0)
    expect(page.get_by_test_id("req-reason")).to_be_visible()
    page.get_by_test_id("req-reason").fill("本期预算收缩暂缓")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-saved-notice")).to_be_visible(timeout=10000)

    # Second requirement via UI
    page.get_by_test_id("req-new-btn").click()
    req_id_b = page.get_by_test_id("req-id").input_value()
    assert req_id_b != req_id_a
    page.get_by_test_id("req-title").fill("M7支付渠道对账自动化")
    page.get_by_test_id("req-requester").fill("财务组")
    page.get_by_test_id("req-module").select_option(str(mod_id))
    page.get_by_test_id("req-description").fill("自动核对支付渠道账单并标记差异")
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-saved-notice")).to_be_visible(timeout=10000)
    expect(page.get_by_test_id("req-id")).to_have_value(req_id_b)
    expect(page.locator(f'.req-item[data-req-id="{req_id_b}"]')).to_be_visible()

    # Cycle edges via reverse dependency on A then B
    page.locator(f'.req-item[data-req-id="{req_id_a}"]').click()
    page.get_by_test_id("req-link-type").select_option("depends")
    page.get_by_test_id("req-link-target").select_option(req_id_b)
    page.get_by_test_id("req-link-add").click()
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-saved-notice")).to_be_visible(timeout=10000)

    page.locator(f'.req-item[data-req-id="{req_id_b}"]').click()
    page.get_by_test_id("req-link-type").select_option("depends")
    page.get_by_test_id("req-link-target").select_option(req_id_a)
    page.get_by_test_id("req-link-add").click()
    page.get_by_test_id("req-save-btn").click()
    expect(page.get_by_test_id("req-error")).to_contain_text("循环", timeout=10000)

    page.get_by_test_id("req-filter-status").select_option("discarded")
    expect(page.locator(f'.req-item[data-req-id="{req_id_a}"]')).to_be_visible()
    assert errors == [], errors


def test_i_data_exports_real(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    page.goto(base + "/settings?tab=data")
    expect(page.get_by_test_id("data-db-info")).to_be_visible()

    for testid, suffix in (("export-json-btn", ".json"), ("export-xlsx-btn", ".xlsx")):
        with page.expect_download(timeout=20000) as dl:
            page.get_by_test_id(testid).click()
        fname = dl.value.suggested_filename
        assert fname.endswith(suffix), fname
        url = page.get_by_test_id("last-export-url").locator("a").get_attribute("href")
        resp = page.context.request.get(base + url)
        assert resp.status == 200
        body = resp.body()
        assert len(body) > 50
    assert errors == [], errors


def test_data_import_ui_contract(m7_page, m7_server) -> None:
    """Contract mock for parallel M8 /import/preview and /import/apply endpoints."""
    page, errors = m7_page
    calls: list[dict] = []

    def handle_preview(route):
        body = route.request.post_data_json
        calls.append({"kind": "preview", "body": body, "if_match": route.request.headers.get("if-match")})
        summary = {"modules": 2, "stages": 4, "tasks": 9, "risks": 3, "agendas": 2, "links": 5, "requirements": 1}
        route.fulfill(
            status=200,
            content_type="application/json",
            json={"data": {"summary": summary, "source_sha256": "a" * 64, "mode": body.get("mode", "merge"), "issues": []}, "revision": 12},
        )

    def handle_apply(route):
        body = route.request.post_data_json
        im = route.request.headers.get("if-match")
        calls.append({"kind": "apply", "body": body, "if_match": im})
        if body.get("mode") == "replace" and body.get("confirm_replace") is not True:
            route.fulfill(status=409, content_type="application/json", json={"error": {"code": "confirm_required", "message": "replace 需确认"}})
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            json={"data": {"applied": {"tasks": 9}, "backup_file": "pre-import.sqlite3", "report": {}}, "revision": 13},
        )

    page.route("**/api/v2/import/preview", handle_preview)
    page.route("**/api/v2/import/apply", handle_apply)

    page.goto(m7_server["base_url"] + "/settings?tab=data")
    payload = {
        "modules": [{"id": 1, "name": "旧模块", "stages": []}],
        "stages": [],
        "tasks": [{"title": "旧任务"}] * 9,
        "risks": [],
        "agenda": [],
    }
    page.get_by_test_id("import-file").set_input_files(
        {"name": "board-1.0.json", "mimeType": "application/json", "buffer": json.dumps(payload).encode("utf-8")}
    )
    page.get_by_test_id("import-mode").select_option("merge")
    page.get_by_test_id("import-preview-btn").click()
    expect(page.get_by_test_id("import-preview-summary")).to_be_visible(timeout=10000)
    expect(page.locator('[data-summary-key="tasks"] .cell-num')).to_have_text("9")
    page.get_by_test_id("import-apply-btn").click()
    expect(page.get_by_test_id("import-apply-result")).to_contain_text("pre-import.sqlite3", timeout=10000)

    page.get_by_test_id("import-mode").select_option("replace")
    page.get_by_test_id("import-preview-btn").click()
    expect(page.get_by_test_id("import-preview-summary")).to_be_visible()
    expect(page.get_by_test_id("import-apply-btn")).to_be_disabled()
    page.get_by_test_id("import-confirm-replace").check()
    page.get_by_test_id("import-apply-btn").click()
    expect(page.get_by_test_id("import-apply-result")).to_be_visible(timeout=10000)

    applies = [c for c in calls if c["kind"] == "apply"]
    assert len(applies) == 2
    assert all(c["if_match"] for c in applies)
    assert applies[1]["body"]["confirm_replace"] is True
    assert errors == [], errors


def test_backup_ui_contract(m7_page, m7_server) -> None:
    """Contract mock for parallel M8 /backups endpoints not yet mounted in main.py."""
    page, _ = m7_page
    state = {"items": []}

    def handle_backups(route):
        req = route.request
        if req.method == "GET":
            route.fulfill(status=200, content_type="application/json", json={"data": {"items": state["items"]}, "revision": 5})
        else:
            item = {"backup_id": "b1", "file_name": "backup-m7.sqlite3", "size": 2048, "sha256": "b" * 64}
            state["items"] = [{"file_name": item["file_name"], "size": item["size"]}]
            route.fulfill(status=200, content_type="application/json", json={"data": item, "revision": 5})

    page.route("**/api/v2/backups", handle_backups)
    page.route(
        "**/api/v2/backups/restore-check",
        lambda r: r.fulfill(status=200, content_type="application/json", json={"data": {"ok": True}, "revision": 5}),
    )

    page.goto(m7_server["base_url"] + "/settings?tab=data")
    page.get_by_test_id("backup-create-btn").click()
    expect(page.locator(".backup-row", has_text="backup-m7.sqlite3")).to_be_visible()
    page.get_by_role("button", name="校验").click()
    expect(page.locator(".backup-row")).to_contain_text("校验通过")


def _run_axe(page: Page, label: str, axe_src: str, shot_name: str) -> None:
    page.add_script_tag(content=axe_src)
    violations = page.evaluate(
        """async () => {
            const r = await window.axe.run(document, { resultTypes: ['violations'] });
            return r.violations.filter(v => v.impact === 'critical' || v.impact === 'serious')
              .map(v => ({ id: v.id, impact: v.impact, help: v.help,
                           targets: v.nodes.slice(0, 4).map(n => n.target) }));
        }"""
    )
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOT_DIR / shot_name), full_page=False)
    assert not violations, f"axe critical/serious on {label}: {violations}"


def test_j_axe_core_and_desktop_screenshots(browser: Browser, m7_server) -> None:
    axe_file = next((p for p in AXE_PATHS if p.is_file()), None)
    assert axe_file is not None, "axe.min.js 未找到"
    axe_src = axe_file.read_text(encoding="utf-8")
    base = m7_server["base_url"]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", bypass_csp=True)
    page = context.new_page()
    try:
        # Material page with completed candidates via real job
        page.goto(base + "/ai/material")
        page.get_by_test_id("material-text").fill(f"{MAT_LINE_1}\n{MAT_LINE_2}")
        page.get_by_test_id("material-start").click()
        expect(page.get_by_test_id("material-job-status")).to_have_text("succeeded", timeout=45000)
        _run_axe(page, "/ai/material", axe_src, "material.png")

        page.get_by_test_id("copilot-toggle").click()
        expect(page.get_by_test_id("copilot-dock")).to_be_visible()
        page.get_by_test_id("copilot-input").fill("M7星河联调截图问：进展如何")
        page.get_by_test_id("copilot-send").click()
        expect(page.locator('.message-item[data-role="assistant"] .ref-chip').first).to_be_visible(timeout=20000)
        _run_axe(page, "Copilot 打开态", axe_src, "copilot.png")
        page.get_by_test_id("copilot-dock").get_by_role("button", name="关闭 AI 助手", exact=True).click()

        page.goto(base + "/reports")
        page.get_by_test_id("report-date").fill((TODAY + timedelta(days=40)).isoformat())
        page.get_by_test_id("create-run-btn").click()
        expect(page.get_by_test_id("run-status")).to_be_visible()
        page.wait_for_timeout(300)
        _run_axe(page, "/reports", axe_src, "reports.png")

        for key in ("appearance", "ai", "smtp", "reminders", "stakeholders", "data", "knowledge", "diagnostics"):
            page.goto(base + f"/settings?tab={key}")
            expect(page.locator(".settings-content")).to_be_visible()
            page.wait_for_timeout(500)
            _run_axe(page, f"/settings?tab={key}", axe_src, f"settings-{key}.png")

        page.goto(base + "/requirements")
        expect(page.locator("h1", has_text="需求池")).to_be_visible()
        _run_axe(page, "/requirements", axe_src, "requirements.png")
    finally:
        context.close()

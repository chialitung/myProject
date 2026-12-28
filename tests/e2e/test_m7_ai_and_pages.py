"""M7 real-backend Playwright E2E (FakeProvider script gateway, offline, isolated uvicorn)."""

from __future__ import annotations

import json
import os
import re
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
    narrative_script = {
        "slots": [
            {"slot_key": "overview", "narrative_md": "本期项目整体按计划推进，重点任务有序落实。"},
            {"slot_key": "progress", "narrative_md": "各模块开发与联调工作持续推进。"},
            {"slot_key": "risks", "narrative_md": "当前风险总体可控，需持续关注关键节点。"},
            {"slot_key": "next_plan", "narrative_md": "下周将推进联调验收与遗留问题闭环。"},
        ]
    }
    script_path.write_text(
        json.dumps({"by_purpose": {"narrative": [narrative_script]}}, ensure_ascii=False),
        encoding="utf-8",
    )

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
                    "narrative": [narrative_script],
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
    page.get_by_test_id("confirm-analysis").click()

    expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=45000)
    expect(page.get_by_test_id("count-pending")).to_have_text("2")
    expect(page.get_by_test_id("tab-all")).to_contain_text("(2)")
    expect(page.get_by_test_id("material-apply")).to_contain_text("(0)")

    accepted_card = page.locator('.candidate-card[data-status="accepted"]').first
    expect(accepted_card).to_be_visible()
    accepted_card.get_by_test_id("card-detail").click()
    expect(page.get_by_test_id("drawer-ai-advice")).to_have_text("AI 建议")
    page.get_by_test_id("drawer-evidence-button").click()
    page.get_by_test_id("drawer-evidence-locate").first.click()
    expect(page.get_by_test_id("material-highlight-pane")).to_be_visible()
    expect(page.get_by_test_id("evidence-mark")).to_have_text(MAT_QUOTE_1)
    page.keyboard.press("Escape")
    expect(page.locator(".ui-drawer-panel")).to_have_count(0)

    page.get_by_test_id("tab-all").click()
    review_card = page.locator('.candidate-card[data-status="needs_review"]').first
    expect(review_card).to_be_visible()
    expect(review_card).to_have_attribute("data-decision", "pending")
    review_card.get_by_test_id("card-detail").click()
    reason_drawer = page.locator(".ui-drawer-panel")
    expect(reason_drawer).to_be_visible()
    expect(reason_drawer.get_by_test_id("drawer-ai-advice")).to_have_text("需复核")
    reason_drawer.get_by_test_id("drawer-evidence-button").click()
    expect(page.get_by_test_id("drawer-reasons")).to_contain_text("数字与原文不一致")
    page.keyboard.press("Escape")
    expect(reason_drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect(reason_drawer).to_have_count(0)
    review_card.get_by_test_id("decision-accept").click()
    expect(review_card).to_have_attribute("data-decision", "accepted")
    expect(review_card.get_by_test_id("decision-badge")).to_have_text("已采纳")
    review_card.get_by_test_id("decision-reject").click()
    accepted_card.get_by_test_id("decision-accept").click()
    expect(page.get_by_test_id("material-apply")).to_contain_text("(1)")
    page.get_by_test_id("material-apply").click()
    expect(page.get_by_test_id("material-apply-receipt")).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("material-apply-receipt")).to_contain_text("成功 1 条，失败 0 条")

    page.get_by_test_id("material-view-record").first.click()
    drawer = page.locator(".record-drawer").first
    expect(drawer).to_be_visible()
    expect(drawer.locator(".drawer-title")).to_have_text("支付网关回归联调")
    assert errors == [], errors


def _seed_v4_material_job(m7_server, api: ApiClientHelper) -> tuple[str, dict]:
    import sqlite3
    from datetime import datetime, timezone

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from app.modules.ai.evidence import make_evidence_id

    mod_id = int(m7_server["mod"]["id"])
    stage_id = int(m7_server["stage"]["id"])
    t1_id = int(m7_server["t1"]["id"])
    t2_id = int(m7_server["t2"]["id"])
    exist_req_id = f"V4EX{uuid.uuid4().hex[:8]}"

    api.req(
        "POST",
        "/api/v2/requirements/save",
        {
            "item": {
                "id": exist_req_id,
                "module_id": mod_id,
                "title": "既有导出基础需求",
                "requester": "赵工",
                "proposed_at": ISO_TODAY,
                "description": "已有需求原始描述",
                "status": "review",
                "version": "",
                "reason": "",
            },
            "links": [],
            "create": True,
        },
        rev=api.ws_rev(),
    )

    q_req_1 = "系统需支持星云离线导出报表"
    q_req_2 = "导出内容需支持按模块筛选"
    q_task = "陈工需在2027-01-15前完成离线导出接口开发"
    q_upd = "已有导出基础需求需补充格式说明"
    q_risk = "离线导出并发高时可能超时"
    source_text = f"{q_req_1}，{q_req_2}。\n{q_task}。\n{q_upd}。\n{q_risk}。"

    def _ev(quote: str) -> dict:
        s = source_text.index(quote)
        e = s + len(quote)
        return {"evidence_id": make_evidence_id(s, e, quote), "quote": quote, "start": s, "end": e, "verified": True}

    ev_req1, ev_req2, ev_task, ev_upd, ev_risk = [_ev(q) for q in (q_req_1, q_req_2, q_task, q_upd, q_risk)]

    candidates = [
        {
            "candidate_id": "c_req_new", "status": "accepted", "kind": "requirement", "title": "星云离线导出报表",
            "operation": "create", "origin": "explicit", "certainty": "confirmed", "default_selected": True,
            "data": {
                "kind": "requirement", "title": "星云离线导出报表", "statement": "支持离线导出报表与模块筛选",
                "requester": "王工", "proposed_at": ISO_TODAY, "module_id": mod_id,
                "acceptance_criteria": ["支持离线生成", "按模块筛选"], "open_questions": [],
            },
            "evidence_quote": q_req_1, "evidence_start": ev_req1["start"], "evidence_end": ev_req1["end"],
            "evidences": [ev_req1, ev_req2], "reasons": [], "reason_codes": [],
        },
        {
            "candidate_id": "c_task_new", "status": "accepted", "kind": "task", "title": "离线导出接口开发",
            "operation": "create", "origin": "explicit", "default_selected": True,
            "data": {
                "kind": "task", "title": "离线导出接口开发", "detail": "完成离线导出接口开发",
                "owner": "陈工", "due_date": "2027-01-15", "module_id": mod_id, "stage_id": stage_id,
            },
            "evidence_quote": q_task, "evidence_start": ev_task["start"], "evidence_end": ev_task["end"],
            "evidences": [ev_task], "reasons": [], "reason_codes": [],
        },
        {
            "candidate_id": "c_req_upd", "status": "accepted", "kind": "requirement", "title": "更新既有导出需求",
            "operation": "update", "origin": "explicit", "default_selected": False,
            "data": {
                "kind": "requirement", "operation": "update", "title": "更新既有导出需求",
                "target_requirement_id": exist_req_id, "statement": "补充导出格式说明", "module_id": mod_id,
            },
            "evidence_quote": q_upd, "evidence_start": ev_upd["start"], "evidence_end": ev_upd["end"],
            "evidences": [ev_upd], "reasons": [], "reason_codes": [],
        },
        {
            "candidate_id": "c_risk_inf", "status": "accepted", "kind": "risk", "title": "推断导出延期风险",
            "origin": "inferred", "default_selected": False,
            "data": {
                "kind": "risk", "origin": "inferred", "title": "推断导出延期风险",
                "desc": "导出开发可能延期", "event": "导出开发延期", "module_id": mod_id,
            },
            "evidence_quote": q_risk, "evidence_start": ev_risk["start"], "evidence_end": ev_risk["end"],
            "evidences": [ev_risk], "reasons": [], "reason_codes": [],
        },
    ]
    relations = [
        {"src": "c_task_new", "dst": "c_req_new", "type": "realizes", "evidence_id": ev_task["evidence_id"]},
        {"src": "c_req_new", "dst": f"requirement:{exist_req_id}", "type": "depends_on", "evidence_id": ev_req1["evidence_id"]},
        {"src": "c_task_new", "dst": f"task:{t1_id}", "type": "depends_on", "evidence_id": ev_task["evidence_id"]},
        {"src": "c_risk_inf", "dst": f"requirement:{exist_req_id}", "type": "affects", "evidence_id": ev_risk["evidence_id"]},
        {"src": "c_req_upd", "dst": f"requirement:{exist_req_id}", "type": "depends_on", "evidence_id": ev_upd["evidence_id"]},
    ]
    job_id = f"job_v4_e2e_{uuid.uuid4().hex[:10]}"
    result_payload = {
        "status": "succeeded", "job_id": job_id, "text": source_text,
        "prompt_version": "material_extract.v4", "requested_kinds": ["requirement", "task", "risk", "agenda"],
        "candidates": candidates, "rejected_candidates": [], "relations": relations,
    }
    now_iso = datetime.now(timezone.utc).isoformat()
    db_path = Path(m7_server["state_dir"]) / "db" / "board.sqlite3"
    conn = sqlite3.connect(db_path, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute(
            "INSERT INTO job_queue (id, kind, payload_json, status, run_at, progress, progress_message, result_json, created_at, updated_at) "
            "VALUES (?, ?, ?, 'succeeded', ?, 1.0, '整理完成', ?, ?, ?)",
            (job_id, "ai.material", json.dumps({"text": source_text, "kinds": ["requirement", "task", "risk", "agenda"]}, ensure_ascii=False),
             now_iso, json.dumps(result_payload, ensure_ascii=False), now_iso, now_iso),
        )
        conn.commit()
    finally:
        conn.close()


    return job_id, {
        "exist_req_id": exist_req_id, "source_text": source_text,
        "q_req_1": q_req_1, "q_req_2": q_req_2, "q_task": q_task,
    }


def _job_create_route(api: ApiClientHelper, job_id: str):
    def _job_created(route):
        rev = api.ws_rev()
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"data": {"job_id": job_id, "status": "succeeded"}, "revision": rev}),
        )
    return _job_created


def test_a2_material_requirement_relations_and_sources(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    api: ApiClientHelper = m7_server["api"]
    job_id, info = _seed_v4_material_job(m7_server, api)
    exist_req_id = info["exist_req_id"]
    source_text = info["source_text"]
    q_req_1, q_req_2, q_task = info["q_req_1"], info["q_req_2"], info["q_task"]
    _job_created = _job_create_route(api, job_id)
    page.route("**/api/v2/ai/material/jobs", _job_created)
    try:
        page.goto(base + "/ai/material")
        expect(page.get_by_test_id("material-studio")).to_be_visible()
        page.get_by_test_id("material-text").fill(source_text)
        page.get_by_test_id("material-start").click()
        page.get_by_test_id("confirm-analysis").click()

        expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=20000)
        expect(page.get_by_test_id("material-apply")).to_contain_text("(0)")
        expect(page.locator('[data-cid="c_req_upd"]')).to_have_attribute("data-decision", "pending")
        expect(page.locator('[data-cid="c_req_upd"]').get_by_test_id("card-detail")).to_be_visible()
        expect(page.locator('[data-cid="c_risk_inf"]')).to_have_attribute("data-decision", "pending")
        expect(page.locator('[data-cid="c_risk_inf"]').get_by_test_id("card-warning")).to_contain_text("推断")
        expect(page.locator('[data-cid="c_req_new"] [data-kind-badge="requirement"]')).to_contain_text("需求")
        expect(page.locator('[data-cid="c_req_new"]')).not_to_contain_text("AI 建议")
        page.locator('[data-cid="c_req_new"]').get_by_test_id("decision-accept").click()
        page.locator('[data-cid="c_task_new"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("material-apply")).to_contain_text("(2)")
        page.get_by_test_id("tab-all").click()

        # relations: default all unchecked; existing endpoints selectable; unaccepted candidate refs disabled
        rel_panel = page.get_by_test_id("relation-confirm")
        expect(rel_panel).to_be_visible()
        expect(page.get_by_test_id("relation-selected-count")).to_have_text("已勾选 0 / 5")
        rel_boxes = page.get_by_test_id("relation-checkbox")
        for idx in range(5):
            expect(rel_boxes.nth(idx)).not_to_be_checked()
        expect(rel_boxes.nth(0)).to_be_enabled()
        expect(rel_boxes.nth(2)).to_be_enabled()
        expect(rel_boxes.nth(3)).to_be_disabled()
        expect(rel_boxes.nth(4)).to_be_disabled()
        expect(page.locator('[data-testid="relation-row"][data-rel-idx="3"]').get_by_test_id("relation-disabled-hint")).to_contain_text("需先采纳关系两端的候选")

        # relation r0 referencing c_task_new disables when that candidate is rejected
        task_card = page.locator('[data-cid="c_task_new"]')
        task_card.get_by_test_id("decision-reject").click()
        expect(rel_boxes.nth(0)).to_be_disabled()
        expect(rel_boxes.nth(2)).to_be_disabled()
        task_card.get_by_test_id("decision-accept").click()
        expect(rel_boxes.nth(0)).to_be_enabled()
        expect(rel_boxes.nth(2)).to_be_enabled()

        # real review-preview returns target identity and persisted before/after values
        page.locator('[data-cid="c_req_upd"]').get_by_test_id("card-detail").click()
        review_drawer = page.locator(".ui-drawer-panel")
        expect(review_drawer).to_be_visible()
        expect(review_drawer.get_by_test_id("drawer-target")).to_contain_text(exist_req_id)
        expect(review_drawer.get_by_test_id("drawer-target")).to_contain_text("既有导出基础需求")
        expect(review_drawer.get_by_test_id("drawer-diff")).to_contain_text("已有需求原始描述")
        expect(review_drawer.get_by_test_id("drawer-diff")).to_contain_text("补充导出格式说明")
        page.keyboard.press("Escape")
        expect(review_drawer).to_have_count(0)

        # multi evidence primary + secondary highlight and per-evidence jump
        page.locator('[data-cid="c_req_new"]').get_by_test_id("card-detail").click()
        page.get_by_test_id("drawer-evidence-button").click()
        page.get_by_test_id("drawer-evidence-locate").first.click()
        expect(page.get_by_test_id("evidence-mark")).to_have_text(q_req_1)
        expect(page.get_by_test_id("evidence-mark-secondary")).to_have_text(q_req_2)
        page.get_by_test_id("evidence-jump-btn").nth(1).click()
        expect(page.get_by_test_id("evidence-mark")).to_have_text(q_req_2)
        page.keyboard.press("Escape")
        expect(page.locator(".ui-drawer-panel")).to_have_count(0)

        # accepting inferred risk enables its affects relation, never auto-checks the relation
        page.locator('[data-cid="c_risk_inf"]').get_by_test_id("decision-accept").click()
        expect(rel_boxes.nth(3)).to_be_enabled()
        expect(rel_boxes.nth(3)).not_to_be_checked()

        # select explicit relations r0, r1, r2, r3; leave r4 (requirement update ref) disabled/unchecked
        for idx in (0, 1, 2, 3):
            rel_boxes.nth(idx).check()
        expect(page.get_by_test_id("relation-selected-count")).to_have_text("已勾选 4 / 5")
        expect(rel_boxes.nth(4)).to_be_disabled()

        page.get_by_test_id("material-apply").click()
        receipt = page.get_by_test_id("material-apply-receipt")
        expect(receipt).to_be_visible(timeout=20000)
        expect(receipt).to_contain_text("成功 3 条，失败 0 条")
        expect(page.get_by_test_id("relation-receipt-summary")).to_contain_text("关系：成功 4 条，失败 0 条")
        expect(page.get_by_test_id("relation-result-row")).to_have_count(4)

        view_req_btn = receipt.get_by_test_id("material-view-requirement").first
        req_id = view_req_btn.get_attribute("data-req-id") or ""
        assert req_id, "requirement receipt missing string id"
        task_ref = receipt.get_by_test_id("material-view-record").first.get_attribute("data-record-ref") or ""
        assert task_ref.startswith("task:"), task_ref
        task_id = int(task_ref.split(":", 1)[1])

        # backend persistence: new requirement created, relation edge created, unselected update not applied
        req_items = api.get("/api/v2/requirements")["data"]["items"]
        by_req_id = {it["id"]: it for it in req_items}
        assert req_id in by_req_id and by_req_id[req_id]["title"] == "星云离线导出报表"
        assert by_req_id[exist_req_id]["description"] == "已有需求原始描述"
        src_resp = api.get(f"/api/v2/ai/material/sources/requirement/{req_id}")["data"]
        assert src_resp["total"] >= 1 and src_resp["source_text"] == source_text
        assert len(src_resp["evidences"]) == 2

        # source lookup from requirement drawer via receipt link
        view_req_btn.click()
        req_drawer = page.get_by_test_id("req-drawer")
        expect(req_drawer).to_be_visible(timeout=15000)
        expect(req_drawer.get_by_test_id("req-source-details")).to_be_visible()
        req_drawer.get_by_test_id("req-source-details").locator("summary").click()
        panel = req_drawer.get_by_test_id("material-source-panel")
        expect(panel).to_be_visible()
        expect(panel.get_by_test_id("source-snapshot")).to_contain_text("星云离线导出报表")
        expect(panel.get_by_test_id("source-evidence-active")).to_have_text(q_req_1)
        expect(panel.get_by_test_id("source-evidence-secondary")).to_have_text(q_req_2)
        panel.get_by_test_id("source-evidence-jump").nth(1).click()
        expect(panel.get_by_test_id("source-evidence-active")).to_have_text(q_req_2)
        expect(panel.get_by_test_id("source-highlight-pane")).to_contain_text(q_task)

        # source lookup from record drawer (DrawerStack) for created task
        page.goto(base + f"/ai/material?rec=task:{task_id}")
        task_drawer = page.locator(f'.record-drawer[data-endpoint="task:{task_id}"]')
        expect(task_drawer).to_be_visible(timeout=15000)
        task_drawer.get_by_test_id("record-source-details").locator("summary").click()
        tpanel = task_drawer.get_by_test_id("material-source-panel")
        expect(tpanel.get_by_test_id("source-snapshot")).to_contain_text("离线导出接口开发")
        expect(tpanel.get_by_test_id("source-evidence-active")).to_have_text(q_task)
        assert errors == [], errors
    finally:
        page.unroute("**/api/v2/ai/material/jobs", _job_created)


def test_a3_material_narrow_dark_and_source(browser: Browser, m7_server) -> None:
    base = m7_server["base_url"]
    api: ApiClientHelper = m7_server["api"]
    job_id, info = _seed_v4_material_job(m7_server, api)
    source_text = info["source_text"]
    q_req_1, q_req_2 = info["q_req_1"], info["q_req_2"]
    axe_file = next((p for p in AXE_PATHS if p.is_file()), None)
    assert axe_file is not None, "axe.min.js 未找到"
    axe_src = axe_file.read_text(encoding="utf-8")

    def _assert_no_page_h_overflow(pg: Page) -> None:
        extra = pg.evaluate(
            "() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth"
        )
        assert extra <= 1, f"page horizontal overflow: {extra}px"

    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        locale="zh-CN",
        bypass_csp=True,
        color_scheme="light",
    )
    context.add_init_script("localStorage.setItem('tm2.theme', 'jade-dark');")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    _job_created = _job_create_route(api, job_id)
    page.route("**/api/v2/ai/material/jobs", _job_created)
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        page.goto(base + "/ai/material")
        expect(page.locator("html")).to_have_attribute("data-theme", "jade")
        expect(page.get_by_test_id("material-studio")).to_be_visible()
        page.get_by_test_id("material-text").fill(source_text)
        expect(page.get_by_test_id("material-start")).to_be_enabled()
        page.get_by_test_id("material-start").click()
        page.get_by_test_id("confirm-analysis").click()
        expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=20000)
        expect(page.get_by_test_id("material-apply")).to_contain_text("(0)")
        expect(page.locator('[data-cid="c_req_new"]')).not_to_contain_text("AI 建议")
        page.locator('[data-cid="c_req_new"]').get_by_test_id("decision-accept").click()
        page.locator('[data-cid="c_task_new"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("material-apply")).to_contain_text("(2)")
        page.get_by_test_id("tab-all").click()

        # candidate editing works in the detail drawer at 390px dark
        page.locator('[data-cid="c_req_new"]').get_by_test_id("card-detail").click()
        drawer = page.locator(".ui-drawer-panel")
        expect(drawer).to_be_visible()
        drawer.locator('[data-read-field="statement"]').click()
        drawer.locator('textarea[data-field="statement"]').fill("支持深色窄屏验收导出")
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        page.locator('[data-cid="c_task_new"]').get_by_test_id("card-detail").click()
        expect(drawer).to_be_visible()
        drawer.locator('[data-read-field="owner"]').click()
        drawer.locator('input[data-field="owner"]').fill("陈工改")
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)

        # relation confirmation area usable: default none checked, inferred/disabled stays off
        rel_panel = page.get_by_test_id("relation-confirm")
        expect(rel_panel).to_be_visible()
        rel_boxes = page.get_by_test_id("relation-checkbox")
        expect(rel_boxes.nth(3)).to_be_disabled()
        expect(rel_boxes.nth(4)).to_be_disabled()
        rel_boxes.nth(0).check()
        rel_boxes.nth(1).check()
        expect(page.get_by_test_id("relation-selected-count")).to_have_text("已勾选 2 / 5")

        _assert_no_page_h_overflow(page)
        apply_btn = page.get_by_test_id("material-apply")
        expect(apply_btn).to_be_enabled()
        apply_btn.scroll_into_view_if_needed()
        box = apply_btn.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= 391, f"apply button out of viewport: {box}"
        _run_axe(page, "material-v4-dark-390-edit", axe_src, "material-v4-dark-390-candidates.png")

        apply_btn.click()
        receipt = page.get_by_test_id("material-apply-receipt")
        expect(receipt).to_be_visible(timeout=20000)
        expect(receipt).to_contain_text("成功 2 条，失败 0 条")
        expect(page.get_by_test_id("relation-receipt-summary")).to_contain_text("关系：成功 2 条，失败 0 条")
        expect(page.get_by_test_id("relation-result-row")).to_have_count(2)
        expect(page.get_by_test_id("relation-selected-count")).to_have_text("已勾选 0 / 5")
        _assert_no_page_h_overflow(page)
        receipt.scroll_into_view_if_needed()
        _run_axe(page, "material-v4-dark-390-receipt", axe_src, "material-v4-dark-390-receipt.png")

        view_req = receipt.get_by_test_id("material-view-requirement").first
        req_id = view_req.get_attribute("data-req-id") or ""
        assert req_id
        req_items = api.get("/api/v2/requirements")["data"]["items"]
        item = next((it for it in req_items if it["id"] == req_id), None)
        assert item is not None and "支持深色窄屏验收导出" in item["description"]

        # source panel in requirement drawer at 390px dark
        view_req.click()
        req_drawer = page.get_by_test_id("req-drawer")
        expect(req_drawer).to_be_visible(timeout=15000)
        expect(page.locator("html")).to_have_attribute("data-theme", "jade")
        req_drawer.get_by_test_id("req-source-details").locator("summary").click()
        panel = req_drawer.get_by_test_id("material-source-panel")
        expect(panel.get_by_test_id("source-snapshot")).to_contain_text("星云离线导出报表")
        expect(panel.get_by_test_id("source-evidence-active")).to_have_text(q_req_1)
        expect(panel.get_by_test_id("source-evidence-secondary")).to_have_text(q_req_2)
        panel.get_by_test_id("source-evidence-jump").nth(1).click()
        expect(panel.get_by_test_id("source-evidence-active")).to_have_text(q_req_2)
        _assert_no_page_h_overflow(page)
        page.screenshot(path=str(SHOT_DIR / "material-v4-dark-390-source.png"), full_page=False)
        assert errors == [], errors
    finally:
        page.unroute("**/api/v2/ai/material/jobs", _job_created)
        context.close()


def test_a4_material_v5_modes_stats_and_skip(m7_page, m7_server) -> None:
    import sqlite3
    from datetime import datetime, timezone

    page, errors = m7_page
    base = m7_server["base_url"]
    api: ApiClientHelper = m7_server["api"]
    main_job_id, info = _seed_v4_material_job(m7_server, api)
    source_text = info["source_text"]

    main_res = api.get(f"/api/v2/ai/jobs/{main_job_id}")["data"]["result"]
    cands = main_res["candidates"]
    q_task = info["q_task"]
    ts = source_text.index(q_task)
    te = ts + len(q_task)
    cands.extend([
        {
            "candidate_id": "c_completed", "status": "accepted", "kind": "task", "title": "已完成首轮联调",
            "fact_role": "completed_progress", "origin": "explicit", "default_selected": False,
            "data": {"kind": "task", "title": "已完成首轮联调", "detail": "首轮联调已完成"},
            "evidence_quote": q_task, "evidence_start": ts, "evidence_end": te,
            "evidences": [{"evidence_id": "ev_local_done1", "quote": q_task, "start": ts, "end": te}],
            "reasons": [], "reason_codes": [],
        },
        {
            "candidate_id": "c_conflict", "status": "accepted", "kind": "task", "title": "冲突负责人候选",
            "origin": "explicit", "default_selected": False, "conflict_fields": ["owner"],
            "data": {"kind": "task", "title": "冲突负责人候选", "owner": "王五"},
            "evidence_quote": q_task, "evidence_start": ts, "evidence_end": te,
            "evidences": [{"evidence_id": "ev_local_conf1", "quote": q_task, "start": ts, "end": te}],
            "reasons": [{"code": "fact_conflict", "message": "负责人值冲突", "severity": "warning"}],
            "reason_codes": ["fact_conflict"],
        },
    ])
    main_res.update({
        "extraction_mode": "balanced", "document_type": "requirement", "do_infer_risk": False,
        "document_summary": "需求讨论摘要：包含离线导出报表需求。",
        "triage": {
            "document_type": "requirement", "label": "需求", "document_type_label": "需求",
            "extract_enabled": True, "document_summary": "需求讨论摘要：包含离线导出报表需求。",
        },
        "relevance": {"enabled": True, "skipped": False, "total": 4, "kept": 3, "filtered_out": 1},
        "dedup": {"before": 7, "after": 5, "merged": 2, "attempted": True},
        "enrich": {"attempted": True, "batches": 1, "candidates_enriched": 3, "fields_applied": 6, "fields_rejected": 1},
    })

    skip_summary = "知识分享摘要：围绕最佳实践与方法论展开的经验交流，不含明确项目行动项。"
    skip_job_id = f"job_ks_{uuid.uuid4().hex[:8]}"
    skip_res = {
        "status": "succeeded", "job_id": skip_job_id, "text": source_text,
        "extraction_mode": "high_recall", "document_type": "knowledge_sharing",
        "document_summary": skip_summary, "candidates": [], "rejected_candidates": [], "relations": [],
        "triage": {
            "document_type": "knowledge_sharing", "label": "知识分享", "extract_enabled": False,
            "skip_reason": "knowledge_sharing_summary_only", "document_summary": skip_summary,
        },
        "relevance": {
            "enabled": False, "skipped": True, "skip_reason": "knowledge_sharing_summary_only",
            "total": 3, "kept": 0, "filtered_out": 0,
        },
    }

    now_iso = datetime.now(timezone.utc).isoformat()
    db_path = Path(m7_server["state_dir"]) / "db" / "board.sqlite3"
    conn = sqlite3.connect(db_path, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("UPDATE job_queue SET result_json = ? WHERE id = ?", (json.dumps(main_res, ensure_ascii=False), main_job_id))
        conn.execute(
            "INSERT INTO ai_usage_ledger (id, job_id, provider, model, purpose, status, prompt_tokens, completion_tokens, estimated_cost_yuan, actual_cost_yuan, created_at, updated_at) "
            "VALUES (?, ?, 'local', 'fake-test', 'material_extract', 'settled', 120, 30, 0.004, 0.004, ?, ?)",
            (f"led_{uuid.uuid4().hex[:10]}", main_job_id, now_iso, now_iso),
        )
        conn.execute(
            "INSERT INTO job_queue (id, kind, payload_json, status, run_at, progress, progress_message, result_json, created_at, updated_at) "
            "VALUES (?, 'ai.material', '{}', 'succeeded', ?, 1.0, '整理完成', ?, ?, ?)",
            (skip_job_id, now_iso, json.dumps(skip_res, ensure_ascii=False), now_iso, now_iso),
        )
        conn.commit()
    finally:
        conn.close()

    planned = [main_job_id, skip_job_id, main_job_id]
    posted_bodies: list[dict] = []

    def _job_created(route):
        body = route.request.post_data_json or {}
        posted_bodies.append(body)
        jid = planned.pop(0)
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"data": {"job_id": jid, "status": "succeeded"}}),
        )

    page.route("**/api/v2/ai/material/jobs", _job_created)
    try:
        page.goto(base + "/ai/material")
        expect(page.get_by_test_id("material-extraction-mode")).to_have_count(0)
        expect(page.get_by_test_id("material-document-type")).to_have_value("")
        expect(page.get_by_test_id("material-do-infer-risk")).not_to_be_checked()

        page.get_by_test_id("material-text").fill(source_text)
        page.get_by_test_id("material-start").click()
        page.get_by_test_id("confirm-analysis").click()
        expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=20000)

        assert posted_bodies[0]["extraction_mode"] == "balanced"
        assert posted_bodies[0].get("document_type") is None
        assert posted_bodies[0]["do_infer_risk"] is False
        assert posted_bodies[0]["force_extract"] is False

        # stats and token/cost from job without extra requests
        page.get_by_test_id("view-original").click()
        page.get_by_text("分析详情", exact=True).click()
        stats_bar = page.get_by_test_id("material-stage-stats")
        page.get_by_text("阶段统计", exact=True).click()
        expect(stats_bar).to_be_visible()
        expect(stats_bar.locator('[data-stat="relevance"]')).to_contain_text("保留 3/4 · 滤除 1")
        expect(stats_bar.locator('[data-stat="dedup"]')).to_contain_text("7→5（合并 2）")
        expect(stats_bar.locator('[data-stat="enrich"]')).to_contain_text("3 项 / 6 字段")
        expect(page.get_by_test_id("material-token-usage")).to_contain_text("本次 tokens 150")
        expect(page.get_by_test_id("material-token-usage")).to_contain_text("¥0.004")
        expect(page.get_by_test_id("material-doctype-tag")).to_contain_text("需求")

        page.keyboard.press("Escape")
        expect(page.locator(".ui-drawer-panel")).to_have_count(0)
        expect(page.get_by_test_id("material-apply")).to_contain_text("(0)")
        operation = page.get_by_test_id("operation-filter")
        operation.select_option("update")
        expect(page.locator('[data-cid="c_req_upd"]')).to_be_visible()
        expect(page.locator('[data-cid="c_req_new"]')).to_have_count(0)
        operation.select_option("")
        for cid in ("c_completed", "c_risk_inf", "c_conflict", "c_req_upd"):
            expect(page.locator(f'[data-cid="{cid}"]')).to_have_attribute("data-decision", "pending")
        page.locator('[data-cid="c_completed"]').get_by_test_id("card-detail").click()
        expect(page.get_by_test_id("material-decision-drawer-body")).to_contain_text("已完成进展")
        page.keyboard.press("Escape")
        expect(page.locator(".ui-drawer-panel")).to_have_count(0)
        expect(page.locator('[data-cid="c_req_new"]')).not_to_contain_text("AI 建议")

        # 仅手动采纳勾选项
        page.locator('[data-cid="c_req_new"]').get_by_test_id("decision-accept").click()
        page.locator('[data-cid="c_task_new"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("material-apply")).to_contain_text("(2)")
        page.get_by_test_id("tab-all").click()
        page.locator('[data-cid="c_req_new"]').get_by_test_id("decision-reject").click()
        expect(page.get_by_test_id("material-apply")).to_contain_text("(1)")
        page.locator('[data-cid="c_req_new"]').get_by_test_id("decision-accept").click()
        expect(page.get_by_test_id("material-apply")).to_contain_text("(2)")
        expect(page.locator('[data-cid="c_risk_inf"]')).to_have_attribute("data-decision", "pending")

        # relation area hides candidate/evidence hashes, shows business titles and 出处N
        rel_panel = page.get_by_test_id("relation-confirm")
        rel_text = rel_panel.inner_text()
        assert "c_req_new" not in rel_text and "c_task_new" not in rel_text and "ev_" not in rel_text, rel_text
        expect(rel_panel.get_by_test_id("relation-evidence").first).to_contain_text("出处")
        first_ep_title = page.locator(".rel-endpoints").first.get_attribute("title") or ""
        assert "c_task_new" in first_ep_title, first_ep_title

        # knowledge sharing auto skip -> document_summary + force extract entry
        page.get_by_test_id("back-to-import").click()
        page.get_by_test_id("material-text").fill(source_text)
        page.get_by_text("更多选项").click()
        page.get_by_test_id("material-document-type").select_option("knowledge_sharing")
        page.get_by_test_id("material-do-infer-risk").check()
        page.get_by_test_id("material-start").click()
        page.get_by_test_id("confirm-analysis").click()
        skip_card = page.get_by_test_id("material-skip-summary")
        expect(skip_card).to_be_visible(timeout=20000)
        expect(page.get_by_test_id("document-summary")).to_have_text(skip_summary)
        page.get_by_test_id("view-original").click()
        page.get_by_text("分析详情", exact=True).click()
        page.get_by_text("阶段统计", exact=True).click()
        expect(stats_bar.locator('[data-stat="relevance"]')).to_contain_text("已跳过")
        page.keyboard.press("Escape")
        expect(page.locator(".ui-drawer-panel")).to_have_count(0)
        assert posted_bodies[1]["extraction_mode"] == "balanced"
        assert posted_bodies[1]["document_type"] == "knowledge_sharing"
        assert posted_bodies[1]["do_infer_risk"] is True

        force_btn = page.get_by_test_id("material-force-extract")
        expect(force_btn).to_be_enabled()
        force_btn.click()
        page.get_by_test_id("confirm-analysis").click()
        expect(skip_card).to_have_count(0, timeout=20000)
        expect(page.get_by_test_id("material-apply")).to_contain_text("(2)")
        assert posted_bodies[2]["force_extract"] is True
        assert errors == [], errors
    finally:
        page.unroute("**/api/v2/ai/material/jobs", _job_created)


def test_d_drawer_ai_deep_precheck_selective_apply(m7_page, m7_server) -> None:
    page, errors = m7_page
    base = m7_server["base_url"]
    risk_id = m7_server["risk"]["id"]

    ai_calls: list[str] = []
    page.on("request", lambda r: ai_calls.append(r.url) if r.method == "POST" and "/api/v2/ai/" in r.url else None)

    page.goto(base + f"/board?rec=risk:{risk_id}")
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


def test_f_reports_generate_send_and_delete(m7_page, m7_server) -> None:
    import socketserver
    import threading

    page, errors = m7_page
    base = m7_server["base_url"]
    api = m7_server["api"]

    delivered: list[bytes] = []

    class SmtpHandler(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"220 localhost ESMTP\r\n")
            self.wfile.flush()
            body: list[bytes] = []
            in_data = False
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                if in_data:
                    if line in (b".\r\n", b".\n"):
                        delivered.append(b"".join(body))
                        body = []
                        in_data = False
                        self.wfile.write(b"250 OK\r\n")
                    else:
                        body.append(line[1:] if line.startswith(b"..") else line)
                else:
                    cmd = line.decode("utf-8", errors="ignore").strip().upper()
                    if cmd == "DATA":
                        in_data = True
                        self.wfile.write(b"354 End data with <CRLF>.<CRLF>\r\n")
                    elif cmd == "QUIT":
                        self.wfile.write(b"221 Bye\r\n")
                        self.wfile.flush()
                        break
                    else:
                        self.wfile.write(b"250 localhost\r\n")
                self.wfile.flush()

    smtp_server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), SmtpHandler)
    smtp_server.daemon_threads = True
    smtp_thread = threading.Thread(target=smtp_server.serve_forever, daemon=True)
    smtp_thread.start()

    try:
        page.goto(base + "/reports")
        expect(page.locator("h1", has_text="周报中心")).to_be_visible()
        expect(page.locator(".rep-v1-page .rep-card")).to_have_count(2)
        expect(page.locator(".app-shell")).to_have_count(0)
        expect(page.get_by_test_id("gen-mode-ai")).to_have_count(0)
        expect(page.get_by_test_id("eml-compose-btn")).to_have_count(0)
        expect(page.get_by_test_id("report-date")).to_have_value(re.compile(r"^\d{4}-\d{2}-\d{2}$"))

        downloads: list[object] = []
        page.on("download", lambda dl: downloads.append(dl))
        expect(page.locator(".new-run-badge")).to_have_count(0)
        unique_date = (TODAY + timedelta(days=31)).isoformat()
        page.get_by_test_id("report-date").fill(unique_date)
        expect(page.get_by_test_id("generate-weekly-btn")).to_be_enabled()

        page.get_by_test_id("generate-weekly-btn").click()
        gen_dialog = page.get_by_test_id("generate-dialog")
        gen_panel = page.get_by_role("dialog", name="生成周报")
        expect(gen_dialog).to_be_visible()
        expect(gen_dialog).to_contain_text(unique_date)
        expect(gen_dialog).to_have_attribute("aria-busy", "false")
        gen_panel.get_by_role("button", name="取消", exact=True).click()
        expect(gen_panel).to_be_hidden()

        gen_url_pattern = "**/api/v2/reports/runs/*/generate"

        def fail_generate_once(route) -> None:
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({"error": {"code": "mock_generate_failed", "message": "模拟 AI 服务暂不可用"}, "data": None, "revision": 0}),
            )

        page.route(gen_url_pattern, fail_generate_once)
        page.get_by_test_id("generate-weekly-btn").click()
        page.get_by_test_id("generate-confirm-btn").click()
        expect(page.get_by_test_id("generate-error")).to_contain_text("模拟 AI 服务暂不可用", timeout=15000)
        expect(gen_panel).to_be_visible()
        expect(page.locator(".gen-card [role='alert']")).to_have_count(0)
        page.unroute(gen_url_pattern, fail_generate_once)

        held_routes: list = []

        def hold_generate(route) -> None:
            held_routes.append(route)

        page.route(gen_url_pattern, hold_generate)
        page.get_by_test_id("generate-retry-btn").click()
        expect(gen_dialog).to_have_attribute("aria-busy", "true")
        expect(gen_dialog).to_contain_text("正在生成周报，请稍候…")
        expect(gen_dialog).to_contain_text(unique_date)
        expect(gen_panel.locator(".ui-close-btn")).to_be_hidden()
        page.keyboard.press("Escape")
        page.mouse.click(5, 5)
        expect(gen_panel).to_be_visible()
        deadline = time.monotonic() + 10
        while not held_routes and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        assert len(held_routes) == 1
        assert held_routes[0].request.post_data_json == {"use_ai": True, "approve_external": True}
        held_routes[0].continue_()
        page.unroute(gen_url_pattern, hold_generate)

        expect(gen_panel).to_be_hidden(timeout=90000)
        expect(page.get_by_text("周报已生成", exact=True)).to_be_visible(timeout=10000)
        page.wait_for_timeout(500)
        assert downloads == [], "生成成功不应自动下载"

        rows = page.locator('.rep-table tbody tr[data-run-id]')
        row = rows.filter(has_text=unique_date)
        expect(row).to_be_visible()
        expect(page.locator(".rep-table th")).to_have_text(["汇报日期", "生成时间", "操作"])
        expect(row.locator(".rep-status, .status-cell")).to_have_count(0)
        run_id = str(row.get_attribute("data-run-id"))
        new_badge = page.get_by_test_id(f"new-run-{run_id}")
        expect(new_badge).to_be_visible()
        expect(new_badge).to_have_attribute("aria-label", "新周报，尚未下载或发送")
        expect(page.locator(".new-run-badge")).to_have_count(1)

        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        for action_testid in (
            f"preview-run-{run_id}",
            f"download-run-{run_id}",
            f"email-run-{run_id}",
            f"delete-run-{run_id}",
        ):
            box = page.get_by_test_id(action_testid).bounding_box()
            assert box and box["height"] >= 44 and box["x"] + box["width"] <= 390, box
        action_boxes = [btn.bounding_box() for btn in row.locator(".rep-action-btn").all()]
        assert all(action_boxes)
        for i, first in enumerate(action_boxes):
            for second in action_boxes[i + 1 :]:
                overlap_x = min(first["x"] + first["width"], second["x"] + second["width"]) - max(first["x"], second["x"])
                overlap_y = min(first["y"] + first["height"], second["y"] + second["height"]) - max(first["y"], second["y"])
                assert overlap_x <= 0 or overlap_y <= 0, (first, second)
        badge_box = new_badge.bounding_box()
        assert badge_box and badge_box["x"] + badge_box["width"] <= 390, badge_box
        page.set_viewport_size({"width": 1440, "height": 900})

        with page.context.expect_page(timeout=20000) as preview_info:
            page.get_by_test_id(f"preview-run-{run_id}").click()
        preview_page = preview_info.value
        preview_page.wait_for_load_state("load")
        assert f"/api/v2/reports/runs/{run_id}/html" in preview_page.url
        expect(preview_page.locator("h1#title1")).to_be_visible()
        expect(preview_page.locator("#page")).to_have_text("1 / 2")
        preview_page.locator("footer").hover()
        preview_page.locator("#next").click()
        expect(preview_page.locator("#page")).to_have_text("2 / 2")
        expect(preview_page.locator("#title2")).to_be_visible()
        preview_page.close()
        expect(new_badge).to_be_visible()

        page.get_by_test_id(f"email-run-{run_id}").click()
        send_panel = page.get_by_role("dialog", name="发送周报邮件")
        expect(send_panel).to_be_visible()
        page.get_by_test_id("send-cancel-btn").click()
        expect(send_panel).to_be_hidden()
        expect(new_badge).to_be_visible()

        page.reload()
        expect(new_badge).to_be_visible()
        assert page.evaluate("JSON.parse(localStorage.getItem('tm2.reports.newRunIds') || '[]')") == [run_id]

        artifact_url = f"/api/v2/reports/runs/{run_id}/artifacts"
        artifacts = api.get(artifact_url)["data"]["items"]
        assert artifacts, "定稿后应有可下载产物"

        with page.expect_download(timeout=20000) as dl_info:
            page.get_by_test_id(f"download-run-{run_id}").click()
        download = dl_info.value
        assert download.suggested_filename.endswith(".html")
        assert b"<html" in Path(str(download.path())).read_bytes().lower()[:200]
        expect(new_badge).to_have_count(0)

        # 草稿不进入清单；定稿清单按后端顺序最多显示 10 份
        draft = api.req("POST", "/api/v2/reports/runs", {"report_date": (TODAY + timedelta(days=90)).isoformat()}, ok=(201,))["data"]
        base_filler = TODAY - timedelta(days=120)
        filler_ids = []
        for i in range(11):
            created = api.req(
                "POST", "/api/v2/reports/runs", {"report_date": (base_filler + timedelta(days=i)).isoformat()}, ok=(201,)
            )["data"]
            api.req("POST", f"/api/v2/reports/runs/{created['id']}/finalize", {}, rev=created["revision"])
            filler_ids.append(created["id"])
        page.reload()
        expect(page.locator('.rep-table tbody tr[data-run-id]')).to_have_count(10)
        shown_ids = page.locator('.rep-table tbody tr[data-run-id]').evaluate_all("rows => rows.map(r => r.dataset.runId)")
        assert run_id in shown_ids and draft["id"] not in shown_ids
        assert filler_ids[0] not in shown_ids

        # 配置本机 SMTP 与授权名单后，行内直接发送
        api.req(
            "PUT",
            "/api/v2/settings/smtp",
            {
                "host": "127.0.0.1",
                "port": smtp_server.server_address[1],
                "security": "none",
                "user": "noreply@example.com",
                "from_addr": "noreply@example.com",
                "authorized_recipients": ["boss@example.com"],
            },
        )
        row = page.locator(f'tr[data-run-id="{run_id}"]')
        page.get_by_test_id(f"email-run-{run_id}").click()
        dialog = page.get_by_role("dialog", name="发送周报邮件")
        expect(dialog).to_be_visible()
        expect(page.get_by_test_id("send-recipients")).to_have_value("boss@example.com")
        expect(page.get_by_test_id("send-confirm-check")).to_have_count(0)

        page.get_by_test_id("send-recipients").fill("stranger@example.com")
        page.get_by_test_id("send-confirm-btn").click()
        expect(page.get_by_test_id("send-error")).to_contain_text("授权名单", timeout=15000)
        expect(page.get_by_test_id("send-confirm-btn")).to_be_enabled()

        page.get_by_test_id("send-recipients").fill("boss@example.com")
        page.get_by_test_id("send-confirm-btn").click()
        expect(dialog).to_be_hidden(timeout=30000)
        expect(page.get_by_text("周报邮件已发送", exact=True)).to_be_visible(timeout=10000)
        assert len(delivered) == 1 and b"boss@example.com" in delivered[0]

        # 删除二次确认并刷新清单
        page.get_by_test_id(f"delete-run-{run_id}").click()
        del_dialog = page.get_by_role("dialog", name="删除周报")
        expect(del_dialog).to_contain_text(unique_date)
        page.get_by_test_id("delete-confirm-btn").click()
        expect(del_dialog).to_be_hidden(timeout=15000)
        expect(page.get_by_text("周报已删除", exact=True)).to_be_visible()
        expect(page.locator(f'tr[data-run-id="{run_id}"]')).to_have_count(0)
        assert page.request.get(f"{base}/api/v2/reports/runs/{run_id}").status == 404
        assert errors == [], errors
    finally:
        smtp_server.shutdown()
        smtp_server.server_close()
        smtp_thread.join(timeout=5)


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
        page.get_by_test_id("confirm-analysis").click()
        expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=45000)
        _run_axe(page, "/ai/material", axe_src, "material.png")

        page.goto(base + "/reports")
        page.locator(".rep-v1-page .rep-card").first.wait_for()
        expect(page.locator(".rep-v1-page .rep-card")).to_have_count(2)
        page.get_by_test_id("report-date").fill((TODAY + timedelta(days=40)).isoformat())
        page.wait_for_timeout(300)
        _run_axe(page, "/reports", axe_src, "reports.png")

        for key in ("appearance", "ai", "smtp", "reminders", "stakeholders", "data", "knowledge", "diagnostics"):
            page.goto(base + f"/settings?tab={key}")
            expect(page.locator(".settings-content")).to_be_visible()
            page.wait_for_timeout(500)
            _run_axe(page, f"/settings?tab={key}", axe_src, f"settings-{key}.png")

        page.goto(base + "/requirements")
        expect(page.locator("h1", has_text="需求管理")).to_be_visible()
        _run_axe(page, "/requirements", axe_src, "requirements.png")
    finally:
        context.close()

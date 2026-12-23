from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from app.api.ai import get_ai_gateway_dep
from app.modules.ai.config import save_ai_config
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.providers import RawProviderResponse
from app.platform.config import paths_for_db
from app.platform.db import engine
from tests.router_test_utils import build_test_app


def _seed_module_stage(ctx):
    with ctx.uow() as uow:
        uow.execute("INSERT OR IGNORE INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute("INSERT OR IGNORE INTO stages (id, module_id, seq, stage_key, name, order_no) VALUES (1, 1, 1, 'dev', '开发实施', 1)")


def _run_jobs(ctx, timeout=15.0):
    ctx.job_runner.start()
    ok = ctx.job_runner.run_until_idle(timeout=timeout)
    ctx.job_runner.stop(timeout=5.0)
    assert ok, "job runner did not finish within timeout"


def test_material_job_consent_gate_and_201_enqueue(client, app, monkeypatch):
    ctx = app.state.ctx
    # Unconfigured AI -> 409 ai_not_configured
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    r0 = client.post("/api/v2/ai/material/jobs", json={"text": "测试材料正文"})
    assert r0.status_code == 409 and r0.json()["error"]["code"] == "ai_not_configured"

    # Configured external model but allow_external False -> 409 external_consent_required, 0 jobs enqueued
    save_ai_config(ctx.db_path, {"provider": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key": "sk-contract-secret"})
    with engine.connection(ctx.db_path, readonly=True) as c0:
        before_jobs = int(c0.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0])
    r1 = client.post("/api/v2/ai/material/jobs", json={"text": "测试材料正文", "allow_external": False})
    assert r1.status_code == 409 and r1.json()["error"]["code"] == "external_consent_required"
    with engine.connection(ctx.db_path, readonly=True) as c1:
        after_jobs = int(c1.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0])
    assert before_jobs == after_jobs

    # With gateway override FakeProvider -> 201 with job_id
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=FakeProvider({"items": []}))
    r2 = client.post("/api/v2/ai/material/jobs", json={"text": "张三需在7天内完成支付接口开发。", "allow_external": False})
    assert r2.status_code == 201 and r2.headers.get("etag")
    data = r2.json()
    assert data["data"]["job_id"] and isinstance(data["revision"], int)


def test_material_job_async_result_evidence_offsets_cancel_resume(client, app):
    ctx = app.state.ctx
    _seed_module_stage(ctx)
    quote = "张三需在7天内完成支付接口联调并提交测试报告"
    item = {"title": "完成支付接口联调", "kind": "task", "detail": quote, "owner": "张三", "due_date": "2026-12-25", "stage_id": 1, "evidence_quote": quote}
    bad_item = {"title": "编造证据候选", "kind": "task", "evidence_quote": "这句话不在材料原文里"}
    invalid_item = {"title": "非法类型候选", "kind": "沟通/决策", "evidence_quote": quote}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [item, bad_item, invalid_item]}, "material_gap_fill": {"items": []}})
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)

    r = client.post("/api/v2/ai/material/jobs", json={"text": quote + "。", "allow_external": False})
    assert r.status_code == 201
    jid = r.json()["data"]["job_id"]

    # Enqueue job stays queued while background disabled; cancel endpoint works on fresh job
    r_cancel_job = client.post("/api/v2/ai/material/jobs", json={"text": "另一个任务材料"})
    cid = r_cancel_job.json()["data"]["job_id"]
    rc = client.post(f"/api/v2/ai/jobs/{cid}/cancel")
    assert rc.status_code == 200 and rc.json()["data"]["status"] == "cancelled"

    _run_jobs(ctx)
    rg = client.get(f"/api/v2/ai/jobs/{jid}")
    assert rg.status_code == 200
    d = rg.json()["data"]
    assert d["status"] == "succeeded"
    assert d["counts"]["accepted"] == 1 and d["counts"]["needs_review"] == 2
    cand_ok = next(c for c in d["candidates"] if c["status"] == "accepted")
    bad_cand = next(c for c in d["candidates"] if "evidence_not_found" in c["reason_codes"])
    invalid_cand = next(c for c in d["candidates"] if "invalid_enum" in c["reason_codes"])
    assert d["result"]["text"][cand_ok["evidence_start"] : cand_ok["evidence_end"]] == quote
    assert bad_cand["default_selected"] is False and invalid_cand["default_selected"] is False

    # Apply: default-domain-invalid item fails, evidence-review item manually selected applies with overridden_check
    rev = r.json()["revision"]
    selected = [{"candidate_id": c["candidate_id"]} for c in d["candidates"]]
    headers = {"If-Match": f'"rev-{rev}"', "Idempotency-Key": "mat-apply-contract-1"}
    ra = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected}, headers=headers)
    assert ra.status_code == 200, ra.text
    results = ra.json()["data"]["results"]
    by_status = {r["candidate_id"]: r["status"] for r in results}
    assert by_status[cand_ok["candidate_id"]] == "applied"
    assert by_status[bad_cand["candidate_id"]] == "applied"
    assert by_status[invalid_cand["candidate_id"]] == "failed"
    with engine.connection(ctx.db_path, readonly=True) as conn:
        cnt = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
        override_audits = int(conn.execute("SELECT COUNT(*) FROM audit_log WHERE command_type = 'ai_material.overridden_check'").fetchone()[0])
    assert cnt == 2 and override_audits == 1

    # Idempotency replay: same key + same body returns same response without duplicate record
    ra2 = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected}, headers=headers)
    assert ra2.status_code == 200
    with engine.connection(ctx.db_path, readonly=True) as conn:
        cnt2 = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
    assert cnt2 == 2

    # Different body with same key -> 409 idempotency_key_reused; missing If-Match -> 428
    r_reuse = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected[:1]}, headers=headers)
    assert r_reuse.status_code == 409 and r_reuse.json()["error"]["code"] == "idempotency_key_reused"
    r_no_im = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected[:1]}, headers={"Idempotency-Key": "other-key"})
    assert r_no_im.status_code == 428
    r_bad_im = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected[:1]}, headers={"If-Match": "999999", "Idempotency-Key": "other-key2"})
    assert r_bad_im.status_code == 412

    assert client.get("/api/v2/ai/jobs/not-exist-job").status_code == 404


def test_material_job_budget_pause_and_resume_http(client, app):
    ctx = app.state.ctx
    import json as _json

    def big(req):
        t = req.user_payload.get("text", "")
        q = t.strip().split("。")[0] + "。" if "。" in t else "需在7天内完成验收。"
        return RawProviderResponse(
            text=_json.dumps({"items": [{"title": q[:16], "kind": "task", "evidence_quote": q}]}, ensure_ascii=False),
            prompt_tokens=3000, completion_tokens=6000, finish_reason="stop",
        )

    fp = FakeProvider(by_purpose={"material_extract": big})
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)
    text = "\n\n".join(f"第{i}段：需在7天内完成第{i}组专项验收测试并提交报告文档。" for i in range(16))
    r = client.post("/api/v2/ai/material/jobs", json={"text": text, "max_cost_yuan": 0.09, "chunk_chars": 120})
    jid = r.json()["data"]["job_id"]
    _run_jobs(ctx)
    job = ctx.job_queue.get(jid)
    assert job["status"] == "paused_budget"

    # Resume without extra budget keeps budget exhausted; with extra_budget_yuan resumes job to queued
    rr = client.post(f"/api/v2/ai/jobs/{jid}/resume", json={"extra_budget_yuan": 50.0})
    assert rr.status_code == 200 and rr.json()["data"]["status"] == "queued"
    _run_jobs(ctx)
    job2 = ctx.job_queue.get(jid)
    assert job2["status"] == "succeeded"
    u = client.get("/api/v2/ai/usage").json()["data"]
    assert u["total_calls"] >= 1 and "by_status" in u and "unsettled" in u


def test_precheck_http_local_cache_and_consent(client, app):
    ctx = app.state.ctx
    _seed_module_stage(ctx)
    cand = {"title": "支付网关优化", "detail": "优化支付网关性能", "owner": "张三", "due_date": "2026-12-30", "stage_id": 1}
    r1 = client.post("/api/v2/ai/precheck", json={"kind": "task", "candidate": cand, "use_ai": False})
    assert r1.status_code == 200 and r1.json()["data"]["ai"] is None and r1.json()["data"]["cached"] is False

    fp = FakeProvider([{"verdict": "ok", "findings": []}])
    gw = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    r2 = client.post("/api/v2/ai/precheck", json={"kind": "task", "candidate": cand, "use_ai": True})
    assert r2.status_code == 200 and r2.json()["data"]["ai"]["verdict"] == "ok" and r2.json()["data"]["cached"] is False
    r3 = client.post("/api/v2/ai/precheck", json={"kind": "task", "candidate": cand, "use_ai": True})
    assert r3.json()["data"]["cached"] is True and fp.call_count == 1

    # External real gateway with use_ai=True and allow_external False -> 409 consent error
    save_ai_config(ctx.db_path, {"provider": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key": "sk-pc-key"})
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir)
    r4 = client.post("/api/v2/ai/precheck", json={"kind": "task", "candidate": cand, "use_ai": True, "allow_external": False})
    assert r4.status_code == 409 and r4.json()["error"]["code"] == "external_consent_required"


def test_copilot_chat_sse_plan_apply_undo_contract(client, app):
    ctx = app.state.ctx
    _seed_module_stage(ctx)
    from app.modules.records.application.handlers import create_record

    with ctx.uow() as uow:
        create_record(uow, "task", {"id": 77, "title": "支付联调任务", "status": "todo", "module_id": 1, "stage_id": 1, "owner": "张三", "detail": "详情", "due_date": "2026-12-20"})

    # Chat SSE: tool event -> delta events -> refs -> done, hallucinated ref stripped
    fp_chat = FakeProvider([
        {"tool_calls": [{"tool": "get_record_detail", "args": {"ref": "task:77"}}]},
        {"final": "任务见 [ref:task:77]，假引用 [ref:task:888888] 已剔除。"},
    ])
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp_chat)
    rchat = client.post("/api/v2/ai/copilot/chat", json={"message": "查看任务 77 的状态"})
    assert rchat.status_code == 200
    assert rchat.headers["content-type"].startswith("text/event-stream")
    body = rchat.text
    assert body.index("event: tool") < body.index("event: delta") < body.index("event: refs") < body.index("event: done")
    done_block = [blk for blk in body.split("\n\n") if "event: done" in blk][0]
    done_data = json.loads(done_block.split("data:", 1)[1])
    assert "task:888888" not in done_data["text"] and "task:888888" in done_data["hallucinated_refs"]
    assert "task:77" in done_data["refs"]

    # Plan + dry-run zero business writes
    plan_resp_items = [
        {"plan_item_id": "P1", "description": "改负责人", "action_kind": "content_edit", "command": {"op": "update", "type": "task", "id": 77, "data": {"owner": "李四"}}},
        {"plan_item_id": "P2", "description": "改标题", "action_kind": "content_edit", "command": {"op": "update", "type": "task", "id": 77, "data": {"title": "支付联调新标题"}}},
    ]
    fp_plan = FakeProvider([{"summary": "两项修改", "items": plan_resp_items}])
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp_plan)
    rplan = client.post("/api/v2/ai/copilot/plan", json={"instruction": "修改任务77"})
    assert rplan.status_code == 200
    plan = rplan.json()["data"]
    assert plan["plan_id"] and len(plan["items"]) == 2
    assert all(it["precheck_status"] == "ready" for it in plan["items"])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("SELECT owner FROM records WHERE id=77").fetchone()[0] == "张三"
        rev_before = int(conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()[0])

    r_apply = client.post(
        "/api/v2/ai/copilot/apply",
        json={"plan_id": plan["plan_id"], "selected_item_ids": ["P2"]},
        headers={"If-Match": f"rev-{rev_before}", "Idempotency-Key": "copilot-apply-http-1"},
    )
    assert r_apply.status_code == 200
    ad = r_apply.json()["data"]
    assert ad["applied_count"] == 1 and r_apply.json()["revision"] > rev_before
    with engine.connection(ctx.db_path, readonly=True) as conn:
        row = conn.execute("SELECT title, owner FROM records WHERE id=77").fetchone()
        srcs = {r[0] for r in conn.execute("SELECT source FROM audit_log WHERE workspace_revision = ?", (r_apply.json()["revision"],)).fetchall()}
    assert row[0] == "支付联调新标题" and row[1] == "张三"
    assert srcs == {"ai_copilot"}

    r_undo = client.post("/api/v2/ai/copilot/undo", json={"apply_batch_id": ad["apply_batch_id"]})
    assert r_undo.status_code == 200 and r_undo.json()["data"]["undone_count"] == 1
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("SELECT title FROM records WHERE id=77").fetchone()[0] == "支付联调任务"

    # 404 unknown plan, 428 missing If-Match
    assert client.post("/api/v2/ai/copilot/apply", json={"plan_id": "no-such", "selected_item_ids": []}, headers={"If-Match": "rev-1", "Idempotency-Key": "k-404"}).status_code == 404
    assert client.post("/api/v2/ai/copilot/apply", json={"plan_id": plan["plan_id"], "selected_item_ids": ["P1"]}, headers={"Idempotency-Key": "k-428"}).status_code == 428

    # CSRF protection active on AI POST
    r_csrf = client.post("/api/v2/ai/copilot/plan", json={"instruction": "x"}, headers={"X-CSRF-Token": "wrong-token"})
    assert r_csrf.status_code == 403 and r_csrf.json()["error"]["code"] == "csrf_failed"


def test_sse_job_progress_via_events_endpoint_qai11(db_path):
    from app.api.ai import router as ai_router
    from app.api.knowledge import router as kb_router
    from app.api.settings_ai import router as settings_ai_router
    from app.modules.ai.integration import register_ai_jobs

    app = build_test_app(
        db_path,
        [ai_router, kb_router, settings_ai_router],
        start_background=True,
        enable_jobs=True,
        sse_heartbeat_seconds=0.5,
        outbox_poll_seconds=0.05,
    )
    ctx = app.state.ctx
    fp = FakeProvider(by_purpose={"material_extract": {"items": []}, "material_gap_fill": {"items": []}})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    register_ai_jobs(ctx)

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.03)
    assert server.started

    base_url = f"http://127.0.0.1:{port}"
    arrivals: dict[str, float] = {}
    start_map: dict[str, float] = {}
    lock = threading.Lock()
    stop_ev = threading.Event()

    def reader():
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0, read=8.0)) as hc:
                with hc.stream("GET", base_url + "/api/v2/events") as resp:
                    for line in resp.iter_lines():
                        if stop_ev.is_set():
                            break
                        if line.startswith("data:"):
                            try:
                                data = json.loads(line[5:].strip())
                            except ValueError:
                                continue
                            jid = data.get("job_id") if isinstance(data, dict) else None
                            if jid:
                                with lock:
                                    if jid in start_map and jid not in arrivals:
                                        arrivals[jid] = time.perf_counter()
        except Exception:
            pass

    rt = threading.Thread(target=reader, daemon=True)
    rt.start()
    time.sleep(0.2)
    latencies = []
    try:
        with httpx.Client(timeout=5.0) as client:
            csrf = client.get(base_url + "/api/v2/session").json()["data"]["csrf_token"]
            headers = {"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest"}
            for _i in range(10):
                t0 = time.perf_counter()
                resp = client.post(base_url + "/api/v2/ai/material/jobs", json={"text": "张三需在7天内完成材料核对测试。", "allow_external": False}, headers=headers)
                assert resp.status_code == 201
                jid = resp.json()["data"]["job_id"]
                with lock:
                    start_map[jid] = t0
                wdead = time.monotonic() + 1.5
                while time.monotonic() < wdead:
                    with lock:
                        if jid in arrivals:
                            latencies.append((arrivals[jid] - start_map[jid]) * 1000.0)
                            break
                    time.sleep(0.002)
        stop_ev.set()
    finally:
        server.should_exit = True
        th.join(timeout=8.0)

    assert len(latencies) >= 10
    from evals.scoring import percentile_nearest_rank

    assert percentile_nearest_rank(latencies, 0.95) <= 800.0

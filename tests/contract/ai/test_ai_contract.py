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


def _v5_seed_pool(ctx):
    from app.modules.requirements.application.service import save_requirement
    from app.modules.requirements.queries import list_requirement_links

    _seed_module_stage(ctx)
    with ctx.uow() as uow:
        for rid in ("Q7", "R1", "R2"):
            save_requirement(uow, {
                "id": rid, "module_id": 1, "title": f"需求{rid}", "requester": "张三",
                "proposed_at": "2026-12-01", "description": f"{rid} 原始描述",
                "status": "review", "version": "", "reason": "",
            }, list_requirement_links(uow.conn), create=True)
        save_requirement(uow, {
            "id": "R1", "module_id": 1, "title": "需求R1", "requester": "张三",
            "proposed_at": "2026-12-01", "description": "R1 原始描述",
            "status": "review", "version": "", "reason": "",
            "progress": [{"id": "initial", "date": "2026-12-01", "body": "R1 原始描述"}],
        }, [{"from": "R1", "to": "R2", "type": "contains"}], create=False)


def _v5_write_job(ctx, text: str, candidates: list[dict], relations: list | None = None, requested_kinds: list | None = None) -> str:
    jid = ctx.job_queue.enqueue("ai.material", {"text": text})
    result = {
        "status": "succeeded",
        "job_id": jid,
        "text": text,
        "prompt_version": "material_extract.v4",
        "requested_kinds": requested_kinds or ["requirement", "task", "risk", "agenda"],
        "candidates": candidates,
        "relations": relations or [],
    }
    with ctx.uow() as uow:
        uow.execute(
            "UPDATE job_queue SET status = 'succeeded', result_json = ? WHERE id = ?",
            (json.dumps(result, ensure_ascii=False), jid),
        )
    return jid


def _v5_cand(cid: str, kind: str, title: str, quote: str, pos: int, *, op: str = "create", origin: str = "explicit", data_extra: dict | None = None, default_selected: bool = True) -> dict:
    data = {"title": title, "kind": kind, **(data_extra or {})}
    evid = f"ev_{cid}"
    return {
        "candidate_id": cid,
        "kind": kind,
        "status": "accepted" if default_selected else "needs_review",
        "default_selected": default_selected,
        "operation": op,
        "origin": origin,
        "certainty": "confirmed",
        "title": title,
        "data": data,
        "evidence_quote": quote,
        "evidence_start": pos,
        "evidence_end": pos + len(quote),
        "evidences": [{"evidence_id": evid, "quote": quote, "start": pos, "end": pos + len(quote), "verified": True}],
        "reason_codes": [],
        "reasons": [],
    }


def test_v5_requirement_create_update_links_and_evidence_sources(client, app):
    ctx = app.state.ctx
    _v5_seed_pool(ctx)

    parts = [
        "新需求说明：系统必须支持离线批量导出，用户可一键导出全部项目。",
        "原句更新：Q7 的验收口径调整为支持十分钟内完成全量同步。",
        "任务甲：张三需在7天内完成导出接口开发。",
        "任务乙：李四需在9月1日前完成导出压测联调。",
        "风险说明：导出接口高并发下可能超时，需增加限流降级措施。",
    ]
    text = "\n".join(parts)
    offsets = {}
    cursor = 0
    for p in parts:
        offsets[p] = cursor
        cursor += len(p) + 1

    cands = [
        _v5_cand("c_req_new", "requirement", "离线批量导出需求", parts[0], offsets[parts[0]], data_extra={
            "statement": "支持离线批量导出", "user_story": "用户一键导出项目",
            "acceptance_criteria": ["支持全量数据"], "open_questions": ["单次导出上限是多少"],
            "module_id": 1, "requester": "王五", "priority": "P1",
        }),
        _v5_cand("c_req_upd", "requirement", "Q7 更新候选", parts[1], offsets[parts[1]], op="update", default_selected=False, data_extra={
            "target_requirement_id": "Q7", "statement": "支持十分钟内完成全量同步",
        }),
        _v5_cand("c_req_bad", "requirement", "提出人类型错误需求", parts[0], offsets[parts[0]], data_extra={
            "module_id": 1, "requester": 123, "statement": "无效提出人不应入库",
        }),
        _v5_cand("c_t1", "task", "完成导出接口开发", parts[2], offsets[parts[2]], data_extra={
            "stage_id": 1, "owner": "张三", "due_date": "2026-12-30",
        }),
        _v5_cand("c_t2", "task", "完成导出压测联调", parts[3], offsets[parts[3]], data_extra={
            "stage_id": 1, "owner": "李四", "due_date": "2027-09-01",
        }),
        _v5_cand("c_risk", "risk", "导出接口超时风险", parts[4], offsets[parts[4]], data_extra={
            "event": "导出接口超时", "cause": "高并发", "impact": "请求失败", "mitigation": "限流降级",
            "review_date": "2027-01-15", "module_id": 1,
        }),
    ]
    relations = [
        {"src": "c_t1", "dst": "c_t2", "type": "depends_on", "evidence_id": "ev_c_t1"},
        {"src": "c_t1", "dst": "c_req_new", "type": "realizes", "evidence_id": "ev_c_t1"},
        {"src": "c_risk", "dst": "requirement:Q7", "type": "affects", "evidence_id": "ev_c_risk"},
        {"src": "c_req_new", "dst": "requirement:Q7", "type": "depends_on", "evidence_id": "ev_c_req_new"},
        {"src": "c_t1", "dst": "c_risk", "type": "mitigates", "evidence_id": "ev_c_t1"},
        {"src": "c_t1", "dst": "task:999999", "type": "depends_on", "evidence_id": "ev_c_t1"},
        {"src": "c_t1", "dst": "c_req_bad", "type": "realizes", "evidence_id": "ev_c_t1"},
        {"src": "c_t1", "dst": "c_t2", "type": "conflicts_with", "evidence_id": "ev_c_t1"},
    ]
    jid = _v5_write_job(ctx, text, cands, relations)

    rev = int(client.get("/api/v2/session").json()["revision"])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        biz_date = conn.execute("SELECT business_date FROM workspace_meta WHERE id=1").fetchone()[0]

    selected = [
        {"candidate_id": c["candidate_id"], "overrides": {"title": "用户改后的导出开发标题", "owner": "王六"}}
        if c["candidate_id"] == "c_t1" else {"candidate_id": c["candidate_id"]}
        for c in cands
    ]
    headers = {"If-Match": f'"rev-{rev}"', "Idempotency-Key": "v5-full-apply-1"}
    r = client.post("/api/v2/ai/material/apply", json={"job_id": jid, "selected": selected, "relations": relations}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "data" in body and "revision" in body
    d = body["data"]
    assert d["applied_count"] == 5 and d["failed_count"] == 1, d
    by_cid_res = {x["candidate_id"]: x for x in d["results"]}
    assert by_cid_res["c_req_bad"]["status"] == "failed"
    assert "提出人" in by_cid_res["c_req_bad"]["error"]

    new_req_id = by_cid_res["c_req_new"]["id"]
    assert new_req_id == "Q8"
    assert by_cid_res["c_req_upd"]["id"] == "Q7"

    t1_id = by_cid_res["c_t1"]["id"]
    t2_id = by_cid_res["c_t2"]["id"]
    risk_id = by_cid_res["c_risk"]["id"]

    with engine.connection(ctx.db_path, readonly=True) as conn:
        q8 = conn.execute("SELECT title, requester, description, status, proposed_at FROM requirements WHERE id='Q8'").fetchone()
        assert q8 is not None and q8[1] == "王五" and q8[3] == "review" and q8[4] == biz_date
        for frag in ("支持离线批量导出", "用户故事：用户一键导出项目", "- 支持全量数据", "- 单次导出上限是多少"):
            assert frag in q8[2]
        q7 = conn.execute("SELECT title, description FROM requirements WHERE id='Q7'").fetchone()
        assert q7[0] == "Q7 更新候选" and "支持十分钟内完成全量同步" in q7[1]
        # 全池 requirement_links 保留旧 R1->R2 并新增 Q8->Q7 depends
        rlinks = {(row[0], row[1], row[2]) for row in conn.execute("SELECT src_id, dst_id, type FROM requirement_links").fetchall()}
        assert ("R1", "R2", "contains") in rlinks and ("Q8", "Q7", "depends") in rlinks
        # task-task depends 落 record_links
        deps = conn.execute("SELECT src_id, dst_id, type FROM record_links WHERE type='depends'").fetchall()
        assert any(int(row[0]) == t1_id and int(row[1]) == t2_id for row in deps)
        # requirement_record_links realizes / affects
        rrl = {(row[0], row[1], row[2], row[3]) for row in conn.execute("SELECT requirement_id, target_kind, target_id, type FROM requirement_record_links").fetchall()}
        assert ("Q8", "task", str(t1_id), "realizes") in rrl
        assert ("Q7", "risk", str(risk_id), "affects") in rrl
        assert conn.execute("SELECT COUNT(*) FROM requirement_record_links").fetchone()[0] == 2
        # 风险字段映射 description/action/due
        rd = conn.execute("SELECT description, action, due FROM risk_details WHERE record_id=?", (risk_id,)).fetchone()
        assert "导出接口超时" in rd[0] and "原因：高并发" in rd[0] and rd[1] == "限流降级" and rd[2] == "2027-01-15"
        # 快照保留 origin/certainty；应用与证据持久化
        app_row = conn.execute("SELECT target_id, candidate_snapshot FROM ai_material_applications WHERE job_id=? AND candidate_id='c_risk'", (jid,)).fetchone()
        assert app_row[0] == str(risk_id) and type(app_row[0]) is str
        snap = json.loads(app_row[1])
        assert snap["origin"] == "explicit" and snap["certainty"] == "confirmed"
        # overrides 合并后的 data / overrides / applied_data 均入快照，原 evidences 保留
        t_snap_row = conn.execute("SELECT candidate_snapshot FROM ai_material_applications WHERE job_id=? AND candidate_id='c_t1'", (jid,)).fetchone()
        t_snap = json.loads(t_snap_row[0])
        assert t_snap["data"]["title"] == "用户改后的导出开发标题" and t_snap["data"]["owner"] == "王六"
        assert t_snap["overrides"] == {"title": "用户改后的导出开发标题", "owner": "王六"}
        assert t_snap["applied_data"]["owner"] == "王六" and t_snap["applied_data"]["title"] == "用户改后的导出开发标题"
        assert t_snap["evidences"] == cands[3]["evidences"]
        # 本地预检通过前 data 的标题覆盖同样生效到实体
        t_row = conn.execute("SELECT title, owner FROM records WHERE id=?", (t1_id,)).fetchone()
        assert tuple(t_row) == ("用户改后的导出开发标题", "王六")
        app_cnt = int(conn.execute("SELECT COUNT(*) FROM ai_material_applications").fetchone()[0])
        ev_cnt = int(conn.execute("SELECT COUNT(*) FROM ai_material_evidences").fetchone()[0])
        assert app_cnt == 5 and ev_cnt == 5
        rev_ev_rows = conn.execute("SELECT link_kind, link_id, evidence_id FROM ai_material_relation_evidences").fetchall()
        assert len(rev_ev_rows) >= 4
        assert {r[0] for r in rev_ev_rows} == {"record_link", "requirement_link", "requirement_record_link"}
        req_rel_lid = next(r[1] for r in rev_ev_rows if r[0] == "requirement_link")
        assert str(req_rel_lid).startswith("req_link_")

    # 每个关系结果明确成功/失败
    rel_res = d["relation_results"]
    assert len(rel_res) >= 5 and all(r["status"] in ("applied", "failed") for r in rel_res)
    assert any(r["status"] == "failed" and r.get("error_code") == "mitigates_not_supported" for r in rel_res)
    assert any(r["status"] == "failed" and "未成功入库" in (r.get("error") or "") for r in rel_res)
    assert d["conflict_preview"] and d["relation_failed_count"] >= 3

    # 证据反查接口与包络
    rt = client.get(f"/api/v2/ai/material/sources/task/{t1_id}")
    assert rt.status_code == 200 and rt.json()["revision"] == body["revision"]
    tdata = rt.json()["data"]
    assert tdata["source_text"] == text and tdata["candidate_snapshot"]["candidate_id"] == "c_t1"
    assert tdata["evidences"][0]["evidence_id"] == "ev_c_t1"
    assert tdata["relation_evidences"] and tdata["relation_evidences"][0]["evidence_id"]
    assert text[tdata["evidences"][0]["start"] : tdata["evidences"][0]["end"]] == parts[2]
    rq = client.get("/api/v2/ai/material/sources/requirement/Q8")
    assert rq.status_code == 200 and rq.json()["data"]["candidate_snapshot"]["origin"] == "explicit"
    bad_kind = client.get("/api/v2/ai/material/sources/module/1")
    assert bad_kind.status_code == 422 and "error" in bad_kind.json()
    assert client.get("/api/v2/ai/material/sources/task/99999").json()["data"]["items"] == []

    # 清理 job_queue 后来源与证据仍在（无外键依赖 job_queue）
    with ctx.uow() as uow:
        uow.execute("DELETE FROM job_queue WHERE id = ?", (jid,))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert int(conn.execute("SELECT COUNT(*) FROM ai_material_relation_evidences").fetchone()[0]) >= 4
    rt2 = client.get(f"/api/v2/ai/material/sources/task/{t1_id}")
    assert rt2.status_code == 200 and rt2.json()["data"]["source_text"] == text


def test_v5_apply_idempotency_and_kind_refiltration(client, app):
    ctx = app.state.ctx
    _v5_seed_pool(ctx)
    text = "张三需在5天内完成离线报表导出功能开发。系统需支持导出 PDF 格式报表。"
    cands = [
        _v5_cand("ck_task", "task", "完成离线报表导出开发", "张三需在5天内完成离线报表导出功能开发。", 0, data_extra={"stage_id": 1}),
        _v5_cand("ck_req", "requirement", "导出PDF需求", "系统需支持导出 PDF 格式报表。", 22, data_extra={"module_id": 1, "requester": "李四"}),
    ]
    jid = _v5_write_job(ctx, text, cands, requested_kinds=["requirement", "task"])

    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        reqs_before = int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0])

    payload = {"job_id": jid, "selected": [{"candidate_id": "ck_task"}, {"candidate_id": "ck_req"}], "requested_kinds": ["task"]}
    headers = {"If-Match": f'"rev-{rev}"', "Idempotency-Key": "v5-kind-filter-1"}
    r1 = client.post("/api/v2/ai/material/apply", json=payload, headers=headers)
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["applied_count"] == 1 and d1["failed_count"] == 1
    req_fail = next(x for x in d1["results"] if x["candidate_id"] == "ck_req")
    assert req_fail["error_code"] == "kind_not_requested"

    r2 = client.post("/api/v2/ai/material/apply", json=payload, headers=headers)
    assert r2.status_code == 200 and r2.json() == r1.json()
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0]) == reqs_before
        assert int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]) == 1
        assert int(conn.execute("SELECT COUNT(*) FROM ai_material_applications").fetchone()[0]) == 1

    # 新幂等键重放同一候选：复用既有映射，不重复建实体或应用行
    r3 = client.post("/api/v2/ai/material/apply", json=payload, headers={"If-Match": f'"rev-{r1.json()["revision"]}"', "Idempotency-Key": "v5-kind-filter-2"})
    assert r3.status_code == 200 and r3.json()["data"]["results"][0]["reused"] is True
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]) == 1
        assert int(conn.execute("SELECT COUNT(*) FROM ai_material_applications").fetchone()[0]) == 1

    # requirement update 目标不存在 -> 明确失败且不影响其他候选
    bad_upd = _v5_cand("c_upd_missing", "requirement", "不存在需求更新", "系统需支持导出 PDF 格式报表。", 22, op="update", data_extra={"target_requirement_id": "NOPE-9", "statement": "x"})
    jid2 = _v5_write_job(ctx, text, [cands[0], bad_upd])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev2 = int(engine.current_revision(conn))
    r4 = client.post("/api/v2/ai/material/apply", json={"job_id": jid2, "selected": [{"candidate_id": "ck_task"}, {"candidate_id": "c_upd_missing"}]}, headers={"If-Match": f'"rev-{rev2}"', "Idempotency-Key": "v5-upd-missing"})
    assert r4.status_code == 200 and r4.json()["data"]["applied_count"] == 1 and r4.json()["data"]["failed_count"] == 1
    res_map = {x["candidate_id"]: x for x in r4.json()["data"]["results"]}
    assert res_map["ck_task"]["status"] == "applied"
    assert res_map["c_upd_missing"]["status"] == "failed"
    assert "不存在" in res_map["c_upd_missing"]["error"]


def test_material_link_prompts_registered_and_local_validation():
    from app.modules.ai.material_links import validate_material_relations
    from app.modules.ai.prompts import get_prompt

    assert get_prompt("material_merge_review")[0] == "material_merge_review.v2"
    assert get_prompt("material_link_extract")[0] == "material_link_extract.v2"

    cands = [
        {"candidate_id": "A", "kind": "task", "status": "accepted", "evidences": [{"evidence_id": "ev_A"}]},
        {"candidate_id": "B", "kind": "requirement", "status": "accepted", "evidences": [{"evidence_id": "ev_B"}]},
        {"candidate_id": "C", "kind": "risk", "status": "accepted", "evidences": [{"evidence_id": "ev_C"}]},
    ]
    wl = {"requirement_ids": {"Q1"}, "record_ids": {("task", 5), ("task", 6)}}
    out = validate_material_relations([
        {"src": "A", "dst": "B", "type": "realizes", "evidence_id": "ev_A"},
        {"src": "C", "dst": "Q1", "type": "affects", "evidence_id": "ev_C"},
        {"src": "A", "dst": "task:5", "type": "depends_on", "evidence_id": "ev_A"},
        {"src": "C", "dst": "B", "type": "affects", "evidence_id": "ev_B"},
        {"src": "A", "dst": "B", "type": "mitigates", "evidence_id": "ev_A"},
        {"src": "A", "dst": "B", "type": "realizes", "evidence_id": "ev_fake"},
        {"src": "A", "dst": "B", "type": "depends_on", "evidence_id": "ev_C"},
        {"src": "A", "dst": "task:999", "type": "depends_on", "evidence_id": "ev_A"},
        {"src": "B", "dst": "A", "type": "realizes", "evidence_id": "ev_A"},
        {"src": "task:5", "dst": "task:6", "type": "depends_on", "evidence_id": "ev_A"},
        {"src": "A", "dst": "B", "type": "conflicts_with", "evidence_id": "ev_A"},
    ], cands, wl)
    assert {(r["src"], r["dst"], r["type"]) for r in out["relations"]} == {
        ("A", "B", "realizes"), ("C", "requirement:Q1", "affects"), ("A", "task:5", "depends_on"), ("C", "B", "affects"),
    }
    codes = {r["code"] for r in out["rejected"]}
    assert {"mitigates_not_supported", "invalid_evidence_id", "invalid_relation_endpoint", "invalid_relation_kind_pair", "existing_only_relation"} <= codes
    assert len(out["conflicts_preview"]) == 1 and all(r["type"] != "conflicts_with" for r in out["relations"])


def test_v5_explicit_relations_only_verified_and_prior_applied(client, app):
    ctx = app.state.ctx
    _v5_seed_pool(ctx)
    text = "甲任务需在3天内完成接口开发。乙任务需在7天内完成压测联调。丙任务需在5天内完成文档编写。"
    cands = [
        _v5_cand("tA", "task", "完成接口开发", "甲任务需在3天内完成接口开发。", 0, data_extra={"stage_id": 1}),
        _v5_cand("tB", "task", "完成压测联调", "乙任务需在7天内完成压测联调。", 15, data_extra={"stage_id": 1}),
        _v5_cand("tC", "task", "完成文档编写", "丙任务需在5天内完成文档编写。", 30, data_extra={"stage_id": 1}),
    ]
    job_rel = {"src": "tA", "dst": "tB", "type": "depends_on", "evidence_id": "ev_tA"}
    jid = _v5_write_job(ctx, text, cands, [job_rel])

    def cur_rev():
        with engine.connection(ctx.db_path, readonly=True) as conn:
            return int(engine.current_revision(conn))

    # 未传 payload.relations -> 即使 job_result 有 relations 也不写边
    r1 = client.post(
        "/api/v2/ai/material/apply",
        json={"job_id": jid, "selected": [{"candidate_id": "tA"}]},
        headers={"If-Match": f'"rev-{cur_rev()}"', "Idempotency-Key": "v5-rel-batch1"},
    )
    assert r1.status_code == 200 and r1.json()["data"]["relation_applied_count"] == 0
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM record_links").fetchone()[0]) == 0

    # 第二批显式提交 job 已验证关系，引用此前批次已 apply 的 tA -> 写边成功
    r2 = client.post(
        "/api/v2/ai/material/apply",
        json={"job_id": jid, "selected": [{"candidate_id": "tB"}], "relations": [job_rel]},
        headers={"If-Match": f'"rev-{cur_rev()}"', "Idempotency-Key": "v5-rel-batch2"},
    )
    assert r2.status_code == 200 and r2.json()["data"]["relation_applied_count"] == 1, r2.text
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM record_links").fetchone()[0]) == 1

    # 第三批：未在 job 验证集中的新关系、篡改 evidence_id 的关系均拒绝
    new_rel = {"src": "tB", "dst": "tA", "type": "depends_on", "evidence_id": "ev_tB"}
    tampered = {**job_rel, "evidence_id": "ev_tB"}
    r3 = client.post(
        "/api/v2/ai/material/apply",
        json={"job_id": jid, "selected": [{"candidate_id": "tC"}], "relations": [new_rel, tampered]},
        headers={"If-Match": f'"rev-{cur_rev()}"', "Idempotency-Key": "v5-rel-batch3"},
    )
    assert r3.status_code == 200
    d3 = r3.json()["data"]
    assert d3["relation_applied_count"] == 0 and d3["relation_failed_count"] == 2
    assert all(x["status"] == "failed" for x in d3["relation_results"])
    assert any(x.get("error_code") == "relation_not_verified" for x in d3["relation_results"])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM record_links").fetchone()[0]) == 1
        assert int(conn.execute("SELECT COUNT(*) FROM ai_material_relation_evidences").fetchone()[0]) == 1

    # 已验证且提交的关系若缺少本 job/端点的持久化证据 -> 拒绝写边及映射
    with ctx.uow() as uow:
        uow.execute("DELETE FROM ai_material_evidences WHERE job_id = ? AND evidence_id = 'ev_tA'", (jid,))
    r4 = client.post(
        "/api/v2/ai/material/apply",
        json={"job_id": jid, "selected": [{"candidate_id": "tC"}], "relations": [job_rel]},
        headers={"If-Match": f'"rev-{cur_rev()}"', "Idempotency-Key": "v5-rel-batch4"},
    )
    assert r4.status_code == 200
    assert r4.json()["data"]["relation_applied_count"] == 0
    assert any(x.get("error_code") == "missing_persisted_evidence" for x in r4.json()["data"]["relation_results"])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM record_links").fetchone()[0]) == 1
        assert int(conn.execute("SELECT COUNT(*) FROM ai_material_relation_evidences").fetchone()[0]) == 1


def test_v5_requirement_link_reuses_target_without_save(client, app, monkeypatch):
    ctx = app.state.ctx
    _v5_seed_pool(ctx)

    def forbidden_save(*args, **kwargs):
        raise AssertionError("link 操作不得调用 save_requirement")

    monkeypatch.setattr("app.modules.ai.material_store.save_requirement", forbidden_save)

    text = "关联已有需求Q7的事项说明原文。"
    pos = text.index("关联已有需求")
    cands = [
        _v5_cand("c_l1", "requirement", "关联1", text, pos, op="link", default_selected=False, data_extra={
            "requirement_id": "Q7", "statement": "不应写入需求表的字段",
        }),
        _v5_cand("c_l2", "requirement", "关联2", text, pos, op="link", default_selected=False),
        _v5_cand("c_l3", "requirement", "缺目标关联", text, pos, op="link"),
        _v5_cand("c_l4", "requirement", "不存在目标关联", text, pos, op="link", data_extra={"target_requirement_id": "NO-SUCH-REQ"}),
    ]
    jid = _v5_write_job(ctx, text, cands)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        q7_before = tuple(conn.execute("SELECT title, description, updated_at, requester FROM requirements WHERE id='Q7'").fetchone())
        n_req_before = int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0])

    selected = [
        {"candidate_id": "c_l1"},
        {"candidate_id": "c_l2", "overrides": {"target_requirement_id": "Q7"}},
        {"candidate_id": "c_l3"},
        {"candidate_id": "c_l4"},
    ]
    r = client.post(
        "/api/v2/ai/material/apply",
        json={"job_id": jid, "selected": selected},
        headers={"If-Match": f'"rev-{rev}"', "Idempotency-Key": "v5-link-apply"},
    )
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["applied_count"] == 2 and d["failed_count"] == 2, d
    by_cid = {x["candidate_id"]: x for x in d["results"]}
    assert by_cid["c_l1"]["operation"] == "link" and by_cid["c_l1"]["id"] == "Q7"
    assert by_cid["c_l2"]["id"] == "Q7"
    assert by_cid["c_l3"]["status"] == "failed" and "target_requirement_id" in by_cid["c_l3"]["error"]
    assert by_cid["c_l4"]["status"] == "failed" and "不存在" in by_cid["c_l4"]["error"]

    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM requirements").fetchone()[0]) == n_req_before
        assert tuple(conn.execute("SELECT title, description, updated_at, requester FROM requirements WHERE id='Q7'").fetchone()) == q7_before
        ops = [row[0] for row in conn.execute("SELECT operation FROM ai_material_applications WHERE job_id=?", (jid,)).fetchall()]
        assert sorted(ops) == ["link", "link"]

    src = client.get("/api/v2/ai/material/sources/requirement/Q7").json()["data"]
    linked_items = [it for it in src["items"] if it["operation"] == "link"]
    assert len(linked_items) == 2
    l2_item = next(it for it in linked_items if it["candidate_id"] == "c_l2")
    assert l2_item["candidate_snapshot"]["overrides"] == {"target_requirement_id": "Q7"}
    assert l2_item["candidate_snapshot"]["data"]["target_requirement_id"] == "Q7"


def test_material_collection_from_upload_to_commit(client, app):
    from app.modules.ai.material_history import history_path, open_history

    ctx = app.state.ctx
    _seed_module_stage(ctx)
    quotes = ["张三完成接口开发", "李四验证接口", "王五编写操作文档"]
    text = "。".join(quotes) + "。"
    items = [
        dict(title=q, kind="task", detail=q, stage_id=1, module_id=1, evidence_quote=q) for q in quotes
    ]
    fp = FakeProvider(
        by_purpose={"material_extract": {"items": items}, "material_gap_fill": {"items": []}}
    )
    app.dependency_overrides[get_ai_gateway_dep] = lambda: AiGateway(
        ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp
    )
    base = "/api/v2/ai/material"
    response = client.post(base + "/jobs", json=dict(text=text, filename="会议.txt"))
    job = response.json()["data"]["job_id"]
    queued = client.post(base + "/jobs", json=dict(text="取消前的原文")).json()["data"]["job_id"]
    client.post(f"/api/v2/ai/jobs/{queued}/cancel").raise_for_status()
    _run_jobs(ctx)
    data = client.get(f"/api/v2/ai/jobs/{job}").json()
    cards = data["data"]["candidates"]
    ids = [x["candidate_id"] for x in cards]
    assert len(ids) == 3
    for invalid in [
        [{"candidate_id": "wrong", "decision": "accepted"}],
        [{"candidate_id": ids[1], "decision": "applied"}],
        [{"candidate_id": ids[1], "decision": "accepted", "reviewed_fields": []}],
        [{"candidate_id": ids[0], "decision": "merged", "merged_into": ids[0]}],
    ]:
        assert client.post(base + "/decisions", json=dict(job_id=job, items=invalid)).status_code == 422
    review = [dict(candidate_id=i, decision="rejected" if i == ids[2] else "accepted") for i in ids]
    review[2]["reviewed_fields"] = {"title": "核对后不采纳"}
    assert client.post(base + "/decisions", json=dict(job_id=job, items=review)).json()["data"][
        "recorded"
    ]
    path = history_path(ctx.db_path)
    with open_history(path) as db:
        assert db.execute(
            "SELECT source_text FROM sources JOIN material_requests USING(text_hash) WHERE job_id=?",
            (job,),
        ).fetchone() == (text,)
        assert db.execute(
            "SELECT event FROM material_events WHERE job_id=? ORDER BY rowid", (queued,)
        ).fetchall() == [("queued",), ("cancel_requested",)]
        assert db.execute(
            "SELECT filename,accepted_pending,rejected_count,applied_count FROM adoption_metrics"
        ).fetchone() == ("会议.txt", 2, 1, 0)
    selected = [
        dict(candidate_id=ids[0], overrides=dict(title=cards[0]["data"]["title"], status="todo")),
        dict(candidate_id=ids[1], overrides=dict(title="改为验证支付接口")),
        dict(candidate_id="invalid"),
    ]
    headers = {"If-Match": f'"rev-{data["revision"]}"', "Idempotency-Key": "collect-test"}
    for _ in range(2):
        result = client.post(base + "/apply", json=dict(job_id=job, selected=selected), headers=headers)
        assert result.status_code == 200 and result.json()["data"]["applied_count"] == 2
    with open_history(path) as db:
        assert db.execute(
            "SELECT direct_count,edited_count,applied_count,direct_rate,adoption_rate,direct_share FROM adoption_metrics"
        ).fetchone() == (1, 1, 2, 1 / 3, 2 / 3, 0.5)
        assert db.execute(
            "SELECT json_extract(detail_json,'$.items[2].reviewed_fields.title') FROM observations WHERE kind='decision'"
        ).fetchone() == ("核对后不采纳",)
        assert db.execute("SELECT count(*) FROM observations WHERE kind='submission'").fetchone() == (1,)
        assert db.execute(
            "SELECT json_extract(application,'$.changes.title.after') FROM adoption_cards WHERE adoption='edited'"
        ).fetchone() == ("改为验证支付接口",)


def test_import_history_and_append_progress_only(client, app):
    ctx = app.state.ctx
    _v5_seed_pool(ctx)
    text = "接口开发。联调已完成。"
    jid = _v5_write_job(ctx, text, [
        _v5_cand("task", "task", "接口开发", "接口开发", 0, data_extra={"stage_id": 1}),
        _v5_cand("note", "task", "另一个标题", "联调已完成", 5),
    ])
    history = client.get("/api/v2/ai/material/jobs").json()["data"]
    assert history["items"][0]["job_id"] == jid
    assert history["items"][0]["title"] == text
    assert client.get("/api/v2/ai/material/jobs?offset=-1").status_code == 422

    def submit(cid, key, **overrides):
        with engine.connection(ctx.db_path, readonly=True) as conn:
            rev = engine.current_revision(conn)
        return client.post("/api/v2/ai/material/apply",
                           json={"job_id": jid, "selected": [{"candidate_id": cid, "overrides": overrides}]},
                           headers={"If-Match": f'"rev-{rev}"', "Idempotency-Key": key})

    assert submit("task", "import-create").json()["data"]["applied_count"] == 1
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rid = conn.execute("SELECT target_id FROM ai_material_applications WHERE job_id=?", (jid,)).fetchone()[0]
    opts = dict(operation="update", target_id=rid, progress_note="联调已完成")
    invalid_day = submit("note", "import-invalid-day", **opts, progress_date="2026-02-30")
    assert invalid_day.status_code == 422 or invalid_day.json()["data"]["failed_count"] == 1
    opts["progress_date"] = "2026-02-24"
    invalid = submit("note", "import-empty", **dict(opts, progress_note=" "))
    assert invalid.status_code == 422 or invalid.json()["data"]["failed_count"] == 1
    preview = client.post("/api/v2/ai/material/review-preview", json={
        "job_id": jid, "selected": [{"candidate_id": "note", "overrides": opts}],
    }).json()["data"]["items"][0]
    assert preview["can_apply"] and preview["after"]["title"] == "接口开发", preview
    assert preview["after"]["progress"][-1]["body"] == "联调已完成"
    assert preview["after"]["progress"][-1]["date"] == "2026-02-24"
    result = submit("note", "import-append", **opts)
    assert result.json()["data"]["applied_count"] == 1, result.text
    submit("note", "import-repeat", **opts)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("SELECT title FROM records WHERE id=?", (rid,)).fetchone()[0] == "接口开发"
        assert [r[0] for r in conn.execute("SELECT body FROM progress_entries WHERE record_id=?", (rid,))] == ["联调已完成"]
    assert set(client.get(f"/api/v2/ai/jobs/{jid}").json()["data"]["applied_ids"]) == {"task", "note"}


def test_material_deferred_assignment_and_batch_maintenance(client, app):
    ctx = app.state.ctx
    _seed_module_stage(ctx)
    candidates = [
        _v5_cand(str(i), kind, "导入记录" + str(i), "导入", 0,
                 data_extra={"module_id": 1, "stage_id": 1})
        for i, kind in enumerate(["requirement", "requirement", "task"])
    ]
    jid = _v5_write_job(ctx, "导入", candidates)
    rev = client.get("/api/v2/requirements").json()["revision"]
    result = client.post("/api/v2/ai/material/apply", json={
        "job_id": jid, "module_id": 1, "candidate_ids": ["0", "1", "2"],
    }, headers={"If-Match": f'"rev-{rev}"', "Idempotency-Key": "deferred-assign"})
    assert result.status_code == 200, result.text
    data = result.json()["data"]
    assert data["applied_count"] == 3, data
    ids = {r["candidate_id"]: r["id"] for r in data["results"]}
    reqs = [ids["0"], ids["1"]]
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert tuple(conn.execute("SELECT module_id,stage_id FROM records WHERE id=?", (ids["2"],)).fetchone()) == (None, None)
    headers = {"If-Match": '"rev-%s"' % result.json()["revision"]}
    for bad in ({"ids": reqs, "module_id": True}, {"ids": reqs + ["missing"], "module_id": 1}):
        assert client.post("/api/v2/requirements/assign", json=bad, headers=headers).status_code == 422
    items = client.get("/api/v2/requirements").json()["data"]["items"]
    assert len(items) == 2 and all(r["module_id"] is None and r["requester"] == "" for r in items)
    assigned = client.post("/api/v2/requirements/assign", json={"ids": reqs, "module_id": 1}, headers=headers)
    assert assigned.status_code == 200, assigned.text
    items = client.get("/api/v2/requirements").json()["data"]["items"]
    assert all(r["module_id"] == 1 and r["progress"] for r in items)
    response = client.post("/api/v2/commands", json={"ops": [{
        "op": "update", "type": "task", "id": ids["2"], "data": {"module_id": 1, "stage_id": 1},
    }]}, headers={"If-Match": '"rev-%s"' % assigned.json()["revision"]})
    assert response.status_code == 200, response.text
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert tuple(conn.execute("SELECT module_id,stage_id FROM records WHERE id=?", (ids["2"],)).fetchone()) == (1, 1)

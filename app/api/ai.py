"""AI HTTP routes under /api/v2 (gateway, material jobs, precheck, copilot, usage)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import (
    get_context,
    idempotency_key_dependency,
    if_match_dependency,
    verify_if_match,
)
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.ai.adjudicator import counts_by_status
from app.modules.ai.command_bus import create_record
from app.modules.ai.field_review import run_field_review
from app.modules.ai.gateway import AiGateway, get_ai_gateway
from app.modules.ai.pipeline.copilot import (
    apply_action_plan,
    generate_action_plan,
    run_copilot_chat,
    undo_action_apply,
)
from app.modules.ai.pipeline.material import (
    emit_job_progress,
    prepare_candidate_for_apply,
    run_material_pipeline,
)
from app.modules.ai.pipeline.precheck import batch_precheck_with_local_first, deep_precheck_one
from app.modules.knowledge.service import get_vector_client
from app.platform.db import engine
from app.platform.events.hub import format_sse
from app.platform.security.idempotency import hash_request_body, lookup
from app.platform.security.ratelimit import rate_limit_dependency

router = APIRouter()


def get_ai_gateway_dep(request: Request) -> AiGateway:
    return get_ai_gateway(request.app.state.ctx)


def _current_rev(db_path) -> int:
    with engine.connection(db_path, readonly=True) as conn:
        return int(engine.current_revision(conn))


def _json(data: Any, rev: int, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"data": data, "revision": rev},
        headers={"ETag": f'"rev-{rev}"'},
    )


def _load_job(db_path, job_id: str) -> dict:
    job = None
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute("SELECT * FROM job_queue WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise AppError("not_found", "任务不存在", 404, {"job_id": job_id})
        job = dict(row)
        steps = [
            dict(r)
            for r in conn.execute(
                "SELECT step_key, status, input_hash, attempt, updated_at, error_json FROM ai_job_steps "
                "WHERE job_id = ? ORDER BY updated_at ASC LIMIT 500",
                (job_id,),
            ).fetchall()
        ]
        ledger = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0), "
            "COALESCE(SUM(COALESCE(actual_cost_yuan, estimated_cost_yuan)),0) "
            "FROM ai_usage_ledger WHERE job_id = ? AND status = 'settled'",
            (job_id,),
        ).fetchone()
    result = json.loads(job["result_json"]) if job.get("result_json") else None
    candidates = (result or {}).get("candidates") if isinstance(result, dict) else []
    if not isinstance(candidates, list):
        candidates = []
    counts = (result or {}).get("counts") if isinstance(result, dict) else None
    return {
        "job_id": job_id,
        "kind": job.get("kind"),
        "status": job.get("status"),
        "progress": job.get("progress"),
        "progress_message": job.get("progress_message"),
        "error": json.loads(job["error_json"]) if job.get("error_json") else None,
        "result": result,
        "candidates": candidates,
        "rejected_candidates": (result or {}).get("rejected_candidates") if isinstance(result, dict) else [],
        "counts": counts or counts_by_status(candidates),
        "failed_chunks": (result or {}).get("failed_chunks") if isinstance(result, dict) else [],
        "stats": (result or {}).get("stats") if isinstance(result, dict) else {},
        "steps": steps,
        "usage": {
            "settled_calls": int(ledger[0] or 0),
            "prompt_tokens": int(ledger[1] or 0),
            "completion_tokens": int(ledger[2] or 0),
            "tokens": int(ledger[1] or 0) + int(ledger[2] or 0),
            "cost_yuan": round(float(ledger[3] or 0), 6),
        },
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
    }


def _usage_daily_and_today(conn) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """14-day UTC-date buckets (substr(created_at,1,10)) with Asia/Shanghai peak hours."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    shanghai = ZoneInfo("Asia/Shanghai")
    today_utc = datetime.now(UTC).date()
    dates = [(today_utc - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
    start_day, end_day = dates[0], dates[-1]
    buckets: dict[str, dict[str, Any]] = {}
    for day in dates:
        buckets[day] = {
            "date": day,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_yuan": 0.0,
            "actual_cost_yuan": 0.0,
            "peak_calls": 0,
            "offpeak_calls": 0,
        }

    rows = conn.execute(
        "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS calls, "
        "COALESCE(SUM(prompt_tokens), 0) AS pt, COALESCE(SUM(completion_tokens), 0) AS ct, "
        "COALESCE(SUM(estimated_cost_yuan), 0) AS est, COALESCE(SUM(actual_cost_yuan), 0) AS act "
        "FROM ai_usage_ledger WHERE status != 'released' "
        "AND substr(created_at, 1, 10) >= ? AND substr(created_at, 1, 10) <= ? "
        "GROUP BY substr(created_at, 1, 10)",
        (start_day, end_day),
    ).fetchall()
    for r in rows:
        day = str(r[0])
        if day in buckets:
            b = buckets[day]
            b["calls"] = int(r[1] or 0)
            b["prompt_tokens"] = int(r[2] or 0)
            b["completion_tokens"] = int(r[3] or 0)
            b["total_tokens"] = b["prompt_tokens"] + b["completion_tokens"]
            b["estimated_cost_yuan"] = round(float(r[4] or 0.0), 6)
            b["actual_cost_yuan"] = round(float(r[5] or 0.0), 6)

    stamp_rows = conn.execute(
        "SELECT substr(created_at, 1, 10) AS day, created_at "
        "FROM ai_usage_ledger WHERE status != 'released' "
        "AND substr(created_at, 1, 10) >= ? AND substr(created_at, 1, 10) <= ?",
        (start_day, end_day),
    ).fetchall()
    for r in stamp_rows:
        day = str(r[0])
        if day not in buckets:
            continue
        is_peak = False
        try:
            raw = str(r[1]).strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            hour = dt.astimezone(shanghai).hour
            is_peak = (9 <= hour < 12) or (14 <= hour < 18)
        except (ValueError, TypeError):
            is_peak = False
        if is_peak:
            buckets[day]["peak_calls"] += 1
        else:
            buckets[day]["offpeak_calls"] += 1

    daily = [buckets[day] for day in dates]
    today_bucket = buckets[today_utc.isoformat()]
    today_keys = (
        "date", "calls", "prompt_tokens", "completion_tokens", "total_tokens",
        "estimated_cost_yuan", "actual_cost_yuan",
    )
    today = {k: today_bucket[k] for k in today_keys}
    return today, daily


@router.get("/api/v2/ai/usage")
def ai_usage(ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        by_status = {s: 0 for s in ("reserved", "settled", "released", "unsettled")}
        for st, cnt in conn.execute("SELECT status, COUNT(*) FROM ai_usage_ledger GROUP BY status").fetchall():
            by_status[str(st)] = int(cnt)
        sums = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0), "
            "COALESCE(SUM(estimated_cost_yuan),0), COALESCE(SUM(actual_cost_yuan),0), COUNT(*) "
            "FROM ai_usage_ledger WHERE status != 'released'"
        ).fetchone()
        settled_tokens = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0) "
            "FROM ai_usage_ledger WHERE status = 'settled'"
        ).fetchone()
        unsettled_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, job_id, provider, model, purpose, status, prompt_tokens, completion_tokens, "
                "estimated_cost_yuan, attempts, created_at, updated_at FROM ai_usage_ledger "
                "WHERE status = 'unsettled' ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()
        ]
        today_stats, daily_stats = _usage_daily_and_today(conn)
        rev = int(engine.current_revision(conn))
    total_unsettled = int(by_status.get("unsettled", 0))
    data = {
        "total_calls": by_status.get("settled", 0),
        "total_records": int(sums[4] or 0),
        "prompt_tokens": int(settled_tokens[0] or 0),
        "completion_tokens": int(settled_tokens[1] or 0),
        "ledger_prompt_tokens_all": int(sums[0] or 0),
        "ledger_completion_tokens_all": int(sums[1] or 0),
        "estimated_cost_yuan": round(float(sums[2] or 0), 6),
        "actual_cost_yuan": round(float(sums[3] or 0), 6),
        "cost_yuan": round(float(sums[3] or 0), 6),
        "by_status": by_status,
        "unsettled_count": total_unsettled,
        "unsettled": unsettled_rows,
        "unsettled_items": unsettled_rows,
        "today": today_stats,
        "daily": daily_stats,
        "vector": get_vector_client(ctx).status(),
    }
    return _json(data, rev)


_ai_jobs_rate_limit = rate_limit_dependency("ai_material_jobs", capacity=20.0, refill_per_second=1.0)


@router.post("/api/v2/ai/material/jobs", dependencies=[Depends(_ai_jobs_rate_limit)])
def create_material_job(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise field_error("text", "材料正文 text 不能为空")
    allow_external = bool(payload.get("allow_external", False)) if isinstance(payload, dict) else False
    gateway.preflight(allow_external=allow_external, purpose="material_extract")
    ctx._ai_gateway = gateway

    body = {
        "text": text,
        "module_id": payload.get("module_id"),
        "kinds": payload.get("kinds"),
        "allow_external": allow_external,
        "max_tokens": payload.get("max_tokens"),
        "max_cost_yuan": payload.get("max_cost_yuan"),
        "chunk_chars": payload.get("chunk_chars"),
    }
    job_id = ctx.job_queue.enqueue("ai.material", body, max_attempts=10)
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(ctx.db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO ai_job_budgets "
            "(job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
            "VALUES (?, ?, ?, 0, 0, ?)",
            (job_id, body["max_tokens"], body["max_cost_yuan"], now),
        )
        rev_row = conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
        rev = int(rev_row[0]) if rev_row else 0
        conn.commit()
    finally:
        conn.close()
    emit_job_progress(ctx.db_path, ctx.hub, job_id, "queued", 0.0, "材料任务已入队")
    return _json({"job_id": job_id, "status": "queued"}, rev, status_code=201)


@router.get("/api/v2/ai/jobs/{job_id}")
def get_ai_job(job_id: str, ctx: AppContext = Depends(get_context)):
    data = _load_job(ctx.db_path, job_id)
    return _json(data, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/jobs/{job_id}/cancel")
def cancel_ai_job(job_id: str, ctx: AppContext = Depends(get_context)):
    _load_job(ctx.db_path, job_id)
    ctx.job_runner.cancel(job_id)
    ctx.job_queue.cancel(job_id)
    rev = _current_rev(ctx.db_path)
    emit_job_progress(ctx.db_path, ctx.hub, job_id, "cancelled", 0.0, "任务已取消", persist_queue_progress=False)
    return _json(_load_job(ctx.db_path, job_id), rev)


@router.post("/api/v2/ai/jobs/{job_id}/resume")
def resume_ai_job(
    job_id: str,
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    existing = _load_job(ctx.db_path, job_id)
    if existing["status"] == "running":
        raise AppError("invalid_state_transition", "任务正在运行中，不能恢复", 409)

    extra_cost = body.get("extra_budget_yuan", body.get("max_cost_yuan_delta"))
    extra_tokens = body.get("extra_tokens")
    set_cost = body.get("max_cost_yuan")
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(ctx.db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan FROM ai_job_budgets WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    body.get("max_tokens"),
                    set_cost,
                    int(extra_tokens or 0),
                    float(extra_cost or 0.0),
                    now,
                ),
            )
        else:
            new_base_cost = float(set_cost) if set_cost is not None else row[1]
            new_base_tok = body.get("max_tokens") if body.get("max_tokens") is not None else row[0]
            conn.execute(
                "UPDATE ai_job_budgets SET max_tokens = ?, max_cost_yuan = ?, "
                "extra_tokens = extra_tokens + ?, extra_cost_yuan = extra_cost_yuan + ?, updated_at = ? "
                "WHERE job_id = ?",
                (new_base_tok, new_base_cost, int(extra_tokens or 0), float(extra_cost or 0.0), now, job_id),
            )
        conn.execute(
            "UPDATE job_queue SET status = 'queued', run_at = ?, lease_token = NULL, lease_until = NULL, "
            "attempts = 0, error_json = NULL, updated_at = ? WHERE id = ? AND status != 'running'",
            (now, now, job_id),
        )
        rev_row = conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
        rev = int(rev_row[0]) if rev_row else 0
        conn.commit()
    finally:
        conn.close()
    emit_job_progress(ctx.db_path, ctx.hub, job_id, "queued", float(existing["progress"] or 0.0), "任务已恢复排队", persist_queue_progress=False)
    return _json(_load_job(ctx.db_path, job_id), rev)


@router.post("/api/v2/ai/material/apply")
def apply_material(
    payload: dict[str, Any],
    if_match: int = Depends(if_match_dependency),
    idempotency_key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise field_error("job_id", "缺少 job_id")
    job_data = _load_job(ctx.db_path, job_id)
    all_cands = list(job_data.get("candidates") or []) + list((job_data.get("result") or {}).get("rejected_candidates") or [])
    by_cid = {c["candidate_id"]: c for c in all_cands if isinstance(c, dict) and c.get("candidate_id")}

    raw_selected = payload.get("selected")
    if raw_selected is None and isinstance(payload.get("candidate_ids"), list):
        raw_selected = [{"candidate_id": cid} for cid in payload["candidate_ids"]]
    if not isinstance(raw_selected, list) or not raw_selected:
        raise field_error("selected", "selected 须为 1 条以上非空数组")

    from app.modules.records.application.precheck_local import local_precheck

    acknowledgements = payload.get("acknowledgements") if isinstance(payload.get("acknowledgements"), list) else None
    req_hash = hash_request_body(payload)

    prepared: list[tuple[dict, str, dict, dict | None]] = []
    pre_failed: list[dict] = []
    for entry in raw_selected:
        if isinstance(entry, str):
            cid, overrides = entry, None
        elif isinstance(entry, dict):
            cid, overrides = entry.get("candidate_id"), entry.get("overrides")
        else:
            cid, overrides = None, None
        cand = by_cid.get(cid) if isinstance(cid, str) else None
        if cand is None:
            pre_failed.append({
                "candidate_id": cid,
                "status": "failed",
                "error": "候选 ID 不属于该材料任务结果",
                "error_code": "candidate_not_found",
            })
            continue
        kind, data = prepare_candidate_for_apply(cand, overrides, ctx.db_path, payload.get("module_id"))
        pc = local_precheck(ctx.db_path, kind, data) if kind else {"can_save": False, "issues": [{"message": "缺少有效 kind 类型", "severity": "error"}]}
        if not pc.get("can_save"):
            msgs = [i.get("message", "") for i in (pc.get("issues") or []) if i.get("severity") == "error"]
            pre_failed.append({
                "candidate_id": cid,
                "status": "failed",
                "error": "；".join(msgs)[:300] or "本地预检未通过",
                "error_code": "local_precheck_failed",
                "issues": pc.get("issues") or [],
            })
            continue
        prepared.append(({"candidate_id": cid, "status": cand.get("status"), "reason_codes": cand.get("reason_codes") or []}, kind, data, cand))

    results: list[dict] = []
    envelope: dict[str, Any] = {"data": {}}

    with ctx.uow(source="ai_material") as uow:
        cached = lookup(uow.conn, idempotency_key, req_hash)
        if cached is not None:
            body, cached_rev = cached
            return JSONResponse(content=body, headers={"ETag": f'"rev-{cached_rev}"'})
        verify_if_match(if_match, int(engine.current_revision(uow.conn)))

        for meta, kind, data, cand in prepared:
            cid = meta["candidate_id"]
            sp = f"sp_mat_{len(results)}"
            uow.conn.execute(f"SAVEPOINT {sp}")
            try:
                created = create_record(uow, kind, data, acknowledgements)
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "candidate_id": cid,
                    "status": "applied",
                    "id": created.get("id"),
                    "kind": kind,
                    "overridden_check": meta.get("status") not in (None, "accepted"),
                })
                if meta.get("status") != "accepted":
                    uow.add_audit(
                        "ai_material.overridden_check", kind, created.get("id"), None,
                        {"candidate_status": meta.get("status"), "reason_codes": meta.get("reason_codes")},
                    )
            except AppError as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "candidate_id": cid,
                    "status": "failed",
                    "error": exc.message,
                    "error_code": exc.code,
                })
            except Exception as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "candidate_id": cid,
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                    "error_code": "apply_error",
                })

        all_results = results + pre_failed
        data_obj = {
            "job_id": job_id,
            "results": all_results,
            "applied_count": sum(1 for r in all_results if r["status"] == "applied"),
            "failed_count": sum(1 for r in all_results if r["status"] == "failed"),
        }
        envelope = {"data": data_obj}
        if idempotency_key:
            uow.save_idempotency(idempotency_key, req_hash, envelope)

    body = {"data": data_obj, "revision": int(uow.revision)}
    return JSONResponse(content=body, headers={"ETag": f'"rev-{uow.revision}"'})


@router.post("/api/v2/ai/precheck")
def ai_precheck(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    allow_external = bool(payload.get("allow_external", False))
    use_ai = bool(payload.get("use_ai", False))
    if isinstance(payload.get("candidates"), list):
        res = batch_precheck_with_local_first(
            ctx, payload["candidates"], gateway=gateway, allow_external=allow_external
        )
        return _json(res, _current_rev(ctx.db_path))
    kind = payload.get("kind") or (payload.get("candidate") or {}).get("kind")
    candidate = payload.get("candidate")
    if not isinstance(kind, str) or not isinstance(candidate, dict):
        raise field_error("candidate", "须提供 kind 与 candidate 对象")
    res = deep_precheck_one(
        ctx,
        kind,
        candidate,
        gateway=gateway,
        exclude_id=payload.get("exclude_id"),
        use_ai=use_ai,
        allow_external=allow_external,
    )
    return _json(res, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/field-review")
def ai_field_review(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    res = run_field_review(gateway, payload)
    return _json(res, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/copilot/chat")
def copilot_chat(
    payload: dict[str, Any],
    request: Request,
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    message = payload.get("message") or payload.get("query") if isinstance(payload, dict) else None
    if not isinstance(message, str) or not message.strip():
        raise field_error("message", "问答内容 message 不能为空")
    history = payload.get("history") if isinstance(payload.get("history"), list) else None
    allow_external = bool(payload.get("allow_external", False))

    def stream():
        for ev in run_copilot_chat(
            ctx.db_path, gateway, message, history=history, allow_external=allow_external
        ):
            yield format_sse(ev["data"], event=ev["event"])

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/v2/ai/copilot/plan")
def copilot_plan(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    instruction = payload.get("instruction") if isinstance(payload, dict) else None
    if not isinstance(instruction, str) or not instruction.strip():
        raise field_error("instruction", "指令 instruction 不能为空")
    plan = generate_action_plan(
        ctx,
        instruction,
        payload.get("context") if isinstance(payload.get("context"), dict) else None,
        gateway=gateway,
        allow_external=bool(payload.get("allow_external", False)),
    )
    return _json(plan, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/copilot/apply")
def copilot_apply(
    payload: dict[str, Any],
    if_match: int = Depends(if_match_dependency),
    idempotency_key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    plan_id = payload.get("plan_id") if isinstance(payload, dict) else None
    if not isinstance(plan_id, str) or not plan_id:
        raise field_error("plan_id", "缺少 plan_id")
    selected = payload.get("selected_item_ids")
    if selected is None and isinstance(payload.get("item_ids"), list):
        selected = payload["item_ids"]
    if not isinstance(selected, list):
        raise field_error("selected_item_ids", "selected_item_ids 须为数组")
    res = apply_action_plan(
        ctx,
        plan_id,
        [str(s) for s in selected],
        if_match=if_match,
        idempotency_key=idempotency_key,
        overrides=payload.get("overrides") if isinstance(payload.get("overrides"), dict) else None,
    )
    if res.get("_replayed"):
        return JSONResponse(
            content=res["body"],
            headers={"ETag": f'"rev-{res["revision"]}"'},
        )
    return _json(res["data"], int(res["revision"]))


@router.post("/api/v2/ai/copilot/undo")
def copilot_undo(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    apply_batch_id = body.get("apply_batch_id")
    audit_ids = body.get("audit_ids")
    if audit_ids is not None and not isinstance(audit_ids, list):
        raise field_error("audit_ids", "audit_ids 须为数组")
    res = undo_action_apply(
        ctx,
        apply_batch_id=apply_batch_id if isinstance(apply_batch_id, str) else None,
        audit_ids=audit_ids,
    )
    return _json(res, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/material/run-sync")
def material_run_sync(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise field_error("text", "材料正文 text 不能为空")
    allow_external = bool(payload.get("allow_external", False))
    gateway.preflight(allow_external=allow_external, purpose="material_extract")
    res = run_material_pipeline(
        ctx, text=text, gateway=gateway, allow_external=allow_external,
        max_tokens=int(payload.get("max_tokens") or 4096),
    )
    return _json(res, _current_rev(ctx.db_path))

"""AI HTTP routes under /api/v2 (gateway, material jobs, precheck, copilot, usage)."""

from __future__ import annotations

import json
import math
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
from app.modules.ai.adjudicator import counts_by_status, load_whitelist
from app.modules.ai.command_bus import create_imported_record
from app.modules.ai.field_review import run_field_review
from app.modules.ai.gateway import AiGateway, get_ai_gateway
from app.modules.ai.material_history import record_applied, record_request, record_review
from app.modules.ai.material_links import validate_material_relations
from app.modules.ai.material_review import (
    build_review_preview,
    precheck_record_for_apply,
    material_update_changes,
    resolve_operation,
    resolve_record_target_id,
)
from app.modules.ai.material_store import (
    TARGET_KINDS,
    apply_validated_relation,
    build_requirement_item_for_save,
    build_requirement_link_target,
    ensure_material_document,
    find_application_mapping,
    query_material_sources,
    query_relation_evidences_for_target,
    record_application_snapshot,
)
from app.modules.ai.material_v5 import (
    normalize_document_type,
    normalize_extraction_mode,
    normalize_relevance_policy,
)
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
from app.modules.ai.prompts import material_extract
from app.modules.knowledge.service import get_vector_client
from app.modules.records.application.handlers import update_record
from app.modules.records.queries import get_record_detail
from app.modules.requirements.application.service import save_requirement
from app.modules.requirements.queries import list_requirement_links
from app.platform.db import engine
from app.platform.events.hub import format_sse
from app.platform.sandbox import RUNTIME_DIR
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
        material = {}
        if job["kind"] == "ai.material":
            source = json.loads(job["payload_json"] or "{}")
            material = {"source_text": source.get("text"), "source_module": source.get("module_id"),
                        "applied_ids": [r[0] for r in conn.execute(
                            "SELECT candidate_id FROM ai_material_applications WHERE job_id=?", (job_id,)
                        )]}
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
        **material,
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
        "triage": (result or {}).get("triage") if isinstance(result, dict) else None,
        "relevance": (result or {}).get("relevance") if isinstance(result, dict) else None,
        "dedup": (result or {}).get("dedup") if isinstance(result, dict) else None,
        "enrich": (result or {}).get("enrich") if isinstance(result, dict) else None,
        "infer_risk": (result or {}).get("infer_risk") if isinstance(result, dict) else None,
        "precision_review": (result or {}).get("precision_review") if isinstance(result, dict) else None,
        "atomic_split": (result or {}).get("atomic_split") if isinstance(result, dict) else None,
        "precision_rules": (result or {}).get("precision_rules") if isinstance(result, dict) else None,
        "document_summary": (result or {}).get("document_summary") if isinstance(result, dict) else "",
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


def _require_material_test_db(request: Request) -> None:
    manager = getattr(request.app.state, "env_manager", None)
    if ((manager and manager.environment != "test") or
            request.app.state.ctx.db_path.resolve() == (RUNTIME_DIR / "db/board.sqlite3").resolve()):
        raise field_error("pipeline_version", "分层分析试用仅在测试环境开放")


def _check_material_environment(request: Request, payload: dict) -> None:
    if payload.get("pipeline_version") != "layered":
        return
    _require_material_test_db(request)
    if type(payload.get("allow_external", False)) is not bool:
        raise field_error("allow_external", "外发许可须为布尔值")
    kinds = payload.get("kinds")
    if kinds is not None and (not isinstance(kinds, list) or not kinds or
                              not all(isinstance(k, str) and k in TARGET_KINDS for k in kinds)):
        raise field_error("kinds", "请选择有效线索类型")
    for key in ("max_cost_yuan", "max_tokens", "chunk_chars"):
        value = payload.get(key)
        if value is None:
            continue
        if (type(value) not in (float, int) or not 0 < value < 1e12 or not math.isfinite(value)
                or (key != "max_cost_yuan" and type(value) is not int)):
            raise field_error(key, "预算或分段长度无效")
    mid = payload.get("module_id")
    if mid is not None:
        with engine.connection(request.app.state.ctx.db_path, readonly=True) as conn:
            if type(mid) is not int or mid <= 0 or mid >= 2**63 or not conn.execute(
                "SELECT id FROM modules WHERE id=? AND kind='formal' AND archived=0 AND deleted=0", (mid,)
            ).fetchone():
                raise field_error("module_id", "请选择有效模块")


def _material_mode_options(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        mode = normalize_extraction_mode(payload.get("extraction_mode") or "balanced")
        raw_doc_type = payload.get("document_type")
        doc_type = normalize_document_type(raw_doc_type)
    except ValueError as exc:
        raise field_error("extraction_mode", str(exc)) from exc
    if raw_doc_type not in (None, "") and doc_type is None:
        raise field_error("document_type", f"不支持的 document_type: {raw_doc_type!r}")
    try:
        rel_policy = normalize_relevance_policy(payload.get("relevance_policy") or "advisory")
    except ValueError as exc:
        raise field_error("relevance_policy", str(exc)) from exc
    version = payload.get("pipeline_version", "v11")
    if version not in ("v11", "layered"):
        raise field_error("pipeline_version", "未知的材料分析版本")
    if version == "layered" and payload.get("module_id") is not None and type(payload["module_id"]) is not int:
        raise field_error("module_id", "请选择有效模块")
    raw_compact_recall = payload.get("do_compact_recall")
    if raw_compact_recall is not None and type(raw_compact_recall) is not bool:
        raise field_error("do_compact_recall", "do_compact_recall 须为布尔值")
    raw_precision_review = payload.get("do_precision_review")
    if raw_precision_review is not None and type(raw_precision_review) is not bool:
        raise field_error("do_precision_review", "do_precision_review 须为布尔值")
    raw_atomic_split = payload.get("do_atomic_split")
    if raw_atomic_split is not None and type(raw_atomic_split) is not bool:
        raise field_error("do_atomic_split", "do_atomic_split 须为布尔值")
    raw_precision_rules = payload.get("do_precision_rules")
    if raw_precision_rules is not None and type(raw_precision_rules) is not bool:
        raise field_error("do_precision_rules", "do_precision_rules 须为布尔值")
    raw_atomic_policy = payload.get("atomic_split_policy") or "selective"
    if raw_atomic_policy not in ("all", "selective"):
        raise field_error("atomic_split_policy", "atomic_split_policy 仅支持 all 或 selective")
    raw_atomic_max_parents = payload.get("atomic_max_parents", 8)
    if type(raw_atomic_max_parents) is not int or raw_atomic_max_parents < 1:
        raise field_error("atomic_max_parents", "atomic_max_parents 须为正整数")
    return {
        "pipeline_version": version,
        "extraction_mode": mode,
        "relevance_policy": rel_policy,
        "document_type": doc_type,
        "force_extract": bool(payload.get("force_extract", False)),
        "do_infer_risk": bool(payload.get("do_infer_risk", False)),
        "do_compact_recall": raw_compact_recall,
        "do_precision_review": raw_precision_review,
        "do_atomic_split": bool(raw_atomic_split) if raw_atomic_split is not None else None,
        "do_precision_rules": bool(raw_precision_rules) if raw_precision_rules is not None else None,
        "atomic_split_policy": str(raw_atomic_policy),
        "atomic_max_parents": int(raw_atomic_max_parents),
    }


def _material_source(payload: dict) -> dict:
    name = payload.get("filename")
    return {
        "filename": name if isinstance(name, str) else None,
        "source_type": "file" if name and isinstance(name, str) else "text",
    }


@router.post("/api/v2/ai/material/jobs", dependencies=[Depends(_ai_jobs_rate_limit)])
def create_material_job(
    request: Request,
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise field_error("text", "材料正文 text 不能为空")
    _check_material_environment(request, payload)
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
        **_material_mode_options(payload),
        **_material_source(payload),
    }
    job_id = ctx.job_queue.enqueue("ai.material", body, max_attempts=10)
    record_request(ctx.db_path, job_id, "queued", body)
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


@router.get("/api/v2/ai/material/jobs")
def list_material_jobs(ctx: AppContext = Depends(get_context), offset: int = 0):
    if offset < 0:
        raise field_error("offset", "起始位置不能为负数")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rows = conn.execute(
            """SELECT id AS job_id, created_at, status, progress,
                      coalesce(nullif(json_extract(payload_json,'$.filename'),''),
                               substr(json_extract(payload_json,'$.text'),1,48)) AS title
               FROM job_queue WHERE kind='ai.material'
               ORDER BY created_at DESC, id DESC LIMIT 21 OFFSET ?""", (offset,),
        ).fetchall()
        return _json({"items": [dict(r) for r in rows[:20]], "more": len(rows) > 20},
                     int(engine.current_revision(conn)))


@router.get("/api/v2/ai/jobs/{job_id}")
def get_ai_job(job_id: str, ctx: AppContext = Depends(get_context), compact: bool = False):
    if compact:
        with engine.connection(ctx.db_path, readonly=True) as conn:
            row = conn.execute("SELECT id AS job_id,kind,status,progress,progress_message FROM job_queue WHERE id=?", (job_id,)).fetchone()
            if row and row["status"] in ("queued", "running"):
                return _json(dict(row), int(engine.current_revision(conn)))
    data = _load_job(ctx.db_path, job_id)
    return _json(data, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/jobs/{job_id}/cancel")
def cancel_ai_job(job_id: str, ctx: AppContext = Depends(get_context)):
    existing = _load_job(ctx.db_path, job_id)
    ctx.job_runner.cancel(job_id)
    ctx.job_queue.cancel(job_id)
    if existing["kind"] == "ai.material":
        record_request(ctx.db_path, job_id, "cancel_requested", {})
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
    if existing["kind"] == "ai.material":
        record_request(ctx.db_path, job_id, "resume", body)
    emit_job_progress(ctx.db_path, ctx.hub, job_id, "queued", float(existing["progress"] or 0.0), "任务已恢复排队", persist_queue_progress=False)
    return _json(_load_job(ctx.db_path, job_id), rev)


@router.post("/api/v2/ai/material/decisions")
def material_decisions(payload: dict[str, Any], ctx: AppContext = Depends(get_context)):
    """Record explicit review choices only. This endpoint cannot apply a candidate."""
    job_id, items = payload.get("job_id"), payload.get("items")
    if not isinstance(job_id, str) or not job_id or not isinstance(items, list) or not items:
        raise field_error("items", "需要任务编号和审阅记录")
    job = _load_job(ctx.db_path, job_id)
    if job["kind"] != "ai.material" or job["status"] not in ("succeeded", "paused_budget"):
        raise field_error("job_id", "当前任务没有可审阅的材料结果")
    ids = {c.get("candidate_id") for c in job["candidates"] + job["rejected_candidates"]}
    seen = set()
    review = []
    for entry in items:
        cid = entry.get("candidate_id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or cid not in ids or cid in seen:
            raise field_error("candidate_id", "候选不属于本次审阅或重复")
        seen.add(cid)
        decision = entry.get("decision")
        if decision not in ("pending", "accepted", "rejected", "merged"):
            raise field_error("decision", "未知审阅操作")
        target = entry.get("merged_into")
        if decision == "merged" and (not isinstance(target, str) or target == cid or target not in ids):
            raise field_error("merged_into", "合并目标无效")
        fields = entry.get("reviewed_fields")
        if fields is not None and not isinstance(fields, dict):
            raise field_error("reviewed_fields", "审阅字段须为对象")
        review.append({"candidate_id": cid, "decision": decision,
                       "merged_into": target if decision == "merged" else None,
                       **({"reviewed_fields": fields} if fields is not None else {})})
    saved = record_review(ctx.db_path, job_id, "decision", {"items": review})
    return _json({"recorded": saved}, _current_rev(ctx.db_path))


@router.post("/api/v2/ai/material/review-preview")
def material_review_preview(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    job_id = body.get("job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise field_error("job_id", "缺少 job_id")
    job_data = _load_job(ctx.db_path, job_id)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = build_review_preview(conn, ctx.db_path, job_data, body)
        rev = int(engine.current_revision(conn))
    return _json(data, rev)


@router.post("/api/v2/ai/material/apply")
def apply_material(
    request: Request,
    payload: dict[str, Any],
    if_match: int = Depends(if_match_dependency),
    idempotency_key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise field_error("job_id", "缺少 job_id")
    job_data = _load_job(ctx.db_path, job_id)
    job_result = job_data.get("result") if isinstance(job_data.get("result"), dict) else {}
    version = job_result.get("pipeline_version", "v11")
    if version not in ("v11", "layered"):
        raise field_error("pipeline_version", "未知任务版本，不能写入")
    layered = version == "layered"
    if layered:
        _require_material_test_db(request)
    all_cands = list(job_data.get("candidates") or []) + list(job_result.get("rejected_candidates") or [])
    by_cid = {c["candidate_id"]: c for c in all_cands if isinstance(c, dict) and c.get("candidate_id")}

    raw_selected = payload.get("selected")
    if raw_selected is None and isinstance(payload.get("candidate_ids"), list):
        raw_selected = [{"candidate_id": cid} for cid in payload["candidate_ids"]]
    if not isinstance(raw_selected, list) or not raw_selected:
        raise field_error("selected", "selected 须为 1 条以上非空数组")

    merged_ids = {e["candidate_id"] for e in raw_selected if isinstance(e, dict)
                  and isinstance(e.get("candidate_id"), str) and e.get("review_merged") is True}
    req_kinds = payload.get("requested_kinds", payload.get("kinds"))
    if req_kinds is None:
        req_kinds = job_result.get("requested_kinds")
    if req_kinds is not None:
        if not isinstance(req_kinds, list) or not all(isinstance(k, str) for k in req_kinds):
            raise field_error("requested_kinds", "requested_kinds 须为字符串数组")
        req_kinds_set = set(req_kinds)
    else:
        req_kinds_set = None

    from app.modules.records.application.precheck_local import local_precheck

    acknowledgements = payload.get("acknowledgements") if isinstance(payload.get("acknowledgements"), list) else None
    req_hash = hash_request_body(payload)

    prepared: list[tuple[dict, str, dict, dict]] = []
    pre_failed: list[dict] = []
    progress_ids = []
    for entry in ([] if layered else raw_selected):
        if isinstance(entry, str):
            cid, overrides = entry, None
        elif isinstance(entry, dict):
            cid, overrides = entry.get("candidate_id"), entry.get("overrides")
        else:
            cid, overrides = None, None
        if overrides is not None and not isinstance(overrides, dict):
            pre_failed.append({
                "candidate_id": cid if isinstance(cid, str) else None,
                "status": "failed",
                "error": "overrides 须为对象",
                "error_code": "invalid_overrides",
            })
            continue
        cand = by_cid.get(cid) if isinstance(cid, str) else None
        if cand is None:
            pre_failed.append({
                "candidate_id": cid,
                "status": "failed",
                "error": "候选 ID 不属于该材料任务结果",
                "error_code": "candidate_not_found",
            })
            continue
        if (overrides or {}).get("progress_note", (cand.get("data") or {}).get("progress_note")) is not None:
            progress_ids.append(cid)
        if cid in progress_ids and (
            (overrides or {}).get("operation", cand.get("operation")) != "update" or cand.get("kind") not in ("task", "risk", "agenda")
            or (overrides or {}).get("kind", cand.get("kind")) != cand.get("kind")
        ):
            raise field_error("progress_note", "只能为已有工作项、风险或事项追加进展")
        kind, data = prepare_candidate_for_apply(cand, overrides, ctx.db_path)
        if req_kinds_set is not None and kind not in req_kinds_set:
            pre_failed.append({
                "candidate_id": cid,
                "status": "failed",
                "error": f"候选类型 {kind or '未知'} 不在本次请求的 requested_kinds 内，已过滤",
                "error_code": "kind_not_requested",
            })
            continue
        if kind == "requirement":
            prepared.append(({
                "candidate_id": cid,
                "status": cand.get("status"),
                "reason_codes": cand.get("reason_codes") or [],
                "overrides": overrides or {},
            }, kind, data, cand))
            continue
        if kind in ("task", "risk", "agenda"):
            try:
                with engine.connection(ctx.db_path, readonly=True) as conn_ro:
                    _rec_op, pc = precheck_record_for_apply(ctx.db_path, conn_ro, kind, cand, data, overrides)
            except AppError as exc:
                pre_failed.append({
                    "candidate_id": cid,
                    "status": "failed",
                    "error": exc.message,
                    "error_code": exc.code,
                })
                continue
        else:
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
        prepared.append(({"candidate_id": cid, "status": cand.get("status"), "reason_codes": cand.get("reason_codes") or [], "overrides": overrides or {}}, kind, data, cand))

    results: list[dict] = []
    relation_results: list[dict] = []
    envelope: dict[str, Any] = {"data": {}}
    candidate_map: dict[str, dict[str, Any]] = {}
    doc_id = ""
    conflict_preview: list[dict] = []

    with ctx.uow(source="ai_material") as uow:
        cached = lookup(uow.conn, idempotency_key, req_hash)
        if cached is not None:
            body, cached_rev = cached
            return JSONResponse(content=body, headers={"ETag": f'"rev-{cached_rev}"'})
        verify_if_match(if_match, int(engine.current_revision(uow.conn)))

        if layered:
            if "selected" not in payload:
                raise field_error("selected", "请明确选择要提交的事项")
            current = uow.conn.execute("SELECT kind,status,result_json FROM job_queue WHERE id=?", (job_id,)).fetchone()
            if (not current or current[0] != "ai.material" or current[1] != "succeeded"
                    or json.loads(current[2] or "{}") != job_result):
                raise AppError("stale_preview", "任务状态已改变，请重新预览", 409)
            acknowledgements = None
            if payload.get("proposed_at") or not all(isinstance(e, dict) and
                    isinstance(e.get("preview_token"), str) for e in raw_selected):
                raise field_error("preview_token", "分层分析须先确认最新预览")
            preview = build_review_preview(uow.conn, ctx.db_path, job_data, payload, prepared=prepared)
            seen, targets = set(), set()
            for entry, item in zip(raw_selected, preview["items"], strict=True):
                cid, target = item["candidate_id"], item["target"]
                if not item["can_apply"] or entry["preview_token"] != item.get("preview_token"):
                    raise AppError("stale_preview", "目标或变更内容已变化，请重新预览并确认", 409)
                key = (item["kind"], str(target["id"])) if target else None
                if cid in seen or (key and key in targets) or find_application_mapping(uow.conn, job_id, cid):
                    raise field_error("selected", "同一事项或目标不可重复提交")
                seen.add(cid)
                if key:
                    targets.add(key)

        source_text = job_result.get("text") if isinstance(job_result.get("text"), str) else ""
        prompt_version = str(job_result.get("prompt_version") or material_extract.PROMPT_VERSION)
        filename = str(payload.get("filename") or "") if isinstance(payload.get("filename"), str) else ""

        # Phase 1: create/update entities and persist candidate snapshots, evidences and target mappings
        for idx, (meta, kind, data, cand) in enumerate(prepared):
            cid = meta["candidate_id"]
            sp = f"sp_mat_{idx}"
            uow.conn.execute(f"SAVEPOINT {sp}")
            try:
                doc_id = ensure_material_document(
                    uow, job_id, source_text, prompt_version, filename=filename
                )
                merged_data = dict(cand.get("data") or {})
                for k_ov, v_ov in (meta.get("review_input", meta.get("overrides")) or {}).items():
                    if v_ov is None:
                        merged_data.pop(k_ov, None)
                    else:
                        merged_data[k_ov] = v_ov

                existing_mapping = find_application_mapping(uow.conn, job_id, cid)
                if existing_mapping is not None and existing_mapping["target_kind"] == kind:
                    target_id_str = str(existing_mapping["target_id"])
                    native_id: Any = int(target_id_str) if kind != "requirement" and target_id_str.isdigit() else target_id_str
                    operation = str(existing_mapping.get("operation") or "create")
                    applied_payload = dict(merged_data)
                    mapped_already = True
                elif kind == "requirement":
                    req_op = (meta.get("overrides") or {}).get("operation") or cand.get("operation") or data.get("operation") or "create"
                    if req_op == "link":
                        target_id_str = build_requirement_link_target(uow.conn, data)
                        native_id = target_id_str
                        operation = "link"
                        applied_payload = {"target_requirement_id": target_id_str}
                    else:
                        req_item, is_create, operation = build_requirement_item_for_save(
                            uow.conn,
                            data,
                            cand,
                            meta.get("overrides"),
                            material_proposed_at=payload.get("proposed_at") or job_result.get("material_date"),
                        )
                        full_links = list_requirement_links(uow.conn)
                        saved = save_requirement(uow, req_item, full_links, is_create)
                        target_id_str = str(saved["id"])
                        native_id = saved["id"]
                        applied_payload = dict(req_item)
                    mapped_already = False
                else:
                    rec_op = resolve_operation(cand, data, meta.get("overrides"), allowed=("create", "update", "link"))
                    if rec_op == "create":
                        created = create_imported_record(uow, kind, data, acknowledgements)
                        operation = "create"
                        target_id_str = str(created.get("id"))
                        native_id = created.get("id")
                        applied_payload = dict(data)
                    elif rec_op == "update":
                        rid = resolve_record_target_id(uow.conn, kind, cand, data, meta.get("overrides"))
                        changes = material_update_changes(uow.conn, kind, rid, data, meta.get("overrides"))
                        upd = update_record(uow, kind, rid, changes, acknowledgements=acknowledgements)
                        operation = "update"
                        native_id = rid
                        target_id_str = str(rid)
                        applied_payload = dict(upd.get("item") or {})
                    else:
                        rid = resolve_record_target_id(uow.conn, kind, cand, data, meta.get("overrides"))
                        operation = "link"
                        native_id = rid
                        target_id_str = str(rid)
                        applied_payload = dict(get_record_detail(uow.conn, kind, rid) or {})
                    mapped_already = False

                reused = mapped_already
                if not mapped_already:
                    record_application_snapshot(
                        uow,
                        job_id=job_id,
                        document_id=doc_id,
                        candidate=dict(cand, review_merged=True) if cid in merged_ids else cand,
                        target_kind=kind,
                        target_id=target_id_str,
                        operation=operation,
                        overrides=meta.get("review_input", meta.get("overrides")),
                        merged_data=merged_data,
                        applied_data=applied_payload,
                    )
                candidate_map[cid] = {"kind": kind, "target_id": target_id_str, "native_id": native_id}
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "candidate_id": cid,
                    "status": "applied",
                    "id": native_id,
                    "kind": kind,
                    "target_kind": kind,
                    "target_id": target_id_str,
                    "operation": operation,
                    "reused": reused,
                    "overridden_check": meta.get("status") not in (None, "accepted"),
                })
                if not reused and meta.get("status") != "accepted":
                    uow.add_audit(
                        "ai_material.overridden_check", kind, native_id, None,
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

        # Phase 2: only explicit payload.relations matching job-verified relations are written
        cand_by_id = {str(k): v for k, v in by_cid.items()}
        job_whitelist = load_whitelist(uow.conn)
        job_rel_raw = job_result.get("relations") if isinstance(job_result.get("relations"), list) else []
        job_verified = validate_material_relations(job_rel_raw, list(by_cid.values()), job_whitelist)
        conflict_preview = job_verified["conflicts_preview"]
        verified_keys = {
            (r["src"], r["dst"], r["type"], r["evidence_id"]) for r in job_verified["relations"]
        }

        submitted = payload.get("relations") if isinstance(payload.get("relations"), list) else []
        relations_to_write: list[dict] = []
        seen_sub_keys: set[tuple] = set()
        for entry in submitted:
            check_one = validate_material_relations([entry], list(by_cid.values()), job_whitelist)
            if check_one["relations"]:
                canon = check_one["relations"][0]
                key = (canon["src"], canon["dst"], canon["type"], canon["evidence_id"])
                if key in verified_keys:
                    if key not in seen_sub_keys:
                        seen_sub_keys.add(key)
                        relations_to_write.append(canon)
                    continue
                err_code, err_msg = "relation_not_verified", "提交的关系不在本任务已验证关系内，或端点/evidence_id 与已验证结果不一致"
            else:
                rej0 = check_one["rejected"][0] if check_one["rejected"] else None
                err_code = (rej0 or {}).get("code") or "relation_not_verified"
                err_msg = (rej0 or {}).get("message") or "提交的关系未通过本地校验，不属于可入库的已验证关系"
                key = None
            eid_sub = entry.get("evidence_id") if isinstance(entry, dict) and isinstance(entry.get("evidence_id"), str) else None
            relation_results.append({
                "src": entry.get("src") if isinstance(entry, dict) else None,
                "dst": entry.get("dst") if isinstance(entry, dict) else None,
                "type": entry.get("type") if isinstance(entry, dict) else None,
                "evidence_id": eid_sub, "status": "failed", "ok": False,
                "error": err_msg, "error_code": err_code,
            })

        full_candidate_map: dict[str, dict] = {}
        for mrow in uow.conn.execute(
            "SELECT candidate_id, target_kind, target_id FROM ai_material_applications WHERE job_id = ?",
            (job_id,),
        ).fetchall():
            full_candidate_map[str(mrow[0])] = {"kind": str(mrow[1]), "target_id": str(mrow[2])}
        full_candidate_map.update(candidate_map)

        for r_idx, rel in enumerate(relations_to_write):
            sp_r = f"sp_rel_{r_idx}"
            uow.conn.execute(f"SAVEPOINT {sp_r}")
            try:
                applied_info = apply_validated_relation(uow, rel, full_candidate_map, cand_by_id, job_id=job_id)
                uow.conn.execute(f"RELEASE SAVEPOINT {sp_r}")
                relation_results.append({
                    **applied_info,
                    "src": applied_info.get("src") or rel["src"],
                    "dst": applied_info.get("dst") or rel["dst"],
                    "submitted_src": rel["src"],
                    "submitted_dst": rel["dst"],
                    "type": rel["type"],
                    "evidence_id": rel.get("evidence_id"),
                    "status": "applied",
                    "ok": True,
                })
            except AppError as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp_r}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp_r}")
                relation_results.append({
                    "src": rel["src"], "dst": rel["dst"], "type": rel["type"],
                    "evidence_id": rel.get("evidence_id"), "status": "failed", "ok": False,
                    "error": exc.message, "error_code": exc.code,
                })
            except Exception as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp_r}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp_r}")
                relation_results.append({
                    "src": rel["src"], "dst": rel["dst"], "type": rel["type"],
                    "evidence_id": rel.get("evidence_id"), "status": "failed", "ok": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}", "error_code": "relation_apply_error",
                })

        all_results = results + pre_failed
        data_obj = {
            "job_id": job_id,
            "document_id": doc_id if results else None,
            "results": all_results,
            "applied_count": sum(1 for r in all_results if r["status"] == "applied"),
            "failed_count": sum(1 for r in all_results if r["status"] == "failed"),
            "relations": relation_results,
            "relation_results": relation_results,
            "relation_applied_count": sum(1 for r in relation_results if r["status"] == "applied"),
            "relation_failed_count": sum(1 for r in relation_results if r["status"] == "failed"),
            "conflict_preview": conflict_preview,
        }
        envelope = {"data": data_obj}
        if idempotency_key:
            uow.save_idempotency(idempotency_key, req_hash, envelope)

    record_applied(ctx.db_path, job_id)
    record_review(ctx.db_path, job_id, "submission", {
        "progress_only": progress_ids,
        "results": [{k: item[k] for k in ("candidate_id", "status", "target_kind", "target_id",
                     "operation", "reused", "error_code", "overridden_check") if k in item}
                    for item in all_results],
        "relations": [{k: v for k, v in rel.items() if k != "error"} for rel in relation_results],
    })
    body = {"data": data_obj, "revision": int(uow.revision)}
    return JSONResponse(content=body, headers={"ETag": f'"rev-{uow.revision}"'})


@router.get("/api/v2/ai/material/sources/{target_kind}/{target_id}")
def get_material_sources(
    target_kind: str,
    target_id: str,
    ctx: AppContext = Depends(get_context),
):
    if target_kind not in TARGET_KINDS:
        raise field_error("target_kind", f"非法的目标类型 kind：{target_kind}，仅允许 requirement/task/risk/agenda")
    if not isinstance(target_id, str) or not target_id.strip():
        raise field_error("target_id", "target_id 不能为空")
    tid = target_id.strip()
    with engine.connection(ctx.db_path, readonly=True) as conn:
        items = query_material_sources(conn, target_kind, tid)
        rel_evs = query_relation_evidences_for_target(conn, target_kind, tid)
        rev = int(engine.current_revision(conn))
    merged_evs: list[dict] = []
    seen_ev: set[str] = set()
    for it in items:
        for ev in it["evidences"]:
            if ev["evidence_id"] not in seen_ev:
                seen_ev.add(ev["evidence_id"])
                merged_evs.append(ev)
    data = {
        "target_kind": target_kind,
        "target_id": tid,
        "items": items,
        "total": len(items),
        "source_text": items[0]["source_text"] if items else "",
        "candidate_snapshot": items[0]["candidate_snapshot"] if items else None,
        "evidences": merged_evs,
        "relation_evidences": rel_evs,
    }
    return _json(data, rev)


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
    request: Request,
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise field_error("text", "材料正文 text 不能为空")
    _check_material_environment(request, payload)
    allow_external = bool(payload.get("allow_external", False))
    gateway.preflight(allow_external=allow_external, purpose="material_extract")
    options = _material_mode_options(payload)
    sync_id = None
    if options["pipeline_version"] == "layered":
        import uuid
        sync_id = uuid.uuid4().hex
        now = datetime.now(UTC).isoformat()
        with engine.connection(ctx.db_path) as conn:
            conn.execute("INSERT INTO job_queue (id,kind,payload_json,status,run_at,created_at,updated_at) "
                         "VALUES (?, 'ai.material', ?, 'running', ?, ?, ?)",
                         (sync_id, json.dumps(payload, ensure_ascii=False), now, now, now))
            conn.commit()
    status = "failed"
    try:
        res = run_material_pipeline(
            ctx, text=text, job_id=sync_id, gateway=gateway, allow_external=allow_external,
            archive_source={"channel": "sync", **_material_source(payload)},
            kinds=payload.get("kinds"), module_id=payload.get("module_id"),
            chunk_chars=int(payload.get("chunk_chars") or 1200),
            max_tokens=int(payload.get("max_tokens") or 4096), **options,
        )
        status = res["status"]
    finally:
        if sync_id:
            with engine.connection(ctx.db_path) as conn:
                conn.execute("UPDATE job_queue SET status=?,updated_at=? WHERE id=? AND status='running'",
                             (status, datetime.now(UTC).isoformat(), sync_id))
                conn.commit()
    return _json(res, _current_rev(ctx.db_path))

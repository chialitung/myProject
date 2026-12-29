"""JobRunner integration for AI pipelines and knowledge background jobs."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

from app.modules.ai.errors import AiDisabledError, BudgetExceededError, ExternalConsentRequired
from app.modules.ai.gateway import get_ai_gateway, recover_stale_reservations
from app.modules.ai.pipeline.copilot import generate_action_plan
from app.modules.ai.pipeline.material import emit_job_progress, run_material_pipeline
from app.modules.ai.pipeline.precheck import batch_precheck_with_local_first, deep_precheck_one
from app.modules.knowledge.service import (
    build_full_index,
    cleanup_stale_generations,
    run_incremental_once,
)


def register_ai_jobs(ctx: Any) -> None:
    """Idempotently register AI and knowledge handlers on ctx.job_runner."""
    if getattr(ctx, "_ai_jobs_registered", False):
        return
    ctx._ai_jobs_registered = True

    def on_material_progress(job_id: str, status: str):
        def cb(progress: float, message: str) -> None:
            try:
                emit_job_progress(ctx.db_path, ctx.hub, job_id, status, progress, message)
            except Exception:
                pass

        return cb

    def handle_material(job_ctx: Any) -> dict:
        payload = job_ctx.payload if isinstance(job_ctx.payload, dict) else {}
        job_id = job_ctx.job_id
        text = str(payload.get("text") or "")
        allow_external = bool(payload.get("allow_external", False))
        gateway = get_ai_gateway(ctx)
        emit_job_progress(ctx.db_path, ctx.hub, job_id, "running", 0.01, "材料任务已启动")

        max_tokens = payload.get("max_tokens")
        max_cost = payload.get("max_cost_yuan")
        now = datetime.now(UTC).isoformat()
        from app.platform.db import engine

        conn = engine.connect(ctx.db_path)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO ai_job_budgets "
                "(job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
                "VALUES (?, ?, ?, 0, 0, ?)",
                (job_id, max_tokens, max_cost, now),
            )
            conn.commit()
        finally:
            conn.close()

        try:
            result = run_material_pipeline(
                ctx,
                text=text,
                job_id=job_id,
                archive_source={"channel": "background", "filename": payload.get("filename"),
                                "source_type": payload.get("source_type"), "max_cost_yuan": max_cost},
                gateway=gateway,
                allow_external=allow_external,
                kinds=payload.get("kinds"),
                module_id=payload.get("module_id"),
                max_tokens=int(max_tokens or 4096),
                chunk_chars=int(payload.get("chunk_chars") or 1200),
                pipeline_version=payload.get("pipeline_version", "v11"),
                extraction_mode=str(payload.get("extraction_mode") or "balanced"),
                relevance_policy=str(payload.get("relevance_policy") or "advisory"),
                document_type=payload.get("document_type"),
                force_extract=bool(payload.get("force_extract", False)),
                do_infer_risk=bool(payload.get("do_infer_risk", False)),
                do_compact_recall=payload.get("do_compact_recall") if type(payload.get("do_compact_recall")) is bool else None,
                do_precision_review=payload.get("do_precision_review") if type(payload.get("do_precision_review")) is bool else None,
                do_atomic_split=payload.get("do_atomic_split") if type(payload.get("do_atomic_split")) is bool else None,
                do_precision_rules=payload.get("do_precision_rules") if type(payload.get("do_precision_rules")) is bool else None,
                atomic_split_policy=str(payload.get("atomic_split_policy") or "selective"),
                atomic_max_parents=int(payload.get("atomic_max_parents") or 8),
                cancel_event=job_ctx.cancel_event,
                on_progress=on_material_progress(job_id, "running"),
            )
        except (AiDisabledError, ExternalConsentRequired) as exc:
            lease_token = str(job_ctx.job.get("lease_token") or "") if isinstance(job_ctx.job, dict) else ""
            err = {"code": exc.code, "message": exc.message}
            ctx.job_queue.fail_or_retry(job_id, lease_token, err, retryable=False)
            emit_job_progress(ctx.db_path, ctx.hub, job_id, "failed", 0.0, exc.message)
            return {"status": "failed", "error": exc.message, "error_code": exc.code, "candidates": []}
        except BudgetExceededError as exc:
            result = {
                "status": "paused_budget",
                "job_id": job_id,
                "candidates": [],
                "counts": {"accepted": 0, "needs_review": 0, "rejected": 0, "total": 0},
                "budget_details": exc.details,
            }
            import json

            conn = engine.connect(ctx.db_path)
            try:
                conn.execute(
                    "UPDATE job_queue SET status = 'paused_budget', lease_token = NULL, lease_until = NULL, "
                    "result_json = COALESCE(result_json, ?), updated_at = ? WHERE id = ?",
                    (json.dumps(result, ensure_ascii=False), now, job_id),
                )
                conn.commit()
            finally:
                conn.close()

        final_status = result.get("status") or "succeeded"
        if final_status == "paused_budget":
            conn = engine.connect(ctx.db_path)
            try:
                conn.execute(
                    "UPDATE job_queue SET status = 'paused_budget', lease_token = NULL, lease_until = NULL, "
                    "updated_at = ? WHERE id = ? AND status = 'running'",
                    (datetime.now(UTC).isoformat(), job_id),
                )
                conn.commit()
            finally:
                conn.close()
            emit_job_progress(ctx.db_path, ctx.hub, job_id, "paused_budget", 0.5, "已达预算上限，任务暂停")
        else:
            emit_job_progress(
                ctx.db_path, ctx.hub, job_id, "succeeded", 1.0,
                f"完成：{result.get('counts', {}).get('total', 0)} 条候选",
            )
        return result

    def handle_precheck(job_ctx: Any) -> dict:
        payload = job_ctx.payload if isinstance(job_ctx.payload, dict) else {}
        gateway = get_ai_gateway(ctx)
        if isinstance(payload.get("items"), list):
            return batch_precheck_with_local_first(
                ctx, payload["items"], gateway=gateway, allow_external=bool(payload.get("allow_external", False))
            )
        kind = str(payload.get("kind") or (payload.get("candidate") or {}).get("kind") or "task")
        candidate = payload.get("candidate") if isinstance(payload.get("candidate"), dict) else {}
        job_ctx.check_cancelled()
        return deep_precheck_one(
            ctx,
            kind,
            candidate,
            gateway=gateway,
            exclude_id=payload.get("exclude_id"),
            use_ai=True,
            allow_external=bool(payload.get("allow_external", False)),
        )

    def handle_knowledge_incr(job_ctx: Any) -> dict:
        job_ctx.check_cancelled()
        n = run_incremental_once(ctx)
        return {"processed_events": n}

    def handle_knowledge_reindex(job_ctx: Any) -> dict:
        job_ctx.check_cancelled()
        run_incremental_once(ctx)
        return build_full_index(ctx, encode_vectors=bool(job_ctx.payload.get("encode_vectors", True)))

    def handle_copilot_plan(job_ctx: Any) -> dict:
        job_ctx.check_cancelled()
        payload = job_ctx.payload if isinstance(job_ctx.payload, dict) else {}
        return generate_action_plan(
            ctx,
            str(payload.get("instruction") or ""),
            payload.get("context"),
            gateway=get_ai_gateway(ctx),
            allow_external=bool(payload.get("allow_external", False)),
        )

    ctx.job_runner.register("ai.material", handle_material)
    ctx.job_runner.register("ai.precheck", handle_precheck)
    ctx.job_runner.register("ai.copilot", handle_copilot_plan)
    ctx.job_runner.register("knowledge.incr", handle_knowledge_incr)
    ctx.job_runner.register("knowledge.reindex", handle_knowledge_reindex)
    from app.modules.knowledge.qa_jobs import register_qa_jobs

    register_qa_jobs(ctx)

    try:
        recover_stale_reservations(ctx.db_path)
        cleanup_stale_generations(ctx.db_path)
    except Exception:
        pass

    stop_event = threading.Event()
    thread_ref: list[threading.Thread | None] = [None]

    def incremental_loop() -> None:
        while not stop_event.wait(5.0):
            try:
                run_incremental_once(ctx)
            except Exception:
                pass

    t = threading.Thread(target=incremental_loop, name="tm2-knowledge-incr", daemon=True)
    thread_ref[0] = t
    t.start()

    def cleanup() -> None:
        stop_event.set()
        th = thread_ref[0]
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)

    add_cleanup = getattr(ctx, "add_cleanup", None)
    if callable(add_cleanup):
        add_cleanup(cleanup)

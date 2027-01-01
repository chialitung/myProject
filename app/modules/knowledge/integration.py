"""Knowledge indexing handlers and per-context incremental worker."""

from __future__ import annotations

import threading
from typing import Any

from app.modules.knowledge.qa_jobs import register_qa_jobs
from app.modules.knowledge.service import (
    build_full_index,
    cleanup_stale_generations,
    run_incremental_once,
)


def register_knowledge_jobs(ctx: Any) -> None:
    if getattr(ctx, "_knowledge_jobs_registered", False):
        return

    def handle_knowledge_incr(job_ctx: Any) -> dict:
        job_ctx.check_cancelled()
        n = run_incremental_once(ctx)
        return {"processed_events": n}

    def handle_knowledge_reindex(job_ctx: Any) -> dict:
        job_ctx.check_cancelled()
        run_incremental_once(ctx)
        return build_full_index(ctx, encode_vectors=bool(job_ctx.payload.get("encode_vectors", True)))

    ctx.job_runner.register("knowledge.incr", handle_knowledge_incr)
    ctx.job_runner.register("knowledge.reindex", handle_knowledge_reindex)
    register_qa_jobs(ctx)

    try:
        cleanup_stale_generations(ctx.db_path)
    except Exception:
        pass

    stop_event = threading.Event()

    def incremental_loop() -> None:
        while not stop_event.wait(5.0):
            try:
                run_incremental_once(ctx)
            except Exception:
                pass

    t = threading.Thread(target=incremental_loop, name="tm2-knowledge-incr", daemon=True)
    t.start()

    def cleanup() -> None:
        stop_event.set()
        if t is not threading.current_thread():
            t.join(timeout=2.0)

    add_cleanup = getattr(ctx, "add_cleanup", None)
    if callable(add_cleanup):
        add_cleanup(cleanup)
    ctx._knowledge_jobs_registered = True

"""Job registration for background QA index synchronisation."""

from __future__ import annotations

from typing import Any

from app.modules.knowledge.file_indexer import sync_qa_index


def register_qa_jobs(ctx: Any) -> None:
    if getattr(ctx, "_qa_jobs_registered", False):
        return

    def handle_qa_sync(job_ctx: Any) -> dict[str, Any]:
        job_ctx.check_cancelled()
        payload = getattr(job_ctx, "payload", None) or {}
        full = bool(payload.get("full", False)) if isinstance(payload, dict) else False
        return sync_qa_index(ctx, full=full)

    ctx.job_runner.register("knowledge.qa_sync", handle_qa_sync)
    ctx._qa_jobs_registered = True

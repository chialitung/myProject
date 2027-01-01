"""Compose job handlers for web environments and one-shot CLI runs."""

from app.bootstrap.context import AppContext
from app.modules.reminders.integration import register_reminder_jobs, tick_reminders


def register_jobs(ctx: AppContext, *, start_reminder_scheduler: bool) -> None:
    from app.modules.ai.integration import register_ai_jobs
    from app.modules.knowledge.integration import register_knowledge_jobs

    register_ai_jobs(ctx)
    register_knowledge_jobs(ctx)
    register_reminder_jobs(ctx, start_scheduler=start_reminder_scheduler)


def run_jobs_tick(db_path, *, send: bool = False, timeout: float = 15.0, **tick_kwargs) -> dict:
    """Synchronous CLI-friendly tick helper (used by `jobs-tick --send=false/true`)."""
    ctx = AppContext(db_path)
    try:
        result = tick_reminders(ctx, **tick_kwargs)
        if send:
            register_reminder_jobs(ctx, start_scheduler=False)
            result["jobs_finished"] = ctx.job_runner.run_until_idle(timeout=timeout)
        return result
    finally:
        ctx.close_services()
        ctx.job_runner.stop(timeout=5.0)

from app.bootstrap.context import AppContext
from app.bootstrap.jobs import register_jobs
from app.modules.ai.integration import register_ai_jobs


def test_ai_alone_then_full_registration_is_idempotent(db_path):
    ctx = AppContext(db_path)
    try:
        register_ai_jobs(ctx)
        assert set(ctx.job_runner.handlers) == {"ai.material", "ai.precheck", "ai.copilot"}
        register_jobs(ctx, start_reminder_scheduler=False)
        handlers = ctx.job_runner.handlers.copy()
        assert {"knowledge.incr", "knowledge.reindex", "knowledge.qa_sync", "reminder.deliver"} <= handlers.keys()
        assert not getattr(ctx, "_reminder_scheduler_state", None)
        cleanups = list(ctx._cleanups)
        register_jobs(ctx, start_reminder_scheduler=False)
        assert ctx.job_runner.handlers == handlers
        assert ctx._cleanups == cleanups
    finally:
        ctx.close_services()
        ctx.job_runner.stop()

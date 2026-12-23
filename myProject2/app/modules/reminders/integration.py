"""Public integration entry points for main.py lifespan wiring and test injection."""

from __future__ import annotations

import threading

from app.modules.reminders.application.delivery import make_deliver_handler, tick_reminders
from app.platform.mail.mailer import set_mailer_factory

__all__ = ["register_reminder_jobs", "run_jobs_tick", "set_mailer_factory", "tick_reminders"]


def register_reminder_jobs(
    ctx,
    *,
    start_scheduler: bool = True,
    interval_seconds: float = 15.0,
) -> None:
    """Idempotently register reminder.deliver handler and optional 15s scheduler thread."""
    if not getattr(ctx, "_reminder_jobs_registered", False) or "reminder.deliver" not in ctx.job_runner.handlers:
        ctx.job_runner.register("reminder.deliver", make_deliver_handler(ctx))
        ctx._reminder_jobs_registered = True

    state = getattr(ctx, "_reminder_scheduler_state", None)
    if start_scheduler and (state is None or not state["thread"].is_alive()):
        stop_event = threading.Event()

        def loop():
            try:
                tick_reminders(ctx)
            except Exception:
                pass
            while not stop_event.wait(float(interval_seconds)):
                try:
                    tick_reminders(ctx)
                except Exception:
                    pass

        thread = threading.Thread(target=loop, name="tm2-reminder-scheduler", daemon=True)

        def stop_scheduler():
            stop_event.set()
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=5.0)

        ctx._reminder_scheduler_state = {"thread": thread, "stop_event": stop_event, "stop": stop_scheduler}
        thread.start()
        ctx.add_cleanup(stop_scheduler)


def run_jobs_tick(db_path, *, send: bool = False, timeout: float = 15.0, **tick_kwargs) -> dict:
    """Synchronous CLI-friendly tick helper (used by `jobs-tick --send=false/true`)."""
    from app.bootstrap.context import AppContext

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

"""Public integration entry points for main.py lifespan wiring and test injection."""

from __future__ import annotations

import threading

from app.modules.reminders.application.delivery import register_delivery_handler, tick_reminders
from app.platform.mail.mailer import set_mailer_factory

__all__ = ["register_reminder_jobs", "set_mailer_factory", "tick_reminders"]


def register_reminder_jobs(
    ctx,
    *,
    start_scheduler: bool = True,
    interval_seconds: float = 15.0,
) -> None:
    """Idempotently register reminder.deliver handler and optional 15s scheduler thread."""
    register_delivery_handler(ctx)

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

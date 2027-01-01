"""Reminder schedule, tick idempotency, crash-safety and delivery authorization tests."""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.bootstrap.context import AppContext
from app.modules.reminders.application.delivery import make_deliver_handler, tick_reminders
from app.modules.reminders.application.plans import (
    create_plan,
    get_workspace_revision,
    save_smtp_and_pause,
)
from app.modules.reminders.integration import (
    register_reminder_jobs,
    set_mailer_factory,
)
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.mail.mailer import clear_mailer_factory


@pytest.fixture
def ctx(db_path):
    c = AppContext(db_path)
    yield c
    clear_mailer_factory(db_path)
    c.close_services()
    c.job_runner.stop(timeout=3.0)


class RecordingMailer:
    def __init__(self, fail_mode: str | None = None):
        self.calls: list = []
        self.fail_mode = fail_mode

    def send(self, message, recipients=None):
        self.calls.append((message, list(recipients or [])))
        if self.fail_mode == "timeout":
            raise TimeoutError("mock timeout")
        return {"ok": True}


def make_plan(ctx, *, name="日报提醒", schedule=None, scope=None, enabled=True, idem=None) -> dict:
    body = {
        "name": name,
        "enabled": enabled,
        "schedule": schedule or {"kind": "daily", "time": "08:00", "timezone": "Asia/Shanghai"},
        "scope": scope if scope is not None else {"recipients": ["a@example.com", "b@example.com"]},
        "template": {"subject": "{plan_name} {date}", "body": "今日摘要："},
    }
    out, _rev, _ = create_plan(ctx, body, idem or f"plan-{time.time_ns()}")
    return out["data"]


def run_jobs_until_idle(ctx) -> bool:
    register_reminder_jobs(ctx, start_scheduler=False)
    return ctx.job_runner.run_until_idle(timeout=10.0)


def deliveries_for(db_path) -> list[dict]:
    with engine.connection(db_path, readonly=True) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM reminder_deliveries").fetchall()]


def test_daily_and_weekdays_schedule_rules_and_timezone(ctx):
    tz = ZoneInfo("Asia/Shanghai")
    make_plan(ctx, name="工作日", schedule={"kind": "weekdays", "time": "08:00", "timezone": "Asia/Shanghai"})
    # Monday 2026-12-21 08:30 Asia/Shanghai
    monday = datetime(2026, 12, 21, 8, 30, tzinfo=tz)
    r1 = tick_reminders(ctx, now=monday)
    assert r1["enqueued"] == 2 and len(r1["job_ids"]) == 2

    # Saturday 2026-12-19 08:30 Asia/Shanghai -> weekdays skipped
    saturday = datetime(2026, 12, 19, 8, 30, tzinfo=tz)
    r_sat = tick_reminders(ctx, now=saturday)
    assert r_sat["enqueued"] == 0

    # Before 08:00 on another day -> not due
    early = datetime(2026, 12, 22, 7, 59, tzinfo=tz)
    r_early = tick_reminders(ctx, now=early)
    assert r_early["enqueued"] == 0

    # Exactly at 08:00 -> due
    at_time = datetime(2026, 12, 22, 8, 0, tzinfo=tz)
    r_at = tick_reminders(ctx, now=at_time)
    assert r_at["enqueued"] == 2
    assert {d["slot_date"] for d in deliveries_for(ctx.db_path)} == {"2026-12-21", "2026-12-22"}


def test_repeated_ticks_enqueue_and_deliver_once(ctx, db_path):
    plan = make_plan(ctx)
    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 12, 21, 9, 0, tzinfo=tz)
    fake = RecordingMailer()
    set_mailer_factory(ctx.db_path, lambda cfg: fake)

    results = [tick_reminders(ctx, now=now) for _ in range(5)]
    assert results[0]["enqueued"] == 2
    for r in results[1:]:
        assert r["enqueued"] == 0 and r["skipped"] == 2 and r["job_ids"] == []

    assert run_jobs_until_idle(ctx)
    rows = deliveries_for(db_path)
    assert len(rows) == 2 and all(r["status"] == "sent" for r in rows)
    assert len(fake.calls) == 2

    # Another tick + another run -> still zero new jobs / zero new sends.
    tick_reminders(ctx, now=now)
    assert run_jobs_until_idle(ctx)
    assert len(fake.calls) == 2
    assert len(deliveries_for(db_path)) == 2
    assert all(r["slot_date"] == "2026-12-21" for r in deliveries_for(db_path))
    _ = plan


def test_disabled_or_unauthorized_or_paused_plans_never_enqueue(ctx):
    make_plan(ctx, name="禁用", enabled=False)
    p2 = make_plan(ctx, name="暂停")
    with ctx.uow() as uow:
        uow.execute("UPDATE reminder_plans SET authorized = 0, pause_reason = 'paused' WHERE id = ?", (p2["id"],))
    now = datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    r = tick_reminders(ctx, now=now)
    assert r["enqueued"] == 0
    assert deliveries_for(ctx.db_path) == []


def test_stakeholder_recipients_filter_empty_email(ctx):
    with ctx.uow() as uow:
        uow.execute("INSERT INTO stakeholders (id, name, email, enabled) VALUES (1, '甲', 'one@example.com', 1)")
        uow.execute("INSERT INTO stakeholders (id, name, email, enabled) VALUES (2, '乙', '', 1)")
        uow.execute("INSERT INTO stakeholders (id, name, email, enabled) VALUES (3, '丙', 'three@example.com', 0)")
    make_plan(ctx, scope={"recipient_stakeholder_ids": [1, 2, 3]})
    now = datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    r = tick_reminders(ctx, now=now)
    assert r["enqueued"] == 1
    rows = deliveries_for(ctx.db_path)
    assert [x["recipient"] for x in rows] == ["one@example.com"]


def test_plan_paused_after_tick_skips_delivery(ctx):
    plan = make_plan(ctx, scope={"recipients": ["a@example.com"]})
    fake = RecordingMailer()
    set_mailer_factory(ctx.db_path, lambda cfg: fake)
    tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert len(deliveries_for(ctx.db_path)) == 1

    # Pause authorization before job executes (e.g. SMTP config change).
    res, _ = save_smtp_and_pause(
        ctx,
        {"host": "smtp-new.example.com", "port": 465, "security": "ssl", "user": "u", "from_addr": "u@example.com"},
    )
    assert res["warning"] and plan["id"] in res["paused_plans"]

    assert run_jobs_until_idle(ctx)
    rows = deliveries_for(ctx.db_path)
    assert rows[0]["status"] == "skipped_unauthorized"
    assert fake.calls == []


def test_disabled_after_tick_skips_delivery(ctx):
    plan = make_plan(ctx, scope={"recipients": ["a@example.com"]})
    fake = RecordingMailer()
    set_mailer_factory(ctx.db_path, lambda cfg: fake)
    tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    with ctx.uow() as uow:
        uow.execute("UPDATE reminder_plans SET enabled = 0 WHERE id = ?", (plan["id"],))
    assert run_jobs_until_idle(ctx)
    assert deliveries_for(ctx.db_path)[0]["status"] == "skipped_unauthorized"
    assert fake.calls == []


def test_smtp_unconfigured_marks_failed_no_smtp(ctx):
    make_plan(ctx, scope={"recipients": ["a@example.com"]})
    tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert run_jobs_until_idle(ctx)
    rows = deliveries_for(ctx.db_path)
    assert rows[0]["status"] == "failed_no_smtp"


def test_unknown_delivery_never_blind_retried(ctx):
    make_plan(ctx, scope={"recipients": ["a@example.com"]})
    fake = RecordingMailer(fail_mode="timeout")
    set_mailer_factory(ctx.db_path, lambda cfg: fake)
    tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert run_jobs_until_idle(ctx)
    assert deliveries_for(ctx.db_path)[0]["status"] == "unknown"
    assert len(fake.calls) == 1

    # Simulate crash recovery / manual re-execution of same payload -> handler refuses blind resend.
    handler = make_deliver_handler(ctx)
    row = deliveries_for(ctx.db_path)[0]
    handler({"idem_key": row["idempotency_key"], "plan_id": row["plan_id"], "recipient": row["recipient"], "slot_date": row["slot_date"]})
    assert len(fake.calls) == 1
    assert deliveries_for(ctx.db_path)[0]["status"] == "unknown"


def test_crash_with_sending_placeholder_marks_unknown_without_sending(ctx):
    make_plan(ctx, scope={"recipients": ["a@example.com"]})
    fake = RecordingMailer()
    set_mailer_factory(ctx.db_path, lambda cfg: fake)
    tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    with ctx.uow() as uow:
        uow.execute("UPDATE reminder_deliveries SET status = 'sending'")

    assert run_jobs_until_idle(ctx)
    assert deliveries_for(ctx.db_path)[0]["status"] == "unknown"
    assert fake.calls == []


def test_scheduler_thread_lifecycle_and_cleanup(ctx):
    # The scheduler uses the real clock. Make the plan due even before 08:00.
    make_plan(
        ctx,
        schedule={"kind": "daily", "time": "00:00", "timezone": "Asia/Shanghai"},
        scope={"recipients": ["a@example.com"]},
    )
    fake = RecordingMailer()
    set_mailer_factory(ctx.db_path, lambda cfg: fake)

    register_reminder_jobs(ctx, start_scheduler=True, interval_seconds=0.2)
    first_thread = ctx._reminder_scheduler_state["thread"]
    assert first_thread.is_alive() and first_thread.daemon
    # Repeated registration must not spawn another thread.
    register_reminder_jobs(ctx, start_scheduler=True, interval_seconds=0.2)
    assert ctx._reminder_scheduler_state["thread"] is first_thread

    ctx.job_runner.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        rows = deliveries_for(ctx.db_path)
        if len(rows) == 1 and rows[0]["status"] == "sent":
            break
        time.sleep(0.05)
    rows = deliveries_for(ctx.db_path)
    assert len(rows) == 1 and rows[0]["status"] == "sent"

    ctx.close_services()
    assert not first_thread.is_alive()


def test_reminder_jobs_are_isolated_between_dbs(ctx, db_path, tmp_path):
    other_db = tmp_path / "other" / "board.sqlite3"
    from app.platform.db.migrate import migrate

    migrate(other_db)
    ctx_b = AppContext(other_db)
    try:
        make_plan(ctx, scope={"recipients": ["a@example.com"]})
        tick_reminders(ctx, now=datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
        rows_b = deliveries_for(ctx_b.db_path)
        assert rows_b == []
        assert paths_for_db(ctx.db_path).config_dir != paths_for_db(ctx_b.db_path).config_dir
        assert get_workspace_revision(ctx_b) >= 0
    finally:
        ctx_b.close_services()
        ctx_b.job_runner.stop(timeout=2.0)

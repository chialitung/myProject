"""Reminder due-slot expansion into job_queue and idempotent delivery handler."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

from app.modules.reminders.application.plans import validate_scope
from app.modules.reminders.application.schedule import is_due_now
from app.platform.db import engine
from app.platform.jobs.queue import to_iso
from app.platform.mail.mailer import (
    build_email_message,
    call_mailer,
    classify_smtp_error,
    load_smtp_config,
    resolve_mailer,
)


def delivery_idempotency_key(plan_id: str, slot_date: str, recipient: str) -> str:
    return hashlib.sha256(f"{plan_id}|{slot_date}|{recipient}".encode("utf-8")).hexdigest()


def resolve_recipients(conn, scope: dict) -> list[str]:
    scope = validate_scope(scope)
    recipients: list[str] = list(scope.get("recipients") or [])
    if not recipients and scope.get("recipient_stakeholder_ids"):
        ids = scope["recipient_stakeholder_ids"]
        marks = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT email FROM stakeholders WHERE id IN ({marks}) AND enabled = 1 ORDER BY id",
            tuple(ids),
        ).fetchall()
        from app.platform.mail.mailer import normalize_recipients

        emails = []
        for r in rows:
            val = str(r[0] or "").strip()
            if not val:
                continue
            try:
                emails.extend(normalize_recipients([val]))
            except Exception:
                continue
        recipients = sorted(set(emails))
    return sorted(set(recipients))


def tick_reminders(
    ctx,
    now: datetime | None = None,
    business_date: str | None = None,
    *,
    force_time: str | None = None,
) -> dict:
    """Expand due authorized plans into atomic reminder_deliveries + job_queue rows."""
    enqueued = 0
    skipped = 0
    job_ids: list[str] = []
    now_iso = to_iso(now) if isinstance(now, datetime) else to_iso()

    with ctx.uow() as uow:
        plans = uow.conn.execute(
            "SELECT * FROM reminder_plans WHERE enabled = 1 AND authorized = 1 AND pause_reason = '' ORDER BY id ASC"
        ).fetchall()
        for row in plans:
            try:
                schedule = json.loads(row["schedule_json"])
                due, slot_date = is_due_now(schedule, now=now, business_date=business_date, force_time=force_time)
            except Exception:
                continue
            if not due:
                skipped += 1
                continue
            scope = json.loads(row["scope_json"])
            recipients = resolve_recipients(uow.conn, scope)
            if not recipients:
                skipped += 1
                continue
            for recipient in recipients:
                idem_key = delivery_idempotency_key(row["id"], slot_date, recipient)
                cur = uow.conn.execute(
                    "INSERT OR IGNORE INTO reminder_deliveries "
                    "(idempotency_key, plan_id, slot_date, recipient, artifact_sha, status, sent_at) "
                    "VALUES (?, ?, ?, ?, '', 'queued', NULL)",
                    (idem_key, row["id"], slot_date, recipient),
                )
                if cur.rowcount != 1:
                    skipped += 1
                    continue
                job_id = uuid.uuid4().hex
                payload = {
                    "plan_id": row["id"],
                    "slot_date": slot_date,
                    "recipient": recipient,
                    "idem_key": idem_key,
                }
                uow.execute(
                    "INSERT INTO job_queue "
                    "(id, kind, payload_json, status, priority, run_at, attempts, max_attempts, "
                    "idempotency_key, created_at, updated_at) "
                    "VALUES (?, 'reminder.deliver', ?, 'queued', 100, ?, 0, 3, ?, ?, ?)",
                    (job_id, json.dumps(payload, ensure_ascii=False, sort_keys=True), now_iso, idem_key, now_iso, now_iso),
                )
                job_ids.append(job_id)
                enqueued += 1
        if enqueued:
            uow.add_outbox("job.changed", {"kind": "reminder.deliver", "enqueued": enqueued, "scopes": ["job"]})
    return {"enqueued": enqueued, "skipped": skipped, "job_ids": job_ids}


def build_reminder_content(conn, plan_name: str, template: dict, slot_date: str) -> tuple[str, str]:
    open_tasks = int(conn.execute("SELECT COUNT(*) FROM records WHERE kind = 'task' AND status IN ('todo','doing')").fetchone()[0])
    open_risks = int(conn.execute("SELECT COUNT(*) FROM records WHERE kind = 'risk' AND status = 'open'").fetchone()[0])
    overdue = int(
        conn.execute(
            "SELECT COUNT(*) FROM records WHERE due_date IS NOT NULL AND due_date != '' AND due_date < ? "
            "AND status NOT IN ('done','resolved','ignored')",
            (slot_date,),
        ).fetchone()[0]
    )
    rows = conn.execute(
        "SELECT title, owner, due_date FROM records WHERE kind = 'task' AND status != 'done' "
        "ORDER BY COALESCE(due_date, '9999') ASC, id ASC LIMIT 5"
    ).fetchall()
    values = {
        "date": slot_date,
        "slot_date": slot_date,
        "plan_name": plan_name,
        "open_tasks": open_tasks,
        "open_risks": open_risks,
        "overdue": overdue,
    }
    subject = str(template.get("subject") or "项目进展提醒")
    body_tpl = str(template.get("body") or "")
    for key, val in values.items():
        subject = subject.replace("{" + key + "}", str(val))
        body_tpl = body_tpl.replace("{" + key + "}", str(val))
    lines = [
        body_tpl or f"{plan_name}（{slot_date}）当前进展摘要：",
        f"- 未完成任务：{open_tasks} 项",
        f"- 未关闭风险：{open_risks} 项",
        f"- 逾期未关闭工作项：{overdue} 项",
    ]
    if rows:
        lines.append("重点未完成工作项：")
        for r in rows:
            lines.append(f"  - {r[0]}（负责人：{r[1] or '未指定'}，期限：{r[2] or '未定'}）")
    return subject, "\n".join(lines) + "\n"


def make_deliver_handler(ctx):
    """Build JobRunner handler for kind 'reminder.deliver' (one-arg JobContext signature)."""

    def handle_deliver(job_ctx) -> dict:
        payload = job_ctx.payload if hasattr(job_ctx, "payload") else job_ctx
        idem_key = str(payload.get("idem_key") or "")
        if not idem_key:
            return {"status": "invalid_payload"}

        plan_snapshot = None
        slot_date = str(payload.get("slot_date") or "")
        recipient = str(payload.get("recipient") or "")

        with ctx.uow() as uow:
            drow = uow.conn.execute(
                "SELECT * FROM reminder_deliveries WHERE idempotency_key = ?", (idem_key,)
            ).fetchone()
            if drow is None:
                return {"status": "not_reserved"}
            status = str(drow["status"])
            if status == "sent":
                return {"status": "sent", "deduplicated": True}
            if status in ("unknown", "skipped_unauthorized", "failed_no_smtp", "failed"):
                return {"status": status, "deduplicated": True}
            if status == "sending":
                uow.execute(
                    "UPDATE reminder_deliveries SET status = 'unknown' WHERE idempotency_key = ?",
                    (idem_key,),
                )
                return {"status": "unknown", "reason": "previous_attempt_interrupted"}

            plan = uow.conn.execute(
                "SELECT * FROM reminder_plans WHERE id = ?", (drow["plan_id"],)
            ).fetchone()
            if plan is None or int(plan["enabled"]) != 1 or int(plan["authorized"]) != 1 or str(plan["pause_reason"] or "") != "":
                uow.execute(
                    "UPDATE reminder_deliveries SET status = 'skipped_unauthorized', sent_at = NULL WHERE idempotency_key = ?",
                    (idem_key,),
                )
                return {"status": "skipped_unauthorized", "warning": "提醒计划未启用或投递授权已暂停，已跳过发送"}

            slot_date = str(drow["slot_date"])
            recipient = str(drow["recipient"])
            plan_snapshot = dict(plan)
            uow.execute(
                "UPDATE reminder_deliveries SET status = 'sending' WHERE idempotency_key = ?",
                (idem_key,),
            )

        # 'sending' committed before any SMTP socket work.
        with engine.connection(ctx.db_path, readonly=True) as conn:
            subject, text_body = build_reminder_content(
                conn,
                str(plan_snapshot["name"]),
                json.loads(plan_snapshot["template_json"]),
                slot_date,
            )
        cfg = load_smtp_config(ctx.db_path)
        mailer, injected = resolve_mailer(ctx.db_path, cfg)
        if mailer is None and not injected:
            with ctx.uow() as uow:
                uow.execute(
                    "UPDATE reminder_deliveries SET status = 'failed_no_smtp', sent_at = NULL WHERE idempotency_key = ?",
                    (idem_key,),
                )
            return {"status": "failed_no_smtp"}

        from_addr = cfg.get("from_addr") or cfg.get("user") or "reminder@localhost"
        try:
            msg = build_email_message(
                from_addr=from_addr,
                to=[recipient],
                subject=subject,
                text_body=text_body,
            )
            call_mailer(mailer, msg, [recipient])
        except Exception as exc:
            outcome = classify_smtp_error(exc)
            next_status = "unknown" if outcome == "unknown" else "failed"
            with ctx.uow() as uow:
                uow.execute(
                    "UPDATE reminder_deliveries SET status = ?, sent_at = NULL WHERE idempotency_key = ?",
                    (next_status, idem_key),
                )
            return {"status": next_status}

        sent_at = datetime.now(UTC).isoformat()
        digest = hashlib.sha256(text_body.encode("utf-8")).hexdigest()
        with ctx.uow() as uow:
            uow.execute(
                "UPDATE reminder_deliveries SET status = 'sent', sent_at = ?, artifact_sha = ? WHERE idempotency_key = ?",
                (sent_at, digest, idem_key),
            )
        return {"status": "sent"}

    return handle_deliver

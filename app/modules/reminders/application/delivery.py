"""Reminder due-slot expansion into job_queue and idempotent delivery handler."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.domain_common import clean_title, field_error
from app.errors import AppError
from app.modules.reminders.application.plans import validate_scope, validate_template
from app.modules.reminders.application.schedule import (
    is_due_now,
    schedule_matches_date,
    validate_schedule,
)
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.fs.atomic import atomic_write
from app.platform.jobs.queue import to_iso
from app.platform.mail.mailer import (
    build_email_message,
    call_mailer,
    classify_smtp_error,
    load_smtp_config,
    normalize_recipients,
    resolve_mailer,
)

_META_LOCK = threading.RLock()
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}|\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}")


def _meta_path(db_path) -> Path:
    return paths_for_db(db_path).config_dir / "delivery_meta.json"


def read_delivery_meta(db_path) -> dict:
    with _META_LOCK:
        return _read_delivery_meta_unlocked(db_path)


def _read_delivery_meta_unlocked(db_path) -> dict:
    target = _meta_path(db_path)
    try:
        if not target.is_file() or target.is_symlink() or target.stat().st_size > 256 * 1024:
            return {}
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update_delivery_meta(db_path, idem_key: str, **changes) -> None:
    with _META_LOCK:
        data = _read_delivery_meta_unlocked(db_path)
        entry = dict(data.get(idem_key) or {}) if isinstance(data.get(idem_key), dict) else {}
        entry.update(changes)
        entry["updated_at"] = datetime.now(UTC).isoformat()
        data[idem_key] = entry
        if len(data) > 600:
            ordered = sorted(data.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))
            data = dict(ordered[-600:])
        paths = paths_for_db(db_path)
        atomic_write(
            paths.config_dir / "delivery_meta.json",
            json.dumps(data, ensure_ascii=False, sort_keys=True),
            root=paths.root,
            private=True,
            mode=0o600,
        )


def _safe_meta_update(db_path, idem_key: str, **changes) -> None:
    try:
        update_delivery_meta(db_path, idem_key, **changes)
    except Exception:
        pass


def delivery_idempotency_key(plan_id: str, slot_date: str, recipient: str) -> str:
    return hashlib.sha256(f"{plan_id}|{slot_date}|{recipient}".encode("utf-8")).hexdigest()


def resolve_recipients(conn, scope: dict) -> list[str]:
    scope = validate_scope(scope)
    recipients: list[str] = list(scope.get("recipients") or [])
    recipients.extend(scope.get("emails") or [])
    ids = scope.get("recipient_stakeholder_ids")
    roles = scope.get("roles")
    if ids:
        marks = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT email FROM stakeholders WHERE id IN ({marks}) AND enabled = 1 ORDER BY id",
            tuple(ids),
        ).fetchall()
        for r in rows:
            val = str(r[0] or "").strip()
            if val:
                try:
                    recipients.extend(normalize_recipients([val]))
                except Exception:
                    continue
    if roles:
        marks = ",".join("?" for _ in roles)
        rows = conn.execute(
            f"SELECT email FROM stakeholders WHERE role IN ({marks}) AND enabled = 1 ORDER BY id",
            tuple(roles),
        ).fetchall()
        for r in rows:
            val = str(r[0] or "").strip()
            if val:
                try:
                    recipients.extend(normalize_recipients([val]))
                except Exception:
                    continue
    return sorted(set(normalize_recipients(recipients)))


def _enqueue_for_plan(
    conn,
    plan_id: str,
    slot_date: str,
    recipients: list[str],
    now_iso: str,
    *,
    unique_key: bool = False,
    manual: bool = False,
) -> tuple[int, int, list[str]]:
    enqueued = 0
    skipped = 0
    job_ids: list[str] = []
    for recipient in recipients:
        if unique_key:
            idem_key = hashlib.sha256(
                f"{plan_id}|{slot_date}|{recipient}|{uuid.uuid4().hex}".encode("utf-8")
            ).hexdigest()
        else:
            idem_key = delivery_idempotency_key(plan_id, slot_date, recipient)
        cur = conn.execute(
            "INSERT OR IGNORE INTO reminder_deliveries "
            "(idempotency_key, plan_id, slot_date, recipient, artifact_sha, status, sent_at) "
            "VALUES (?, ?, ?, ?, '', 'queued', NULL)",
            (idem_key, plan_id, slot_date, recipient),
        )
        if cur.rowcount != 1:
            skipped += 1
            continue
        job_id = uuid.uuid4().hex
        payload = {
            "plan_id": plan_id,
            "slot_date": slot_date,
            "recipient": recipient,
            "idem_key": idem_key,
            "manual": manual,
        }
        conn.execute(
            "INSERT INTO job_queue "
            "(id, kind, payload_json, status, priority, run_at, attempts, max_attempts, "
            "idempotency_key, created_at, updated_at) "
            "VALUES (?, 'reminder.deliver', ?, 'queued', 100, ?, 0, 3, ?, ?, ?)",
            (job_id, json.dumps(payload, ensure_ascii=False, sort_keys=True), now_iso, idem_key, now_iso, now_iso),
        )
        job_ids.append(job_id)
        enqueued += 1
    return enqueued, skipped, job_ids


def _run_jobs_now(ctx, timeout: float = 15.0) -> bool:
    from app.modules.reminders.integration import register_reminder_jobs

    register_reminder_jobs(ctx, start_scheduler=False)
    return bool(ctx.job_runner.run_until_idle(timeout=timeout))


def tick_reminders(
    ctx,
    now: datetime | None = None,
    business_date: str | None = None,
    *,
    force_time: str | None = None,
    send_now: bool = False,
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
            n_enq, n_skip, new_jobs = _enqueue_for_plan(uow.conn, row["id"], slot_date, recipients, now_iso)
            enqueued += n_enq
            skipped += n_skip
            job_ids.extend(new_jobs)
        if enqueued:
            uow.add_outbox("job.changed", {"kind": "reminder.deliver", "enqueued": enqueued, "scopes": ["job"]})
    result = {"enqueued": enqueued, "skipped": skipped, "job_ids": job_ids, "send_now": bool(send_now)}
    if send_now:
        result["jobs_finished"] = _run_jobs_now(ctx)
    return result


def _local_today(schedule: dict) -> str:
    return datetime.now(ZoneInfo(schedule["timezone"])).date().isoformat()


def _validate_date_str(raw, field: str = "date") -> str:
    if not isinstance(raw, str):
        raise field_error(field, f"{field} 须为真实 YYYY-MM-DD")
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        raise field_error(field, f"{field} 须为真实 YYYY-MM-DD") from None
    if d.isoformat() != raw:
        raise field_error(field, f"{field} 须为真实 YYYY-MM-DD")
    return raw


def _matched_records(conn, scope: dict, slot_date: str, limit: int = 50) -> tuple[int, list[dict]]:
    scope = validate_scope(scope)
    kinds = scope.get("kinds") or ["task", "risk"]
    marks = ",".join("?" for _ in kinds)
    where = f"kind IN ({marks}) AND status NOT IN ('done','resolved','ignored')"
    params: list = list(kinds)
    if scope.get("due") == "overdue":
        where += " AND due_date IS NOT NULL AND due_date != '' AND due_date < ?"
        params.append(slot_date)
    total = int(conn.execute(f"SELECT COUNT(*) FROM records WHERE {where}", tuple(params)).fetchone()[0])
    rows = conn.execute(
        f"SELECT id, kind, title, status, due_date, owner FROM records WHERE {where} "
        "ORDER BY COALESCE(due_date, '9999') ASC, id ASC LIMIT ?",
        (*params, limit),
    ).fetchall()
    items = [
        {
            "id": int(r["id"]),
            "title": clean_title(str(r["title"])),
            "kind": str(r["kind"]),
            "type": str(r["kind"]),
            "status": str(r["status"]),
            "due_date": r["due_date"],
        }
        for r in rows
    ]
    return total, items


def _project_name(conn) -> str:
    row = conn.execute("SELECT name FROM projects WHERE id = 1").fetchone()
    return str(row[0]) if row and row[0] else "项目进展看板"


def _render_template_text(text: str, values: dict) -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1) or match.group(2)
        return str(values.get(key, match.group(0)))

    return _TOKEN_RE.sub(repl, text)


def _render_content(conn, plan_name: str, template: dict, slot_date: str, scope: dict) -> tuple[str, str, int, list[dict]]:
    open_tasks = int(conn.execute("SELECT COUNT(*) FROM records WHERE kind = 'task' AND status IN ('todo','doing')").fetchone()[0])
    open_risks = int(conn.execute("SELECT COUNT(*) FROM records WHERE kind = 'risk' AND status = 'open'").fetchone()[0])
    overdue = int(
        conn.execute(
            "SELECT COUNT(*) FROM records WHERE due_date IS NOT NULL AND due_date != '' AND due_date < ? "
            "AND status NOT IN ('done','resolved','ignored')",
            (slot_date,),
        ).fetchone()[0]
    )
    count, items = _matched_records(conn, scope, slot_date)
    items_text = "\n".join(
        f"- [{it['kind']}] {it['title']}（期限：{it['due_date'] or '未定'}）" for it in items
    ) or "无匹配条目"
    values = {
        "project": _project_name(conn),
        "date": slot_date,
        "count": count,
        "items": items_text,
        "slot_date": slot_date,
        "plan_name": plan_name,
        "open_tasks": open_tasks,
        "open_risks": open_risks,
        "overdue": overdue,
    }
    subject = _render_template_text(str(template.get("subject") or "项目进展提醒"), values)
    body_tpl = _render_template_text(str(template.get("body") or ""), values)
    if not body_tpl.strip():
        body_tpl = f"{plan_name}（{slot_date}）命中 {count} 项：\n{items_text}\n\n摘要：未完成任务 {open_tasks} 项，未关闭风险 {open_risks} 项，逾期 {overdue} 项。"
    return subject, body_tpl.rstrip("\n") + "\n", count, items


def build_reminder_content(
    conn,
    plan_name: str,
    template: dict,
    slot_date: str,
    scope: dict | None = None,
) -> tuple[str, str]:
    subject, body, _count, _items = _render_content(conn, plan_name, template, slot_date, scope or {})
    return subject, body


def preview_reminder(ctx, body: dict) -> tuple[dict, int]:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    draft = body.get("plan") if isinstance(body.get("plan"), dict) else body
    schedule = validate_schedule(draft.get("schedule") or {"kind": "daily", "time": "09:00", "timezone": "Asia/Shanghai"})
    scope = validate_scope(draft.get("scope") or {})
    template = validate_template(draft.get("template") or {})
    target_date = _validate_date_str(draft.get("date") or draft.get("slot_date")) if (draft.get("date") or draft.get("slot_date")) else _local_today(schedule)
    d = date.fromisoformat(target_date)
    matched_day = schedule_matches_date(schedule, d)
    plan_name = str(draft.get("name") or "预览提醒计划")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
        recipients = resolve_recipients(conn, scope)
        subject, text_body, count, items = _render_content(conn, plan_name, template, target_date, scope)
    return {
        "date": target_date,
        "slot_date": target_date,
        "schedule_matched": matched_day,
        "day_matched": matched_day,
        "weekday_match": matched_day,
        "due": matched_day,
        "items": items,
        "count": count,
        "item_count": count,
        "recipients": recipients,
        "subject": subject,
        "body": text_body,
        "preview": {"subject": subject, "body": text_body},
    }, rev


def run_plan_now(ctx, plan_id: str, *, send_now: bool = True, business_date: str | None = None) -> dict:
    now_iso = to_iso()
    with ctx.uow() as uow:
        row = uow.conn.execute("SELECT * FROM reminder_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise AppError("not_found", "提醒计划不存在", 404)
        if int(row["authorized"]) != 1 or str(row["pause_reason"] or "") != "":
            raise AppError("plan_unauthorized", "计划投递授权未启用或已暂停，请先重新授权", 409)
        schedule = validate_schedule(json.loads(row["schedule_json"]))
        scope = validate_scope(json.loads(row["scope_json"]))
        slot_date = _validate_date_str(business_date) if business_date else _local_today(schedule)
        recipients = resolve_recipients(uow.conn, scope)
        if not recipients:
            raise field_error("scope.recipients", "计划未解析到收件人，无法运行")
        enqueued, skipped, job_ids = _enqueue_for_plan(
            uow.conn,
            plan_id,
            slot_date,
            recipients,
            now_iso,
            unique_key=True,
            manual=True,
        )
        if enqueued:
            uow.add_outbox("job.changed", {"kind": "reminder.deliver", "enqueued": enqueued, "scopes": ["job"]})
    jobs_finished = _run_jobs_now(ctx) if send_now and enqueued else False
    return {
        "plan_id": plan_id,
        "slot_date": slot_date,
        "enqueued": enqueued,
        "skipped": skipped,
        "job_ids": job_ids,
        "send_now": bool(send_now),
        "jobs_finished": jobs_finished,
        "recipients_count": len(recipients),
    }


def make_deliver_handler(ctx):
    """Build JobRunner handler for kind 'reminder.deliver' (one-arg JobContext signature)."""

    def handle_deliver(job_ctx) -> dict:
        payload = job_ctx.payload if hasattr(job_ctx, "payload") else job_ctx
        idem_key = str(payload.get("idem_key") or "")
        if not idem_key:
            return {"status": "invalid_payload"}
        is_manual = bool(payload.get("manual"))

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
                _safe_meta_update(ctx.db_path, idem_key, error_message="上次投递中断，发送结果未知")
                return {"status": "unknown", "reason": "previous_attempt_interrupted"}

            plan = uow.conn.execute(
                "SELECT * FROM reminder_plans WHERE id = ?", (drow["plan_id"],)
            ).fetchone()
            if plan is None or int(plan["authorized"]) != 1 or str(plan["pause_reason"] or "") != "" or (
                not is_manual and int(plan["enabled"]) != 1
            ):
                uow.execute(
                    "UPDATE reminder_deliveries SET status = 'skipped_unauthorized', sent_at = NULL WHERE idempotency_key = ?",
                    (idem_key,),
                )
                _safe_meta_update(ctx.db_path, idem_key, error_message="提醒计划未启用或投递授权已暂停，已跳过发送")
                return {"status": "skipped_unauthorized", "warning": "提醒计划未启用或投递授权已暂停，已跳过发送"}

            slot_date = str(drow["slot_date"])
            recipient = str(drow["recipient"])
            plan_snapshot = dict(plan)
            uow.execute(
                "UPDATE reminder_deliveries SET status = 'sending' WHERE idempotency_key = ?",
                (idem_key,),
            )

        prev_meta = read_delivery_meta(ctx.db_path).get(idem_key) or {}
        prev_attempts = int(prev_meta.get("attempts", 0) or 0)
        _safe_meta_update(ctx.db_path, idem_key, attempts=prev_attempts + 1, error_message="")

        with engine.connection(ctx.db_path, readonly=True) as conn:
            subject, text_body = build_reminder_content(
                conn,
                str(plan_snapshot["name"]),
                json.loads(plan_snapshot["template_json"]),
                slot_date,
                json.loads(plan_snapshot["scope_json"]),
            )
        cfg = load_smtp_config(ctx.db_path)
        mailer, injected = resolve_mailer(ctx.db_path, cfg)
        if mailer is None and not injected:
            with ctx.uow() as uow:
                uow.execute(
                    "UPDATE reminder_deliveries SET status = 'failed_no_smtp', sent_at = NULL WHERE idempotency_key = ?",
                    (idem_key,),
                )
            _safe_meta_update(ctx.db_path, idem_key, error_message="SMTP 未配置，无法发送提醒邮件")
            return {"status": "failed_no_smtp"}

        from_addr = cfg.get("from_addr") or cfg.get("user") or "reminder@localhost"
        message_id = ""
        try:
            msg = build_email_message(
                from_addr=from_addr,
                to=[recipient],
                subject=subject,
                text_body=text_body,
            )
            message_id = str(msg.get("Message-ID") or "")
            call_mailer(mailer, msg, [recipient])
        except Exception as exc:
            outcome = classify_smtp_error(exc)
            next_status = "unknown" if outcome == "unknown" else "failed"
            err_text = (str(exc) or type(exc).__name__)[:500]
            with ctx.uow() as uow:
                uow.execute(
                    "UPDATE reminder_deliveries SET status = ?, sent_at = NULL WHERE idempotency_key = ?",
                    (next_status, idem_key),
                )
            _safe_meta_update(ctx.db_path, idem_key, error_message=err_text, message_id=message_id)
            return {"status": next_status}

        sent_at = datetime.now(UTC).isoformat()
        digest = hashlib.sha256(text_body.encode("utf-8")).hexdigest()
        with ctx.uow() as uow:
            uow.execute(
                "UPDATE reminder_deliveries SET status = 'sent', sent_at = ?, artifact_sha = ? WHERE idempotency_key = ?",
                (sent_at, digest, idem_key),
            )
        _safe_meta_update(ctx.db_path, idem_key, error_message="", message_id=message_id)
        return {"status": "sent"}

    return handle_deliver

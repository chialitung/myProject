"""Reminder plan CRUD, authorization pause/reauthorize and SMTP config save."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from app.domain_common import field_error
from app.errors import AppError
from app.modules.reminders.application.schedule import validate_schedule
from app.platform.db import engine
from app.platform.mail.mailer import (
    ensure_no_crlf,
    load_smtp_config,
    normalize_recipients,
    public_smtp_view,
    save_smtp_file,
    validate_smtp_fields,
)
from app.platform.security.concurrency import parse_if_match, verify_if_match
from app.platform.security.idempotency import hash_request_body, lookup, store

REMINDER_WARNING = "修改 SMTP 连接配置或收件人范围会暂停既有投递授权；编辑已暂停计划不会自动恢复授权，须显式确认。"
SMTP_PAUSE_REASON = "SMTP 配置已变更，既有提醒投递授权已暂停，请重新启用并确认计划"
SCOPE_PAUSE_REASON = "提醒收件人范围已变更，投递授权已暂停，请重新确认"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _json_obj(value, field_name: str) -> dict:
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise field_error(field_name, f"{field_name} 须为 JSON 对象") from None
    if not isinstance(value, dict):
        raise field_error(field_name, f"{field_name} 须为 JSON 对象")
    return value


def validate_scope(scope_raw) -> dict:
    scope = _json_obj(scope_raw, "scope")
    out = dict(scope)
    if "recipients" in out or out.get("recipients") is not None:
        out["recipients"] = normalize_recipients(out.get("recipients"), "scope.recipients")
    ids = out.get("recipient_stakeholder_ids")
    if ids is not None:
        if not isinstance(ids, list) or any(type(i) is not int or i <= 0 for i in ids):
            raise field_error("scope.recipient_stakeholder_ids", "须为正整数 ID 列表")
        out["recipient_stakeholder_ids"] = sorted(set(ids))
    return out


def validate_template(template_raw) -> dict:
    tpl = _json_obj(template_raw, "template")
    subject = ensure_no_crlf(tpl.get("subject", "项目进展提醒") or "项目进展提醒", "template.subject")[:200]
    body = ensure_no_crlf(tpl.get("body", "") or "", "template.body")[:8000]
    out = dict(tpl)
    out["subject"] = subject
    out["body"] = body
    return out


def plan_public(row) -> dict:
    enabled = bool(row["enabled"])
    authorized = bool(row["authorized"])
    pause_reason = str(row["pause_reason"] or "")
    warning = pause_reason if (not authorized or pause_reason) else ""
    return {
        "id": row["id"],
        "name": row["name"],
        "enabled": enabled,
        "schedule": json.loads(row["schedule_json"]),
        "scope": json.loads(row["scope_json"]),
        "template": json.loads(row["template_json"]),
        "authorized": authorized,
        "pause_reason": pause_reason,
        "revision": int(row["revision"]),
        "updated_at": row["updated_at"],
        "warning": warning,
    }


def list_plans(ctx, *, enabled: bool | None = None) -> tuple[list[dict], int]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
        if enabled is None:
            rows = conn.execute("SELECT * FROM reminder_plans ORDER BY updated_at DESC, id ASC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reminder_plans WHERE enabled = ? ORDER BY updated_at DESC, id ASC",
                (1 if enabled else 0,),
            ).fetchall()
    return [plan_public(r) for r in rows], rev


def get_plan(conn, plan_id: str):
    row = conn.execute("SELECT * FROM reminder_plans WHERE id = ?", (plan_id,)).fetchone()
    if row is None:
        raise AppError("not_found", "提醒计划不存在", 404)
    return row


def create_plan(ctx, body: dict, idem_key: str) -> tuple[dict, int, bool]:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise field_error("name", "计划名称不能为空")
    schedule = validate_schedule(body.get("schedule", body.get("schedule_json")))
    scope = validate_scope(body.get("scope", body.get("scope_json")))
    template = validate_template(body.get("template", body.get("template_json")))
    enabled_raw = body.get("enabled", True)
    if not isinstance(enabled_raw, (bool, int)) or enabled_raw not in (0, 1, True, False):
        raise field_error("enabled", "enabled 须为布尔值")
    enabled = 1 if enabled_raw in (True, 1) else 0
    authorized = 1 if body.get("authorized", True) else 0
    pause_reason = "" if authorized else str(body.get("pause_reason") or "创建时未启用投递授权")

    req_hash = hash_request_body(body)
    plan_id = uuid.uuid4().hex
    out: dict = {}
    with ctx.uow() as uow:
        cached = lookup(uow.conn, idem_key, req_hash)
        if cached is not None:
            stored, rev = cached
            uow.rollback()
            return stored, int(stored["revision"]), True
        now = _now_iso()
        uow.execute(
            "INSERT INTO reminder_plans "
            "(id, name, enabled, schedule_json, scope_json, template_json, authorized, pause_reason, revision, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (
                plan_id,
                name.strip()[:200],
                enabled,
                json.dumps(schedule, ensure_ascii=False, sort_keys=True),
                json.dumps(scope, ensure_ascii=False, sort_keys=True),
                json.dumps(template, ensure_ascii=False, sort_keys=True),
                authorized,
                pause_reason,
                now,
            ),
        )
        item = plan_public(get_plan(uow.conn, plan_id))
        next_ws_rev = uow.revision + 1
        out = {"data": item, "revision": next_ws_rev}
        store(uow.conn, idem_key, req_hash, out, next_ws_rev)
        uow.add_outbox("reminder.plan.changed", {"plan_id": plan_id})
    out["revision"] = uow.revision
    out["data"] = {**out["data"]}
    return out, uow.revision, False


def update_plan(ctx, plan_id: str, body: dict, if_match: str | None) -> tuple[dict, int]:
    parsed = parse_if_match(if_match)
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    changes = body["changes"] if isinstance(body.get("changes"), dict) else body

    with ctx.uow() as uow:
        verify_if_match(parsed, uow.revision)
        old = get_plan(uow.conn, plan_id)
        name = changes.get("name", old["name"])
        if not isinstance(name, str) or not name.strip():
            raise field_error("name", "计划名称不能为空")
        schedule_raw = changes.get("schedule", changes.get("schedule_json")) if ("schedule" in changes or "schedule_json" in changes) else json.loads(old["schedule_json"])
        schedule = validate_schedule(schedule_raw)
        scope = (
            validate_scope(changes["scope"])
            if "scope" in changes
            else validate_scope(changes["scope_json"])
            if "scope_json" in changes
            else validate_scope(json.loads(old["scope_json"]))
        )
        tpl_raw = changes.get("template", changes.get("template_json")) if ("template" in changes or "template_json" in changes) else json.loads(old["template_json"])
        template = validate_template(tpl_raw)
        enabled_raw = changes.get("enabled", old["enabled"])
        if not isinstance(enabled_raw, (bool, int)) or enabled_raw not in (0, 1, True, False):
            raise field_error("enabled", "enabled 须为布尔值")
        enabled = 1 if enabled_raw in (True, 1) else 0

        authorized = int(old["authorized"])
        pause_reason = str(old["pause_reason"] or "")
        if "authorized" in changes and not changes["authorized"]:
            authorized = 0
            pause_reason = str(changes.get("pause_reason") or "用户暂停了投递授权")

        old_scope = validate_scope(json.loads(old["scope_json"]))
        recipients_changed = ("scope" in changes or "scope_json" in changes) and old_scope.get("recipients", []) != scope.get("recipients", [])
        if recipients_changed and changes.get("reauthorize") is not True:
            authorized = 0
            pause_reason = SCOPE_PAUSE_REASON

        if changes.get("reauthorize") is True:
            authorized = 1
            pause_reason = ""

        new_rev = int(old["revision"]) + 1
        now = _now_iso()
        uow.execute(
            "UPDATE reminder_plans SET name = ?, enabled = ?, schedule_json = ?, scope_json = ?, "
            "template_json = ?, authorized = ?, pause_reason = ?, revision = ?, updated_at = ? WHERE id = ?",
            (
                name.strip()[:200],
                enabled,
                json.dumps(schedule, ensure_ascii=False, sort_keys=True),
                json.dumps(scope, ensure_ascii=False, sort_keys=True),
                json.dumps(template, ensure_ascii=False, sort_keys=True),
                authorized,
                pause_reason,
                new_rev,
                now,
                plan_id,
            ),
        )
        uow.add_outbox("reminder.plan.changed", {"plan_id": plan_id})
        item = plan_public(get_plan(uow.conn, plan_id))
    return item, uow.revision


def reauthorize_plan(ctx, plan_id: str, if_match: str | None) -> tuple[dict, int]:
    parsed = parse_if_match(if_match)
    with ctx.uow() as uow:
        verify_if_match(parsed, uow.revision)
        get_plan(uow.conn, plan_id)
        uow.execute(
            "UPDATE reminder_plans SET authorized = 1, pause_reason = '', revision = revision + 1, updated_at = ? WHERE id = ?",
            (_now_iso(), plan_id),
        )
        item = plan_public(get_plan(uow.conn, plan_id))
        uow.add_outbox("reminder.plan.changed", {"plan_id": plan_id})
    return item, uow.revision


def delete_plan(ctx, plan_id: str, if_match: str | None) -> tuple[dict, int]:
    parsed = parse_if_match(if_match)
    with ctx.uow() as uow:
        verify_if_match(parsed, uow.revision)
        get_plan(uow.conn, plan_id)
        uow.execute("DELETE FROM reminder_plans WHERE id = ?", (plan_id,))
        uow.add_outbox("reminder.plan.changed", {"plan_id": plan_id, "deleted": True})
    return {"id": plan_id, "deleted": True, "warning": REMINDER_WARNING}, uow.revision


def list_deliveries(ctx, *, limit: int = 50, offset: int = 0, plan_id: str | None = None) -> tuple[dict, int]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
        if plan_id:
            total = int(conn.execute("SELECT COUNT(*) FROM reminder_deliveries WHERE plan_id = ?", (plan_id,)).fetchone()[0])
            rows = conn.execute(
                "SELECT * FROM reminder_deliveries WHERE plan_id = ? ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (plan_id, limit, offset),
            ).fetchall()
        else:
            total = int(conn.execute("SELECT COUNT(*) FROM reminder_deliveries").fetchone()[0])
            rows = conn.execute(
                "SELECT * FROM reminder_deliveries ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
    items = [dict(r) for r in rows]
    return {
        "items": items,
        "total": total,
        "page": {"limit": limit, "offset": offset, "has_more": offset + len(items) < total},
        "warning": REMINDER_WARNING,
    }, rev


def get_workspace_revision(ctx) -> int:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        return engine.current_revision(conn)


def get_smtp_settings(ctx) -> tuple[dict, int]:
    cfg = load_smtp_config(ctx.db_path)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
    return {**public_smtp_view(cfg), "warning": ""}, rev


def save_smtp_and_pause(ctx, body: dict, if_match: str | None = None) -> tuple[dict, int]:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    current = load_smtp_config(ctx.db_path)
    if if_match is not None and str(if_match).strip():
        parsed = parse_if_match(if_match)
        with engine.connection(ctx.db_path, readonly=True) as conn:
            verify_if_match(parsed, engine.current_revision(conn))

    merged = {
        "host": body.get("host", current["host"]),
        "port": body.get("port", current["port"]),
        "security": body.get("security", current["security"]),
        "user": body.get("user", current["user"]),
        "from_addr": body.get("from_addr", current["from_addr"]),
        "authorized_recipients": (
            normalize_recipients(body["authorized_recipients"], "authorized_recipients")
            if "authorized_recipients" in body
            else list(current.get("authorized_recipients") or [])
        ),
    }
    fields = validate_smtp_fields(merged)
    merged.update(fields)

    pw_raw = body.get("password")
    if pw_raw is not None and not isinstance(pw_raw, str):
        raise field_error("password", "password 须为字符串")
    clear_pw = body.get("clear_password") is True
    if clear_pw and pw_raw:
        raise field_error("password", "password 与 clear_password 不能同时设置")
    password = pw_raw if pw_raw else None

    old_fields = {k: current[k] for k in ("host", "port", "security", "user", "from_addr")}
    new_fields = {k: merged[k] for k in ("host", "port", "security", "user", "from_addr")}
    fields_changed = old_fields != new_fields
    password_changed = (clear_pw and bool(current.get("password"))) or (password is not None and password != current.get("password"))
    changed = fields_changed or password_changed

    saved = save_smtp_file(ctx.db_path, merged, password=password, clear_password=clear_pw)
    paused_ids: list[str] = []
    warning = ""
    if changed:
        with ctx.uow() as uow:
            paused_ids = [str(r[0]) for r in uow.conn.execute("SELECT id FROM reminder_plans WHERE enabled = 1 ORDER BY id").fetchall()]
            now = _now_iso()
            uow.execute(
                "UPDATE reminder_plans SET authorized = 0, pause_reason = ?, revision = revision + 1, updated_at = ? WHERE enabled = 1",
                (SMTP_PAUSE_REASON, now),
            )
            uow.add_outbox("reminder.plans.paused", {"reason": "smtp_changed", "count": len(paused_ids)})
        rev = uow.revision
        warning = SMTP_PAUSE_REASON
    else:
        with engine.connection(ctx.db_path, readonly=True) as conn:
            rev = engine.current_revision(conn)

    return {
        **public_smtp_view(saved),
        "warning": warning,
        "paused_plans": paused_ids,
        "paused_count": len(paused_ids),
    }, rev

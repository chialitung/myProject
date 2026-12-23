"""Local mail plans. Preview and actual delivery share the same plain-text renderer.

The UI can approve a saved plan but cannot perform SMTP I/O. New plans and all
edits are paused. Approval never contains a reusable credential or an email body.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from pathlib import Path
from uuid import uuid4

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.domain.checks import BoardError, decode

from . import storage
from .rules import (
    COLUMNS, LIVE, MAIL_TIMEZONE, TYPES, ReminderError, addr, canonical,
    digest, mail_clock, mask, parse_day, recipient_tag,
)
from .smtp import SmtpTransport, smtp_status

_OPTIONS = {
    "due": ("即将到期", "今天起 3 天内到期的未完成工作项和阶段（含今天）", ("task", "stage")),
    "overdue": ("已逾期", "截止日期早于今天的未完成工作项和阶段", ("task", "stage")),
    "risks": ("待解决风险", "所有待解决的风险项", ("risk",)),
    "agenda": ("待处理事项", "所有待汇报、沟通或决策的未完成事项", ("agenda",)),
    "digest": ("项目摘要", "未完成的工作项、阶段、待解决风险与待处理事项", tuple(TYPES)),
}
_BUILTINS = {
    "due": ("近期到期提醒", [1, 2, 3, 4, 5], "09:00", "近期到期", "请核对即将到期的工作和阶段："),
    "overdue": ("逾期跟进", [1, 2, 3, 4, 5], "10:00", "逾期跟进", "以下工作或阶段已超过计划日期，请更新进展："),
    "risks": ("风险跟踪", [1, 3, 5], "14:00", "风险跟踪", "以下风险尚待解决，请核对处置进展："),
    "agenda": ("待办事项提醒", [1, 2, 3, 4, 5], "09:30", "待办事项", "以下事项尚待处理，请确认下一步安排："),
    "digest": ("每周项目摘要", [1], "09:00", "每周摘要", "以下为本周需要继续关注的工作、阶段、风险和事项："),
}
_TEMPLATE_FIELDS = {"name", "condition", "weekdays", "time", "subject", "body"}
_PLAN_FIELDS = _TEMPLATE_FIELDS | {"recipient_ids"}
_STAMP = {"id", "revision"}
_VARS = re.compile(r"{{(project|date|count|items)}}")
_KEY = secrets.token_bytes(32)
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS mail_plans (
           id TEXT PRIMARY KEY, revision INTEGER NOT NULL, spec TEXT NOT NULL,
           enabled INTEGER NOT NULL DEFAULT 0, paused_for TEXT, approval TEXT
       )""",
    """CREATE TABLE IF NOT EXISTS mail_templates (
           id TEXT PRIMARY KEY, revision INTEGER NOT NULL, spec TEXT NOT NULL
       )""",
    """CREATE TABLE IF NOT EXISTS mail_contacts (
           rid TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
           allow_titles INTEGER NOT NULL, active INTEGER NOT NULL
       )""",
)


def _need(ok, message="请核对邮件配置字段。", status=422):
    if not ok:
        raise BoardError("mail_plan_conflict" if status == 409 else "mail_plan_invalid", message, status)


def installed(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_plans'").fetchone() is not None


def _setup(c):
    if not installed(c):
        for stmt in _SCHEMA:
            c.execute(stmt)


def _plan(row):
    return dict(**json.loads(row["spec"]), id=row["id"], revision=row["revision"],
                enabled=bool(row["enabled"]), paused_for=row["paused_for"], approval=row["approval"])


def _public(plan):
    return {k: v for k, v in plan.items() if k != "approval"}


def active_plans(c):
    return [_plan(row) for row in c.execute("SELECT * FROM mail_plans WHERE enabled=1")] if installed(c) else []


def has_active(c):
    return bool(installed(c) and c.execute("SELECT 1 FROM mail_plans WHERE enabled=1 LIMIT 1").fetchone())


def get_plan(c, plan_id):
    row = installed(c) and c.execute("SELECT * FROM mail_plans WHERE id=?", (plan_id,)).fetchone()
    return _plan(row) if row else None


def pause_all(c, reason):
    if installed(c):
        c.execute("""UPDATE mail_plans SET enabled=0, paused_for=?, approval=NULL,
                     revision=revision+1 WHERE enabled=1""", (reason,))


def pause_plan(c, plan_id, reason):
    if installed(c):
        c.execute("""UPDATE mail_plans SET enabled=0, paused_for=?, approval=NULL,
                     revision=revision+1 WHERE id=?""", (reason, plan_id))


def _contacts(c):
    """Read active legacy subscriptions without copying them into a second allowlist."""
    rows = []
    if storage.installed(c):
        for row in c.execute("""SELECT rid,email,allow_titles,scope FROM notification_recipients
                              WHERE project_id=1 AND active=1 ORDER BY rowid"""):
            rows.append((row, True, json.loads(row["scope"])))
    if installed(c):
        for row in c.execute("SELECT rid,email,allow_titles FROM mail_contacts WHERE active=1 ORDER BY rowid"):
            rows.append((row, False, list(TYPES)))
    result, seen = {}, set()
    for row, legacy, kinds in rows:
        email = addr(row["email"])
        if email.lower() in seen:  # Never allow two entries to target the same mailbox.
            continue
        seen.add(email.lower())
        rid = row["rid"]
        item = {"rid": rid, "email": email, "legacy": legacy, "recipient": mask(email),
                "id": digest(["plan-recipient", legacy, rid])[:32], "recipient_tag": recipient_tag(rid),
                "allow_titles": bool(row["allow_titles"]), "kinds": sorted(kinds)}
        result[item["id"]] = item
    return result


def _safe_contact(item):
    return {k: v for k, v in item.items() if k not in ("email", "rid")}


def destinations(c, plan):
    saved = _contacts(c)
    selected = plan["recipient_ids"]
    if len(selected) != len(set(selected)) or any(rid not in saved for rid in selected):
        return []
    return [saved[rid] for rid in selected]


def _instance(c):
    path = Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve(strict=True)
    stat = path.stat()
    return str(path), stat.st_dev, stat.st_ino


def _identity(c, plan, transport):
    return digest(["approved-mail-plan-v1", _instance(c), MAIL_TIMEZONE, transport.identity,
                   _public(plan), destinations(c, plan)])


def approved(c, plan, transport):
    if not plan or not plan.get("enabled") or not plan.get("approval"):
        return False
    if not destinations(c, plan) or plan != get_plan(c, plan["id"]):
        return False
    return hmac.compare_digest(plan["approval"], _identity(c, plan, transport))


def _line(value):
    return " ".join(str(value or "").split())[:100]


def render(plan, board, day, allow_titles=False, kinds=None):
    """Render at most 40 items. Do not reference owners, notes, details or full records."""
    selected = _OPTIONS[plan["condition"]][2]
    rows = []
    for kind in selected:
        if kinds is not None and kind not in kinds:
            continue
        table, date_field = COLUMNS[kind]
        for item in board.get(table, []):
            if item.get("status") not in LIVE[kind]:
                continue
            due = item.get(date_field or "dueDate")
            if plan["condition"] in ("due", "overdue"):
                if not due:
                    continue
                days = (parse_day(due) - day).days
                if not (0 <= days <= 3 if plan["condition"] == "due" else days < 0):
                    continue
            rows.append((due or "", kind, item))
    rows.sort(key=lambda row: (row[0] or "9999-12-31", row[1], row[2]["id"]))
    lines = []
    for due, kind, row in rows[:40]:
        parts = [f"{TYPES[kind]} #{row['id']}"]
        if allow_titles and (title := _line(row.get("title") or row.get("name"))):
            parts.append(title)
        if due:
            parts.append("时限 " + due)
        lines.append(" · ".join(parts))
    if len(rows) > len(lines):
        lines.append(f"另有 {len(rows) - len(lines)} 项，请在项目看板中查看。")
    values = {
        "project": (_line(board.get("project", {}).get("name")) if allow_titles else "") or "项目进展",
        "date": day.isoformat(), "count": str(len(rows)), "items": "\n".join(lines) or "暂无符合条件的记录。",
    }
    # Single pass, no evaluation or recursive expansion of imported record text.
    def expand(text):
        return _VARS.sub(lambda token: values[token[1]], text)

    return {"count": len(rows), "subject": expand(plan["subject"]), "body": expand(plan["body"])}


def _validate(value, *, template=False, preview=False):
    required = _TEMPLATE_FIELDS if template else _PLAN_FIELDS
    _need(isinstance(value, dict) and set(value) in (required, required | _STAMP))
    if "id" in value:
        _stamp(value)
    spec = {k: value[k] for k in required}
    for key, limit, label in [("name", 60, "名称"), ("subject", 180, "邮件主题"), ("body", 8000, "邮件正文")]:
        text = spec[key]
        _need(isinstance(text, str) and text.strip() and len(text) <= limit,
              f"{label}须填写且不超过 {limit} 字。")
        _need(not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text), f"{label}含无效控制字符。")
        if key != "body":
            _need(len(text.splitlines()) == 1 and not re.search(r"[\r\n\t\u0085\u2028\u2029]", text),
                  f"{label}不能包含换行。")
        if key == "name":
            spec[key] = text.strip()
            continue
        rest = _VARS.sub("", text)
        _need("{{" not in rest and "}}" not in rest, "存在不支持的变量，请使用可选变量。")
        _need(len(_VARS.findall(text)) <= (5 if key == "subject" else 32), f"{label}中的变量过多。")
        _need(text.count("{{items}}") <= (0 if key == "subject" else 1), "明细变量只能在正文中使用一次。")
    _need(isinstance(spec["condition"], str) and spec["condition"] in _OPTIONS, "请选择有效的项目条件。")
    _need(isinstance(spec["time"], str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", spec["time"]),
          "请按北京时间填写 HH:MM。")
    days = spec["weekdays"]
    _need(isinstance(days, list) and 1 <= len(days) <= 7
          and all(type(day) is int and 1 <= day <= 7 for day in days) and len(days) == len(set(days)),
          "请选择有效的发送日。")
    spec["weekdays"] = sorted(days)
    if not template:
        ids = spec["recipient_ids"]
        _need(isinstance(ids, list) and (preview or ids) and len(ids) <= 100
              and all(isinstance(x, str) for x in ids) and len(set(ids)) == len(ids),
              "请选择 1 至 100 名不重复的收件人。")
    return spec


def _stamp(obj):
    _need(isinstance(obj.get("id"), str) and 0 < len(obj["id"]) <= 80
          and type(obj.get("revision")) is int and obj["revision"] >= 1, "缺少有效版本，请重新载入。")


def _match(current, value):
    _need(current and current["revision"] == value["revision"], "该配置已被修改或删除，请重新载入。", 409)


def _templates(c):
    result = {}
    for condition, (name, weekdays, at, caption, lead) in _BUILTINS.items():
        key = "preset_" + condition
        result[key] = dict(id=key, builtin=True, revision=1, name=name, condition=condition,
                           time=at, weekdays=weekdays, subject="{{project}} · " + caption + "（{{count}} 项）",
                           body="{{date}}\n\n" + lead + "\n\n{{items}}\n\n请在项目进展看板中核对最新状态。")
    if installed(c):
        for row in c.execute("SELECT * FROM mail_templates ORDER BY rowid"):
            key = row["id"]
            result[key] = dict(**json.loads(row["spec"]), id=key, revision=row["revision"], builtin=key in result)
    return result


def _template(c, body):
    action = body.get("action")
    current = _templates(c)
    if action == "delete":
        _need(set(body) == {"action", "id", "revision"})
        _stamp(body)
        item = current.get(body["id"])
        _match(item, body)
        _need(not item["builtin"], "预设模板可编辑，不能删除。")
        c.execute("DELETE FROM mail_templates WHERE id=?", (body["id"],))
        return {"deleted": True}
    _need(action == "save" and set(body) == {"action", "template"})
    obj = body["template"]
    spec = _validate(obj, template=True)
    if "id" in obj:
        _match(current.get(obj["id"]), obj)
        key, revision = obj["id"], obj["revision"] + 1
    else:
        _need(len(current) < 100, "最多可保存 100 个模板。")
        key, revision = uuid4().hex, 1
    _setup(c)
    c.execute("""INSERT INTO mail_templates VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                 spec=excluded.spec,revision=excluded.revision""", (key, revision, canonical(spec)))
    return {"template": _templates(c)[key]}


def _contact(c, body):
    saved = _contacts(c)
    if body.get("action") == "delete":
        _need(set(body) == {"action", "id"} and isinstance(body["id"], str))
        item = saved.get(body["id"])
        _need(item, "收件人不存在。", 404)
        if installed(c):
            for row in c.execute("SELECT spec FROM mail_plans"):
                _need(body["id"] not in json.loads(row[0])["recipient_ids"], "有计划正在引用该收件人。", 409)
        if item["legacy"]:
            c.execute("UPDATE notification_recipients SET active=0 WHERE project_id=1 AND rid=?", (item["rid"],))
            storage.pause(c, 1, "recipients_changed")
        else:
            c.execute("UPDATE mail_contacts SET active=0 WHERE rid=?", (item["rid"],))
        return {"deleted": True}
    _need(set(body) == {"email", "allow_titles"} and type(body["allow_titles"]) is bool)
    email = addr(body["email"])
    _need(not any(t["email"].lower() == email.lower() for t in saved.values()), "收件人已保存，请直接选择。", 409)
    _need(len(saved) < 200, "收件人列表已满，请先移除不使用的联系人。")
    _setup(c)
    c.execute("""INSERT INTO mail_contacts VALUES(?,?,?,1)
                 ON CONFLICT(email) DO UPDATE SET active=1,allow_titles=excluded.allow_titles""",
              (uuid4().hex, email, body["allow_titles"]))
    item = next(t for t in _contacts(c).values() if t["email"].lower() == email.lower())
    return {"recipient": _safe_contact(item)}


def _relay():
    try:
        if smtp_status()["password_set"]:
            return SmtpTransport()
    except ReminderError:
        pass
    return None


def _listing(c):
    from .plan_runner import worker_status
    plans = []
    if installed(c):
        plans = [_public(_plan(row)) for row in c.execute("SELECT * FROM mail_plans ORDER BY rowid DESC")]
    return {
        "plans": plans, "templates": list(_templates(c).values()),
        "recipients": [_safe_contact(t) for t in _contacts(c).values()],
        "conditions": [{"id": key, "label": label, "description": description}
                       for key, (label, description, _) in _OPTIONS.items()],
        "timezone": MAIL_TIMEZONE, "today": mail_clock().date().isoformat(),
        "smtp_ready": _relay() is not None,
        **worker_status(c),
    }


def _proof(c, plan, relay, snapshot, day, expires):
    payload = [
        _identity(c, plan, relay), snapshot["revision"], digest(snapshot["data"]),
        day.isoformat(), expires,
    ]
    return f"{expires}." + hmac.digest(_KEY, canonical(payload).encode(), "sha256").hex()


def _preview(c, body, load_board):
    _need(set(body) in ({"action", "plan", "date"}, {"action", "plan"}))
    obj = body["plan"]
    spec = _validate(obj, preview=True)
    current = get_plan(c, obj["id"]) if "id" in obj else None
    if "id" in obj:
        _match(current, obj)
    targets = destinations(c, spec)
    _need(len(targets) == len(spec["recipient_ids"]), "收件人名单已变更，请重新选择。", 409)
    today = mail_clock().date()
    day = parse_day(body["date"]) if "date" in body else today
    snapshot = load_board(1)
    base = render(spec, snapshot["data"], day)
    previews, cache = [], {}
    for item in targets:
        key = item["allow_titles"], tuple(item["kinds"])
        if key not in cache:
            cache[key] = render(spec, snapshot["data"], day, *key)
        previews.append({**_safe_contact(item), **cache[key]})
    blocked, proof = None, None
    if not current or any(spec[k] != current[k] for k in spec):
        blocked = "请先保存计划，再预览并启用。"
    elif current["enabled"]:
        blocked = "计划已启用。"
    elif day != today:
        blocked = "启用前请预览北京时间今天的内容。"
    elif not any(set(r["kinds"]).intersection(_OPTIONS[spec["condition"]][2]) for r in targets):
        blocked = "该条件不在收件人的订阅范围内，请更换收件人。"
    elif (relay := _relay()) is None:
        blocked = "请先配置 SMTP 服务及密码或授权码。"
    else:
        proof = _proof(c, current, relay, snapshot, day, int(time.time()) + 600)
    return dict(**base, business_date=day.isoformat(), timezone=MAIL_TIMEZONE,
                recipient_previews=previews, proof=proof, blocked=blocked)


def _enable(c, plan, proof, load_board):
    _need(not plan["enabled"], "计划已启用。", 409)
    relay = _relay()
    _need(relay is not None, "请先配置 SMTP 服务。", 409)
    _need(isinstance(proof, str) and re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{64}", proof),
          "请先预览并核对收件人和正文。", 409)
    expiry = int(proof.partition(".")[0])
    expected = _proof(c, plan, relay, load_board(1), mail_clock().date(), expiry)
    _need(expiry >= time.time() and hmac.compare_digest(proof, expected),
          "预览已过期，或配置、看板已变更，请重新预览。", 409)
    if storage.installed(c):
        _need(not c.execute("""SELECT 1 FROM mail_outbox WHERE project_id=1 AND status='sending'
                               AND lease_until>?""", (storage.stamp(),)).fetchone(),
              "原规则有邮件正在提交，请稍后重试。", 409)
        if c.execute("SELECT 1 FROM notification_policies WHERE project_id=1 AND enabled=1").fetchone():
            storage.pause(c, 1, "plans_enabled")
    active = dict(plan, enabled=True, paused_for=None, revision=plan["revision"] + 1)
    c.execute("""UPDATE mail_plans SET enabled=1, paused_for=NULL, approval=?,revision=?
                 WHERE id=?""", (_identity(c, active, relay), active["revision"], plan["id"]))


def _change(c, body, load_board):
    from .plan_runner import plan_busy
    action = body.get("action")
    if action == "save":
        _need(set(body) == {"action", "plan"})
        obj = body["plan"]
        spec = _validate(obj)
        _need(destinations(c, spec), "收件人名单已变化，请重新选择。", 409)
        _setup(c)
        if "id" not in obj:
            _need(c.execute("SELECT COUNT(*) FROM mail_plans").fetchone()[0] < 100,
                  "最多可保存 100 个计划。")
            key = uuid4().hex
            c.execute("INSERT INTO mail_plans(id,revision,spec,paused_for) VALUES(?,1,?,'draft')",
                      (key, canonical(spec)))
            return {"plan": _public(get_plan(c, key))}
    else:
        _need(action in ("delete", "pause", "enable"))
        _need(set(body) == ({"action", "id", "revision", "proof"} if action == "enable"
                           else {"action", "id", "revision"}))
        obj = body
        _stamp(obj)
    key = obj["id"]
    current = get_plan(c, key)
    _match(current, obj)
    _need(not plan_busy(c, key), "正在向邮件服务器提交，请稍后再操作。", 409)
    if action == "delete":
        _need(not current["enabled"], "请先暂停该计划再删除。", 409)
        c.execute("DELETE FROM mail_plans WHERE id=?", (key,))
        return {"deleted": True}
    if action == "pause":
        pause_plan(c, key, "manual")
    elif action == "enable":
        _enable(c, current, body["proof"], load_board)
    else:
        pause_plan(c, key, "config_changed")
        c.execute("UPDATE mail_plans SET spec=? WHERE id=?", (canonical(spec), key))
    return {"plan": _public(get_plan(c, key))}


def _request(db_path, load_board, kind, raw=None):
    try:
        payload = decode(raw) if raw is not None else None
        write = payload is not None and not (kind == "plans" and payload.get("action") == "preview")
        with storage.connect(db_path, write=write) as c:
            if payload is None:
                return _listing(c)
            if kind == "templates":
                return _template(c, payload)
            if kind == "recipients":
                return _contact(c, payload)
            if not write:
                return _preview(c, payload, load_board)
            return _change(c, payload, load_board)
    except ReminderError as exc:
        raise BoardError("mail_plan_invalid", str(exc)) from None


def install(app, prefix, db_path, load_board):
    """Same-source, JSON and CSRF checks are enforced by the local app middleware."""
    def guard(project_id):
        _need(project_id == 1, "项目不存在。", 404)

    @app.get(prefix + "/plans")
    def index(project_id: int):
        guard(project_id)
        return _request(db_path, load_board, "plans")

    def route(kind):
        async def endpoint(project_id: int, request: Request):
            guard(project_id)
            raw = bytearray()
            async for chunk in request.stream():
                _need(len(raw) + len(chunk) <= 128 * 1024, "请求不能超过 128 KiB。", 413)
                raw.extend(chunk)
            return await run_in_threadpool(_request, db_path, load_board, kind, raw)
        app.add_api_route(prefix + "/" + kind, endpoint, methods=["POST"], name="mail_" + kind)

    for name in ("plans", "templates", "recipients"):
        route(name)

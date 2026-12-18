"""Local rule and SMTP editors. No delivery or approval in request handlers."""

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.domain.checks import decode

from .rules import DEFAULTS, MAIL_TIMEZONE, ReminderError, digest, mask, policy, recipient_tag
from .smtp import save_smtp, smtp_status
from .storage import connect, read_policy, store_policy


def _read(c, project_id):
    # Read the authoritative project timezone *inside* the same transaction as the policy.
    row = c.execute("SELECT timezone FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, "项目不存在")
    zone = row["timezone"]
    p = read_policy(c, project_id, zone)
    settings = p["settings"]
    recipients = settings["recipients"]
    lookup = {recipient_tag(r["rid"]): r["email"] for r in recipients}
    if len(lookup) != len(recipients):
        raise ReminderError("收件人标识冲突，请由本机管理员核对名单。")
    # Detect CLI edits, import pauses and approvals as well as edits from other pages.
    # A mere scan or an unrelated board edit should not invalidate a pending form.
    rev = digest(
        [
            "mail-editor-v1",
            project_id,
            zone,
            p.get("instance"),
            p["version"],
            settings,
            p["enabled"],
            p["paused_for"],
            p.get("approval"),
        ]
    )
    return {
        "revision": rev,
        "version": p["version"],
        "timezone": MAIL_TIMEZONE,
        "project_timezone": zone,
        "enabled": p["enabled"] and settings["timezone"] == zone,
        "paused_for": p["paused_for"] if settings["timezone"] == zone else "timezone_changed",
        "rules": {k: settings[k] for k in DEFAULTS},
        "recipients": [
            {
                "recipient": mask(r["email"]),
                "recipient_tag": recipient_tag(r["rid"]),
                "kinds": r["kinds"],
                "allow_titles": r["allow_titles"],
            }
            for r in recipients
        ],
    }, lookup


def _validate(body, current, lookup):
    if set(body) != {"base_revision", "confirm_pause", "rules", "recipients"}:
        raise ReminderError("请提交完整规则和收件人名单，不得包含其他字段。")
    if body["confirm_pause"] is not True:
        raise ReminderError("保存会暂停发送并撤销原授权，请先确认。")
    if not isinstance(body["base_revision"], str) or body["base_revision"] != current["revision"]:
        raise HTTPException(409, "规则或授权已变更。草稿已保留，请核对最新配置后再保存。")
    rules, rows = body["rules"], body["recipients"]
    if not isinstance(rules, dict) or rules.keys() != DEFAULTS.keys():
        raise ReminderError("邮件规则字段缺少或无效。")
    if not isinstance(rows, list) or len(rows) > 100:
        raise ReminderError("最多可配置 100 名收件人。")
    recipients = []
    common = {"kinds", "allow_titles"}
    for row in rows:
        if not isinstance(row, dict) or set(row) not in (common | {"recipient_tag"}, common | {"email"}):
            raise ReminderError("请为每名收件人指定地址或已有标识、订阅范围及标题权限。")
        if "recipient_tag" in row:
            tag = row["recipient_tag"]
            if not isinstance(tag, str) or tag not in lookup:
                raise ReminderError("收件人标识无效，请核对最新名单。")
            row = {**row, "email": lookup[tag]}
            del row["recipient_tag"]
        recipients.append(row)
    return policy({**rules, "timezone": current["project_timezone"], "recipients": recipients})


def _edit(path, project_id, body=None):
    if project_id != 1:
        raise HTTPException(404, "项目不存在")
    try:
        with connect(path, write=body is not None) as c:
            current, lookup = _read(c, project_id)
            if body is not None:
                store_policy(c, _validate(body, current, lookup), project_id)
                current, _ = _read(c, project_id)
            return current
    except ReminderError as exc:
        raise HTTPException(422, str(exc)) from None


def install(app, prefix, db_path):
    @app.get(prefix + "/rules")
    def read_rules(project_id: int):
        return _edit(db_path, project_id)

    @app.post(prefix + "/rules")
    async def save_rules(project_id: int, request: Request):
        # Same local host, Origin, JSON and CSRF middleware as the board. Reject duplicate keys.
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 128 * 1024:
                raise HTTPException(413, "邮件规则不能超过 128 KiB。")
            raw.extend(chunk)
        return await run_in_threadpool(_edit, db_path, project_id, decode(raw))

    @app.get(prefix + "/smtp")
    def read_smtp(project_id: int):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        return smtp_status()

    @app.post(prefix + "/smtp")
    async def edit_smtp(project_id: int, request: Request):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 8192:
                raise HTTPException(413, "SMTP 配置不能超过 8 KiB。")
            raw.extend(chunk)
        try:
            return await run_in_threadpool(save_smtp, db_path, decode(raw))
        except ReminderError as exc:
            raise HTTPException(422, str(exc)) from None

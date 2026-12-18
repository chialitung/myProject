"""Explicit local weekly delivery. Never schedules, opens a relay on preview, or retries."""

import hmac
import json
import re
import secrets
import time
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import make_msgid

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.reminders.plans import _relay
from app.reminders.rules import TYPES, ReminderError, addr
from app.reminders.smtp import Cancelled, DeliveryError, attach_report

from .domain import canonical, plain
from .ledger import fail, now

_KEY = secrets.token_bytes(32)
_POLICY = "report_mail_policy"
_DELIVERIES = "report_mail_deliveries"
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS report_mail_policy(
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), relay_identity TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS report_mail_deliveries(
        artifact_sha TEXT PRIMARY KEY, report_id TEXT NOT NULL, version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','not_sent','unknown')),
        message_id TEXT NOT NULL UNIQUE, updated_at TEXT NOT NULL,
        FOREIGN KEY(report_id,version) REFERENCES report_versions(report_id,version)
    )""",
)


class Addresses(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient: str = Field(max_length=26000)
    cc: str = Field("", max_length=26000)


class Defaults(Addresses):
    revision: int = Field(ge=0, strict=True)


class MailRequest(Addresses):
    confirm_send: StrictBool
    proof: str = Field(max_length=150)


class MailSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    enabled: StrictBool
    confirm_one_click: StrictBool = False
    proof: str = Field(default="", max_length=150)


class SavedSend(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_send: StrictBool
    proof: str = Field(max_length=150)


def addresses(body, *, saving=False):
    def parse(text, label):
        try:
            return [addr(item.strip()) for item in re.split(r"[,，;；、\r\n]", text) if item.strip()]
        except ReminderError:
            fail(f"{label}邮箱格式有误，请填写完整地址，多个邮箱之间可用逗号或换行。", 422)

    to, cc = parse(body.recipient, "收件人"), parse(body.cc, "抄送人")
    if not to and not (saving and not cc):
        fail("请至少填写一位收件人。", 422)
    if len(to) + len(cc) > 100:
        fail("收件人和抄送人合计最多 100 位。", 422)
    if len({v.lower() for v in to + cc}) != len(to) + len(cc):
        fail("收件人和抄送人中有重复邮箱，请删除重复地址。", 422)
    return to, cc


def _exists(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def _setup(con):
    for statement in _SCHEMA:
        con.execute(statement)


def _check_contacts(con, recipients):
    emails = {v.lower() for v in recipients}
    if not emails:
        return
    grants = {}
    for table, sql in (
        ("notification_recipients", "SELECT email,active,allow_titles,scope FROM notification_recipients WHERE project_id=1"),
        ("mail_contacts", "SELECT email,active,allow_titles,NULL AS scope FROM mail_contacts"),
    ):
        if not _exists(con, table):
            continue
        for row in con.execute(sql):
            name = row["email"].lower()
            if name not in emails:
                continue
            active = grants.setdefault(name, [])
            if not row["active"]:
                continue
            try:
                scope = set(json.loads(row["scope"])) if row["scope"] is not None else set(TYPES)
            except (TypeError, ValueError):
                scope = set()
            active.append(bool(row["allow_titles"]) and scope == set(TYPES))
    # A named but revoked recipient is not equivalent to a new explicitly saved
    # address. Among active permissions, enforce the most restrictive scope.
    if any(not active or not all(active) for active in grants.values()):
        fail("部分邮箱已停用或无权接收完整周报。请修改周报名单或核对收件权限。", 403)


def _defaults(con):
    row = con.execute(
        "SELECT revision,recipients AS recipient,cc FROM report_mail_defaults WHERE id=1"
    ).fetchone()
    return dict(row) if row else {"revision": 0, "recipient": "", "cc": ""}


def defaults(ledger):
    with ledger.db() as con:
        return _defaults(con)


def save_defaults(ledger, body):
    to, cc = addresses(body, saving=True)
    with ledger.db(True) as con:
        _check_contacts(con, to + cc)
        previous = _defaults(con)
        if previous["revision"] != body.revision:
            fail("默认邮件名单已在其他页面修改，请重新载入。")
        saved = {"revision": body.revision + 1, "recipient": ", ".join(to), "cc": ", ".join(cc)}
        con.execute(
            """INSERT INTO report_mail_defaults VALUES(1,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,
                    recipients=excluded.recipients,cc=excluded.cc""",
            (saved["revision"], saved["recipient"], saved["cc"]),
        )
    return {"revision": saved["revision"]}


def _policy(con):
    row = _exists(con, _POLICY) and con.execute(
        "SELECT revision,enabled,relay_identity FROM report_mail_policy WHERE id=1"
    ).fetchone()
    return dict(row) if row else {"revision": 0, "enabled": 0, "relay_identity": None}


def _attempt(con, artifact_sha):
    row = _exists(con, _DELIVERIES) and con.execute(
        "SELECT status,message_id,updated_at FROM report_mail_deliveries WHERE artifact_sha=?", (artifact_sha,)
    ).fetchone()
    return dict(row) if row else None


def _sign(purpose, scope, nonce):
    encoded = canonical([purpose, scope, nonce]).encode()
    return nonce + "." + hmac.digest(_KEY, encoded, "sha256").hex()


def _proof(purpose, scope):
    return _sign(purpose, scope, f"{int(time.time()) + 900}.{secrets.token_hex(12)}")


def _verify(purpose, scope, proof):
    if not re.fullmatch(r"\d{1,12}\.[a-f0-9]{24}\.[a-f0-9]{64}", proof):
        fail("请重新核对本次邮件。")
    nonce = proof.rsplit(".", 1)[0]
    if not hmac.compare_digest(proof, _sign(purpose, scope, nonce)):
        fail("邮件设置、默认名单或附件已变化，请核对最新内容。")
    if int(nonce.split(".")[0]) < time.time():
        fail("邮件预览已过期，请重新核对。")


def _readiness(con, relay):
    policy, saved = _policy(con), _defaults(con)
    problem, to, cc = "", [], []
    if not relay:
        problem = "smtp_missing"
    elif not saved["recipient"]:
        problem = "recipient_missing"
    else:
        try:
            to, cc = addresses(Addresses(**{k: saved[k] for k in ("recipient", "cc")}))
            _check_contacts(con, to + cc)
        except (HTTPException, ValueError):
            problem = "recipient_invalid"
    enabled = bool(policy["enabled"] and relay and policy["relay_identity"] == relay.identity)
    return policy, saved, problem, enabled, to, cc


def _settings(con, relay):
    policy, saved, problem, enabled, _, _ = _readiness(con, relay)
    return {
        "revision": policy["revision"], "enabled": enabled, "requested": bool(policy["enabled"]),
        "setup_issue": problem, "smtp_ready": relay is not None, "sender": relay.sender if relay else "",
        "defaults": saved,
        "enable_proof": _proof("enable", [policy, saved, relay.identity]) if not problem else None,
    }


def settings(ledger):
    with ledger.db() as con:
        return _settings(con, _relay())


def save_settings(ledger, body):
    with ledger.db(True) as con:
        relay = _relay()
        policy, saved, problem, _, _, _ = _readiness(con, relay)
        if body.revision != policy["revision"]:
            fail("周报投递开关已变化，请重新载入。")
        identity = None
        if body.enabled:
            if not body.confirm_one_click:
                fail("请确认点击发送按钮会立即投递完整周报。", 422)
            if problem:
                fail("请先配置 SMTP 并保存有权接收完整周报的默认名单。")
            identity = relay.identity
            _verify("enable", [policy, saved, identity], body.proof)
        _setup(con)
        con.execute(
            """INSERT INTO report_mail_policy VALUES(1,?,?,?)
               ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,
               enabled=excluded.enabled,relay_identity=excluded.relay_identity""",
            (body.revision + 1, int(body.enabled), identity),
        )
        return _settings(con, relay)


def _message(con, ledger, rid):
    row = ledger.row(con, rid)
    if row["status"] not in ("approved", "exported"):
        fail("请先生成周报。")
    artifact = ledger.artifact(con, rid, row["version"])
    facts = json.loads(row["facts_json"])
    project = plain(facts["project"])[:80]
    date = facts["report_date"]
    filename = row["filename"] or f"项目周报_{row['week_start']}.html"
    if not re.fullmatch(r"项目周报_\d{4}-\d{2}-\d{2}(?:_v\d+)?\.html", filename):
        fail("周报附件名称无效。")
    message = {
        "subject": f"{project} · 项目周报（{date}）",
        "body": f"您好，\n\n附件为{project}周报（{facts['week_start']} 至 {facts['weeks'][1]['end']}），包含模块排期、三周重点工作与风险。请下载 HTML 附件，用浏览器离线打开。",
        "filename": filename,
    }
    return row, message, artifact


def _binding(row, message):
    return [row["report_id"], row["version"], row["artifact_sha"], message]


def preview(ledger, rid):
    with ledger.db() as con:
        row, message, _ = _message(con, ledger, rid)
        relay = _relay()
        policy, saved, problem, enabled, _, _ = _readiness(con, relay)
        attempt = _attempt(con, row["artifact_sha"])
        if attempt and attempt["status"] != "not_sent":
            reason = attempt["status"]
        elif not policy["enabled"]:
            reason = "off"
        elif problem:
            reason = problem
        elif not enabled:
            reason = "smtp_changed"
        else:
            reason = ""
        base = _binding(row, message)
        proof = _proof("send", [base, policy, saved, attempt]) if not reason else None
    return {
        **message, "defaults": saved, "enabled": enabled, "send_blocked": reason,
        "delivery": attempt,
        "proof": _proof("draft", base), "send_proof": proof,
    }


def submit(ledger, rid, body):
    # Keep the editable draft contract. Sending arbitrary addresses through this
    # old endpoint is not the saved-list, one-click flow.
    if body.confirm_send:
        fail("此入口只下载草稿。请从周报中心核对默认名单后点击「发送周报邮件」。", 403)
    to, cc = addresses(body)
    with ledger.db() as con:
        row, message, artifact = _message(con, ledger, rid)
        _verify("draft", _binding(row, message), body.proof)
        _check_contacts(con, to + cc)
    draft = EmailMessage(policy=SMTP)
    draft["X-Unsent"] = "1"
    draft["To"] = ", ".join(to)
    if cc:
        draft["Cc"] = ", ".join(cc)
    draft["Subject"] = message["subject"]
    draft.set_content(message["body"], charset="utf-8")
    attach_report(draft, message["filename"], artifact)
    return Response(
        draft.as_bytes(),
        media_type="message/rfc822",
        headers={"Content-Disposition": 'attachment; filename="weekly.eml"', "Cache-Control": "no-store"},
    )


def one_click(ledger, rid, body):
    if not body.confirm_send:
        fail("请使用「发送周报邮件」明确提交。", 422)
    with ledger.db(True) as con:
        row, message, artifact = _message(con, ledger, rid)
        base = _binding(row, message)
        sha = row["artifact_sha"]
        attempt = _attempt(con, sha)
        if attempt and attempt["status"] != "not_sent":
            fail("同一份周报已有提交记录，未重复发送。")
        relay = _relay()
        policy, saved, problem, enabled, to, cc = _readiness(con, relay)
        if not enabled or problem:
            fail("当前未具备手动投递条件，请核对开关、SMTP 和默认名单。", 403)
        _verify("send", [base, policy, saved, attempt], body.proof)
        message_id = make_msgid(domain="tm-board.local")
        _setup(con)
        con.execute(
            """INSERT INTO report_mail_deliveries VALUES(?,?,?,'pending',?,?)
               ON CONFLICT(artifact_sha) DO UPDATE SET report_id=excluded.report_id,version=excluded.version,
               status='pending',message_id=excluded.message_id,updated_at=excluded.updated_at""",
            (sha, rid, row["version"], message_id, now()),
        )

    def check_current():
        # Revalidate before SMTP contact and again at the DATA boundary. No
        # connection waits inside a SQLite write transaction.
        try:
            with ledger.db() as con:
                current, content, _ = _message(con, ledger, rid)
                latest, defaults_now, issue, armed, _, _ = _readiness(con, _relay())
                claimed = _attempt(con, sha)
                if (
                    not armed or issue or latest != policy or defaults_now != saved
                    or _binding(current, content) != base
                    or not claimed or claimed["message_id"] != message_id or claimed["status"] != "pending"
                ):
                    raise Cancelled()
        except HTTPException as exc:
            raise Cancelled() from exc

    def record(status):
        # Unconfirmed or interrupted submissions stay blocked after restart.
        # Only a definite failure unlocks a NEW preview and deliberate click.
        with ledger.db(True) as con:
            updated = con.execute(
                """UPDATE report_mail_deliveries SET status=?,updated_at=?
                   WHERE artifact_sha=? AND message_id=? AND status='pending'""",
                (status, now(), sha, message_id),
            )
            if updated.rowcount != 1:
                fail("无法确认投递状态，请先核对邮件服务器。")

    try:
        relay.deliver_weekly(
            to, message_id, lambda: {**message, "attachment": artifact},
            cc=cc, authorize=check_current,
        )
    except Cancelled:
        record("not_sent")
        fail("名单、权限或设置已变化，未发送。请重新核对。")
    except DeliveryError as exc:
        if exc.category == "unknown":
            record("unknown")
            fail("无法确认邮件服务器是否接收。请核对收件箱或服务器日志，不要重发。", 502)
        record("not_sent")
        fail("邮件服务器未接收周报。请核对 SMTP 设置和默认名单。", 502)
    except Exception:  # Unexpected faults after a claim must never cause a blind repeat.
        record("unknown")
        fail("投递结果无法确认。请先核对收件箱或服务器日志，不要重发。", 502)
    record("accepted")
    return {"status": "accepted", "message_id": message_id}

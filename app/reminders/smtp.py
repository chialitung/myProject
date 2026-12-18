"""A single-envelope SMTP transport. Only approved sender settings are available here."""

from __future__ import annotations

import os
import re
import secrets
import smtplib
import ssl
import stat
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path

from app.deepseek_config import _path, _replace, _writer
from app.domain.checks import BoardError, decode
from app.platform_fs import require_private

from .rules import ReminderError, addr, digest


def private_file(path):
    """Read a short secret/config owned by this user. Refuse symlinks or group/world access."""
    if not path or not Path(path).is_absolute():
        raise ReminderError("请使用私有配置文件的绝对路径")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if st.st_uid != os.getuid() or st.st_mode & 0o077 or not stat.S_ISREG(st.st_mode):
            raise ReminderError("配置或凭据文件必须由当前用户拥有且仅本人可读")
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ReminderError("配置文件过大")
    return raw.decode("utf-8")


FIELDS = {"host", "port", "security", "user", "sender"}
DEFAULTS = {"host": "", "port": 465, "security": "ssl", "user": "", "sender": ""}
LIMIT = 8192


def fields(value):
    host, port, security, user = (value[k] for k in ("host", "port", "security", "user"))
    if (
        not isinstance(host, str) or not 1 <= len(host) <= 253
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", x)
                   for x in host.split("."))
        or type(port) is not int or not 1 <= port <= 65535
        or security not in ("ssl", "starttls")
        or not isinstance(user, str) or not 1 <= len(user) <= 254
        or not user.isascii() or not all("!" <= ch <= "~" for ch in user)
    ):
        raise ReminderError("请检查 SMTP 主机、TLS 模式、端口和用户名")
    return {"host": host, "port": port, "security": security, "user": user, "sender": addr(value["sender"])}


def valid_password(value):
    # smtplib AUTH encodes credentials as ASCII. Never coerce or trim a saved password.
    return isinstance(value, str) and 1 <= len(value) <= 1024 and all(" " <= ch <= "~" for ch in value)


def _smtp_path(create=False):
    return _path(create=create, filename="smtp.json")


def _environment():
    security = os.getenv("TM_SMTP_SECURITY", "ssl")
    port = os.getenv("TM_SMTP_PORT", "465" if security == "ssl" else "587")
    if not port.isascii() or not port.isdecimal() or len(port) > 5:
        raise ReminderError("请检查 SMTP 端口")
    return fields({
        "host": os.getenv("TM_SMTP_HOST", ""), "port": int(port), "security": security,
        "user": os.getenv("TM_SMTP_USER", ""), "sender": os.getenv("TM_SMTP_FROM", ""),
    })


def local_config(path=None):
    path = _smtp_path() if path is None else path
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if info.st_size > LIMIT:
        raise ValueError
    require_private(path, directory=False)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as f:
        opened = os.fstat(f.fileno())
        if not os.path.samestat(info, opened) or not stat.S_ISREG(opened.st_mode):
            raise PermissionError
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    data = decode(raw)
    if not isinstance(data.get("revision"), str) or not re.fullmatch(r"[a-f0-9]{32}", data["revision"]):
        raise ValueError
    if set(data) == {"revision", "disabled"} and data["disabled"] is True:
        return data
    if set(data) != FIELDS | {"revision", "password"} or not valid_password(data["password"]):
        raise ValueError
    data.update(fields(data))
    return data


def _status(data):
    if data is None:
        try:
            values = _environment()
            source = "environment"
            password_set = bool(os.getenv("TM_SMTP_PASSWORD_FILE"))
        except ReminderError:
            values, source, password_set = DEFAULTS, "none", False
        return {**values, "source": source, "password_set": password_set,
                "revision": digest([source, values, password_set])}
    if data.get("disabled"):
        return {**DEFAULTS, "source": "disabled", "password_set": False, "revision": data["revision"]}
    return {**{k: data[k] for k in FIELDS}, "source": "local",
            "password_set": True, "revision": data["revision"]}


def smtp_status():
    try:
        return _status(local_config())
    except (BoardError, OSError, RuntimeError, ValueError):
        return {**DEFAULTS, "source": "unavailable", "password_set": False, "revision": ""}


def save_smtp(db_path, body):
    from .plan_runner import plan_busy
    from .plans import pause_all
    from .storage import connect, installed, pause, stamp

    base = {"base_revision", "confirm_pause"}
    clearing = set(body) == base | {"disable"} and body["disable"] is True
    if body.get("confirm_pause") is not True or (
        not clearing and not base | FIELDS <= set(body) <= base | FIELDS | {"password"}
    ):
        raise ReminderError("请提交有效的 SMTP 配置并确认暂停发送")
    try:
        with _writer(path := _smtp_path(create=True), code="smtp_busy"):
            existing = local_config(path)
            if body["base_revision"] != _status(existing)["revision"]:
                raise BoardError("smtp_conflict", "SMTP 配置已变更，请重新载入后保存。", 409)
            data = {"revision": secrets.token_hex(16)}
            if clearing:
                data["disabled"] = True
            else:
                data.update(fields(body))
                password = body.get("password")
                if "password" not in body and existing and all(
                    data[k] == existing.get(k) for k in ("host", "security", "port", "user")
                ):
                    password = existing.get("password")
                if not valid_password(password):
                    raise ReminderError("首次设置或更换连接信息时，请输入有效的 SMTP 密码或授权码")
                data["password"] = password
            with connect(db_path, write=True) as c:
                if plan_busy(c):
                    raise BoardError("smtp_busy", "有邮件正在提交，请稍后再更改 SMTP。", 409)
                pause_all(c, "smtp_changed")
                if installed(c):
                    if c.execute(
                        "SELECT 1 FROM mail_outbox WHERE project_id=1 AND status='sending' AND lease_until>?",
                        (stamp(),)
                    ).fetchone():
                        raise BoardError("smtp_busy", "有邮件正在提交，请稍后再更改 SMTP。", 409)
                    pause(c, 1, "smtp_changed")
                # Rotation also changes transport identity. If the DB commit fails after replacement,
                # the old approval still cannot authorize a delivery via the new relay.
                _replace(path, data)
            return _status(data)
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, ReminderError):
            raise
        raise BoardError("smtp_unavailable", "无法安全保存 SMTP 配置，请检查本机私有目录。", 503) from None


class DeliveryError(Exception):
    """A fixed, non-sensitive error category. Never include upstream error text."""

    def __init__(self, category, reason):
        super().__init__(reason)
        self.category, self.reason = category, reason


class Cancelled(Exception):
    """Policy or candidates changed before the SMTP DATA stage."""


def attach_report(message, filename, artifact):
    message.add_attachment(artifact, maintype="text", subtype="html", filename=filename,
                           cte="base64", params={"charset": "utf-8"})


class SmtpTransport:
    def __init__(self):
        try:
            data = local_config()
            if data is not None and data.get("disabled"):
                raise ReminderError("本机 SMTP 已停用")
            values = _environment() if data is None else data
        except (BoardError, OSError, RuntimeError, ValueError) as exc:
            if isinstance(exc, ReminderError):
                raise
            raise ReminderError("无法读取本机 SMTP 配置") from None
        for key in FIELDS:
            setattr(self, key, values[key])
        self._local_revision = data["revision"] if data is not None else None
        legacy = [self.host, self.port, self.security, self.user, self.sender]
        self.identity = digest(legacy if data is None else [*legacy, self._local_revision])

    def _current(self):
        try:
            data = local_config()
            if self._local_revision is None:
                if data is None:
                    values = _environment()
                    if digest([values[k] for k in ("host", "port", "security", "user", "sender")]) == self.identity:
                        return None
            elif data and not data.get("disabled") and digest([
                *(data[k] for k in ("host", "port", "security", "user", "sender")), data["revision"]
            ]) == self.identity:
                return data
        except (BoardError, OSError, RuntimeError, ValueError):
            pass
        raise DeliveryError("fatal", "review_required")

    def deliver(self, address, message_id, prepare, *, cc=()):
        """Deliver an automatic reminder only with the independent worker enabled."""
        def worker_authorization():
            if os.environ.get("TM_BOARD_MAIL_SEND") != "1":
                raise DeliveryError("fatal", "disabled")

        return self._deliver(address, message_id, prepare, cc, worker_authorization)

    def deliver_weekly(self, address, message_id, prepare, *, cc=(), authorize):
        """Send one manually authorized weekly report, never a queued reminder."""
        if not callable(authorize):
            raise DeliveryError("fatal", "disabled")
        return self._deliver(address, message_id, prepare, cc, authorize)

    def _deliver(self, address, message_id, prepare, cc, authorize):
        authorize()
        to = [addr(address)] if isinstance(address, str) else [addr(a) for a in address]
        copies = [addr(a) for a in cc]
        if not to:
            raise DeliveryError("fatal", "envelope")
        smtp, submitting = None, False
        try:
            try:
                current = self._current()
                password = (current["password"] if current else
                            private_file(os.getenv("TM_SMTP_PASSWORD_FILE")).rstrip("\n\r"))
                if not password:
                    raise ReminderError("SMTP 密码为空")
            except (ReminderError, OSError, UnicodeError):
                raise DeliveryError("fatal", "credentials") from None
            ctx = ssl.create_default_context()
            if self.security == "ssl":
                smtp = smtplib.SMTP_SSL(self.host, self.port, timeout=15, context=ctx)
            else:
                smtp = smtplib.SMTP(self.host, self.port, timeout=15)
                smtp.ehlo()
                smtp.starttls(context=ctx)
            smtp.ehlo()
            smtp.login(self.user, password)
            for method, argument in [(smtp.mail, self.sender), *((smtp.rcpt, a) for a in to + copies)]:
                code, _ = method(argument)
                if not 200 <= code < 300:
                    raise DeliveryError("retry" if 400 <= code < 500 else "permanent", "envelope")
            summary = prepare()
            msg = EmailMessage(policy=SMTP)
            msg["To"], msg["From"] = ", ".join(to), self.sender
            if copies:
                msg["Cc"] = ", ".join(copies)
            msg["Message-ID"], msg["Subject"] = message_id, summary["subject"]
            msg["Date"] = format_datetime(datetime.now(UTC))
            msg.set_content(summary["body"], charset="utf-8", cte="base64")
            if "attachment" in summary:
                attach_report(msg, summary["filename"], summary["attachment"])
            raw = msg.as_bytes()
            self._current()
            authorize()
            submitting = True
            code, _ = smtp.data(raw)
            if not 200 <= code < 300:
                if not 400 <= code < 600:
                    raise DeliveryError("unknown", "data_reply")
                raise DeliveryError("retry" if code < 500 else "permanent", "data_refused")
        except (smtplib.SMTPException, OSError) as exc:
            if submitting and not (
                isinstance(exc, smtplib.SMTPResponseException) and 400 <= exc.smtp_code < 600
            ):
                raise DeliveryError("unknown", "data_connection") from None
            if isinstance(exc, (smtplib.SMTPAuthenticationError, smtplib.SMTPNotSupportedError)):
                raise DeliveryError("fatal", "auth_or_tls") from None
            if isinstance(exc, ssl.SSLError):
                raise DeliveryError(
                    "fatal", "certificate" if isinstance(exc, ssl.SSLCertVerificationError) else "tls"
                ) from None
            if isinstance(exc, smtplib.SMTPResponseException):
                raise DeliveryError(
                    "retry" if 400 <= exc.smtp_code < 500 else "permanent", "smtp_refused"
                ) from None
            raise DeliveryError("retry", "connection") from None
        finally:
            if smtp is not None:
                try:
                    smtp.close()
                except OSError:
                    pass  # The final 2xx DATA reply, not connection teardown, indicates acceptance.

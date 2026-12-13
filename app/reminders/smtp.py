"""A single-envelope SMTP transport. Only approved sender settings are available here."""

from __future__ import annotations

import os
import re
import smtplib
import ssl
import stat
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path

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


class DeliveryError(Exception):
    """A fixed, non-sensitive error category. Never include upstream error text."""

    def __init__(self, category, reason):
        super().__init__(reason)
        self.category, self.reason = category, reason


class Cancelled(Exception):
    """Policy or candidates changed before the SMTP DATA stage."""


class SmtpTransport:
    def __init__(self):
        self.host = os.environ.get("TM_SMTP_HOST", "")
        self.security = os.environ.get("TM_SMTP_SECURITY", "ssl")
        self.user = os.environ.get("TM_SMTP_USER", "")
        port = os.environ.get("TM_SMTP_PORT", "465" if self.security == "ssl" else "587")
        if (
            not re.fullmatch(r"[a-zA-Z0-9.-]+", self.host)
            or self.security not in ("ssl", "starttls")
            or not port.isdecimal()
            or len(port) > 5
            or not 1 <= int(port) <= 65535
            or not self.user
            or "\n" in self.user
            or "\r" in self.user
        ):
            raise ReminderError("请检查 SMTP 主机、TLS 模式、端口和用户名")
        self.port = int(port)
        self.sender = addr(os.getenv("TM_SMTP_FROM"))
        self.identity = digest([self.host, self.port, self.security, self.user, self.sender])

    def deliver(self, address, message_id, prepare):
        """Commit the sending lease via prepare() only after authenticated RCPT succeeds."""
        if os.environ.get("TM_BOARD_MAIL_SEND") != "1":
            raise DeliveryError("fatal", "disabled")
        address = addr(address)
        smtp, submitting = None, False
        try:
            try:
                password = private_file(os.getenv("TM_SMTP_PASSWORD_FILE")).rstrip("\n\r")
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
            for method, argument in [(smtp.mail, self.sender), (smtp.rcpt, address)]:
                code, _ = method(argument)
                if not 200 <= code < 300:
                    raise DeliveryError("retry" if 400 <= code < 500 else "permanent", "envelope")
            summary = prepare()
            msg = EmailMessage(policy=SMTP)
            msg["To"], msg["From"] = address, self.sender
            msg["Message-ID"], msg["Subject"] = message_id, summary["subject"]
            msg["Date"] = format_datetime(datetime.now(UTC))
            msg.set_content(summary["body"], charset="utf-8", cte="base64")
            raw = msg.as_bytes()
            if os.environ.get("TM_BOARD_MAIL_SEND") != "1":
                raise DeliveryError("fatal", "disabled")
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

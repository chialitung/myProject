"""SMTP transport (SSL/STARTTLS/plain local), mail config and header-safe EML builder."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import smtplib
import socket
import ssl
import threading
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Any, Callable

from app.errors import AppError
from app.platform.config import paths_for_db
from app.platform.fs.atomic import atomic_write
from app.platform.sandbox import ensure_private, resolve_checked

PASSWORD_ENV = "TM_BOARD2_SMTP_PASSWORD"
SECURITY_MODES = ("ssl", "starttls", "none")
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._:-]{0,251}[A-Za-z0-9])?$")

_FACTORY_LOCK = threading.Lock()
_MAILER_FACTORIES: dict[str, Callable] = {}


class MailSendError(Exception):
    """Classified mail failure: outcome is 'failed' (explicit refusal) or 'unknown'."""

    def __init__(self, outcome: str, message: str, *, code: str = "mail_send_error") -> None:
        super().__init__(message)
        self.outcome = "failed" if outcome == "failed" else "unknown"
        self.code = code


def _factory_key(db_path: Any) -> str:
    raw = getattr(db_path, "db_path", db_path)
    return str(Path(raw).resolve())


def set_mailer_factory(target: Any, fn: Callable | None) -> None:
    with _FACTORY_LOCK:
        key = _factory_key(target)
        if fn is None:
            _MAILER_FACTORIES.pop(key, None)
        else:
            _MAILER_FACTORIES[key] = fn


def clear_mailer_factory(target: Any) -> None:
    set_mailer_factory(target, None)


def get_mailer_factory(db_path: Any) -> Callable | None:
    with _FACTORY_LOCK:
        return _MAILER_FACTORIES.get(_factory_key(db_path))


def smtp_config_path(db_path: str | Path) -> Path:
    p = Path(db_path).resolve()
    root = p.parent.parent if p.parent.name == "db" else p.parent / "sandbox_runtime"
    return root / "config" / "smtp.json"


def ensure_no_crlf(value: str, field: str) -> str:
    if not isinstance(value, str) or "\r" in value or "\n" in value or "\x00" in value:
        raise AppError(
            "validation_error",
            f"{field} 不允许包含换行或控制字符",
            422,
            {"field": field},
        )
    return value


def validate_email_address(value: Any, field: str = "recipient") -> str:
    if not isinstance(value, str):
        raise AppError("validation_error", f"{field} 邮箱格式无效", 422, {"field": field})
    text = value.strip()
    ensure_no_crlf(text, field)
    if len(text) > 254 or not _EMAIL_RE.fullmatch(text):
        raise AppError("validation_error", f"{field} 邮箱格式无效", 422, {"field": field})
    return text.lower()


def normalize_recipients(value: Any, field: str = "recipients") -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,，;；\s]+", value)
        raw = [p for p in parts if p]
    elif isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        raise AppError("validation_error", f"{field} 须为邮箱列表", 422, {"field": field})
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        addr = validate_email_address(item, field)
        if addr not in seen:
            seen.add(addr)
            out.append(addr)
    return sorted(out)


def validate_smtp_fields(cfg: dict) -> dict:
    host = cfg.get("host", "")
    if not isinstance(host, str) or len(host) > 253 or ("\r" in host or "\n" in host):
        raise AppError("validation_error", "SMTP 主机格式无效", 422, {"field": "host"})
    host = host.strip()
    if host and not _HOST_RE.fullmatch(host):
        raise AppError("validation_error", "SMTP 主机格式无效", 422, {"field": "host"})
    port = cfg.get("port", 465)
    if type(port) is not int or not 1 <= port <= 65535:
        raise AppError("validation_error", "SMTP 端口须为 1-65535 整数", 422, {"field": "port"})
    security = cfg.get("security", "ssl")
    if security not in SECURITY_MODES:
        raise AppError("validation_error", "SMTP 加密方式须为 ssl、starttls 或 none", 422, {"field": "security"})
    user = ensure_no_crlf(cfg.get("user", "") or "", "user").strip()
    from_addr = ensure_no_crlf(cfg.get("from_addr", "") or "", "from_addr").strip()
    if from_addr:
        from_addr = validate_email_address(from_addr, "from_addr")
    return {
        "host": host,
        "port": port,
        "security": security,
        "user": user,
        "from_addr": from_addr,
    }


def load_smtp_config(db_path: str | Path) -> dict:
    path = smtp_config_path(db_path)
    data: dict = {}
    try:
        resolved = resolve_checked(path)
        if resolved.is_file() and not resolved.is_symlink() and resolved.stat().st_size <= 65536:
            with open(resolved, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
    except (OSError, ValueError, AppError):
        data = {}
    cfg = {
        "host": os.environ.get("TM_BOARD2_SMTP_HOST", data.get("host", "")) or "",
        "port": int(os.environ.get("TM_BOARD2_SMTP_PORT", data.get("port", 465)) or 465),
        "security": os.environ.get("TM_BOARD2_SMTP_SECURITY", data.get("security", "ssl")) or "ssl",
        "user": os.environ.get("TM_BOARD2_SMTP_USER", data.get("user", "")) or "",
        "from_addr": os.environ.get("TM_BOARD2_SMTP_FROM", data.get("from_addr", "")) or "",
        "authorized_recipients": normalize_recipients(data.get("authorized_recipients", [])),
        "password": "",
    }
    try:
        cfg = {**cfg, **validate_smtp_fields(cfg)}
    except AppError:
        pass
    env_pw = os.environ.get(PASSWORD_ENV, "")
    file_pw = data.get("password", "")
    cfg["password"] = env_pw if env_pw else (file_pw if isinstance(file_pw, str) else "")
    return cfg


def save_smtp_file(db_path: str | Path, cfg: dict, *, password: str | None = None, clear_password: bool = False) -> dict:
    fields = validate_smtp_fields(cfg)
    payload: dict[str, Any] = {
        **fields,
        "authorized_recipients": normalize_recipients(cfg.get("authorized_recipients", [])),
    }
    raw_file = load_smtp_config_raw_file(db_path)
    if clear_password:
        pass
    elif password:
        ensure_no_crlf(password, "password")
        payload["password"] = password
    elif isinstance(raw_file.get("password"), str) and raw_file.get("password"):
        payload["password"] = raw_file["password"]

    paths = paths_for_db(db_path)
    target = paths.config_dir / "smtp.json"
    atomic_write(
        target,
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2),
        root=paths.root,
        private=True,
        mode=0o600,
    )
    ensure_private(target, is_dir=False)
    return load_smtp_config(db_path)


def load_smtp_config_raw_file(db_path: str | Path) -> dict:
    path = smtp_config_path(db_path)
    try:
        with open(resolve_checked(path), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, AppError):
        return {}


def public_smtp_view(cfg: dict) -> dict:
    return {
        "host": cfg.get("host", ""),
        "port": int(cfg.get("port", 465)),
        "security": cfg.get("security", "ssl"),
        "user": cfg.get("user", ""),
        "from_addr": cfg.get("from_addr", ""),
        "has_password": bool(cfg.get("password")),
        "authorized_recipients": list(cfg.get("authorized_recipients", [])),
    }


def smtp_policy_dict(cfg: dict) -> dict:
    return {
        "host": str(cfg.get("host", "")).strip().lower(),
        "port": int(cfg.get("port", 465)),
        "security": str(cfg.get("security", "ssl")).strip().lower(),
        "user": str(cfg.get("user", "")).strip(),
        "from_addr": str(cfg.get("from_addr", "") or cfg.get("user", "")).strip().lower(),
    }


def smtp_policy_hash(cfg: dict) -> str:
    body = json.dumps(smtp_policy_dict(cfg), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def recipients_hash(recipients: list[str]) -> str:
    normalized = sorted({str(r).strip().lower() for r in recipients if str(r).strip()})
    body = json.dumps(normalized, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def build_email_message(
    *,
    from_addr: str,
    to: list[str],
    subject: str,
    text_body: str,
    html_bytes: bytes | None = None,
    cc: list[str] | None = None,
) -> EmailMessage:
    clean_from = validate_email_address(from_addr, "from_addr")
    clean_to = [validate_email_address(addr, "to") for addr in to]
    if not clean_to:
        raise AppError("validation_error", "收件人不能为空", 422, {"field": "to"})
    clean_cc = [validate_email_address(addr, "cc") for addr in (cc or [])]
    clean_subject = ensure_no_crlf(subject, "subject")
    if not isinstance(text_body, str):
        raise AppError("validation_error", "邮件正文格式无效", 422)

    msg = EmailMessage(policy=SMTP_POLICY)
    msg["From"] = clean_from
    msg["To"] = ", ".join(clean_to)
    if clean_cc:
        msg["Cc"] = ", ".join(clean_cc)
    msg["Subject"] = clean_subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain="tm-board2.local")
    msg.set_content(text_body)
    if html_bytes is not None:
        msg.add_attachment(html_bytes, maintype="text", subtype="html", filename="report.html")
    return msg


def build_eml_bytes(**kwargs: Any) -> bytes:
    msg = build_email_message(**kwargs)
    return msg.as_bytes(policy=SMTP_POLICY)


def classify_smtp_error(exc: BaseException) -> str:
    """Map transport errors to 'failed' (explicit server refusal) or 'unknown' (unconfirmed)."""
    if isinstance(exc, MailSendError):
        return exc.outcome
    if isinstance(exc, smtplib.SMTPDataError):
        return "unknown"
    if isinstance(
        exc,
        (smtplib.SMTPAuthenticationError, smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused),
    ):
        return "failed"
    if isinstance(exc, smtplib.SMTPResponseException):
        code = int(exc.smtp_code or 0)
        return "failed" if 400 <= code < 600 else "unknown"
    if isinstance(exc, (smtplib.SMTPServerDisconnected, TimeoutError, socket.timeout, OSError)):
        return "unknown"
    return "unknown"


class SmtpMailer:
    """One-shot SMTP sender. Never retries on its own."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 465,
        security: str = "ssl",
        user: str = "",
        password: str | None = None,
        from_addr: str = "",
        timeout: float = 10.0,
        smtp_factory: Callable | None = None,
    ) -> None:
        fields = validate_smtp_fields(
            {"host": host, "port": port, "security": security, "user": user, "from_addr": from_addr}
        )
        if not fields["host"]:
            raise AppError("smtp_not_configured", "SMTP 未配置主机", 409)
        self.host = fields["host"]
        self.port = fields["port"]
        self.security = fields["security"]
        self.user = fields["user"]
        self.password = password or ""
        self.from_addr = fields["from_addr"] or fields["user"]
        self.timeout = float(timeout)
        self.smtp_factory = smtp_factory

    @classmethod
    def from_config(cls, cfg: dict, *, timeout: float = 10.0) -> SmtpMailer:
        return cls(
            host=cfg.get("host", ""),
            port=int(cfg.get("port", 465)),
            security=cfg.get("security", "ssl"),
            user=cfg.get("user", ""),
            password=cfg.get("password", ""),
            from_addr=cfg.get("from_addr", "") or cfg.get("user", ""),
            timeout=timeout,
        )

    def _open_client(self):
        if self.smtp_factory is not None:
            client = self.smtp_factory(self.host, self.port, self.timeout)
        elif self.security == "ssl":
            client = smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        return client

    def send(self, message: EmailMessage, recipients: list[str] | None = None) -> dict:
        raw_to = recipients if recipients is not None else [x.strip() for x in str(message.get("To", "")).split(",")]
        to_list = [validate_email_address(r, "recipient") for r in raw_to if str(r).strip()]
        if not to_list:
            raise AppError("validation_error", "收件人不能为空", 422)
        sender = validate_email_address(self.from_addr, "from_addr")
        ensure_no_crlf(self.user, "user")
        client = None
        try:
            client = self._open_client()
            client.ehlo()
            if self.security == "starttls":
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if self.password:
                if not self.user:
                    raise AppError("validation_error", "配置了 SMTP 密码但缺少用户名", 422)
                client.login(self.user, self.password)
            refused = client.sendmail(sender, to_list, message.as_bytes(policy=SMTP_POLICY))
            if refused:
                raise MailSendError("failed", "部分收件人被 SMTP 服务器拒绝", code="smtp_recipients_refused")
            return {"ok": True, "recipients": to_list}
        except AppError:
            raise
        except Exception as exc:
            outcome = classify_smtp_error(exc)
            raise MailSendError(outcome, f"SMTP 发送失败（{type(exc).__name__}）") from exc
        finally:
            if client is not None:
                try:
                    client.quit()
                except Exception:
                    try:
                        client.close()
                    except Exception:
                        pass

    def test_connection(self) -> dict:
        client = None
        try:
            client = self._open_client()
            client.ehlo()
            if self.security == "starttls":
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if self.password and self.user:
                client.login(self.user, self.password)
            return {"ok": True}
        except Exception as exc:
            outcome = classify_smtp_error(exc)
            raise MailSendError(outcome, f"SMTP 连接测试失败（{type(exc).__name__}）") from exc
        finally:
            if client is not None:
                try:
                    client.quit()
                except Exception:
                    try:
                        client.close()
                    except Exception:
                        pass


def call_mailer(mailer: Any, message: EmailMessage, recipients: list[str]) -> dict:
    """Invoke an injected mailer (object with .send or plain callable) uniformly."""
    target = mailer.send if hasattr(mailer, "send") else mailer
    sig_params: list[inspect.Parameter] = []
    try:
        sig_params = list(inspect.signature(target).parameters.values())
    except (TypeError, ValueError):
        pass
    has_var = any(p.kind == p.VAR_POSITIONAL for p in sig_params)
    positional = [p for p in sig_params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    if has_var or len(positional) >= 2:
        result = target(message, recipients)
    else:
        result = target(message)
    if isinstance(result, dict) and result.get("ok") is False:
        raise MailSendError("failed", str(result.get("message", "邮件发送失败")))
    return result if isinstance(result, dict) else {"ok": True}


def resolve_mailer(db_path: str | Path, cfg: dict | None = None) -> tuple[Any, bool]:
    """Return (mailer_or_none, injected). Factory receives cfg or zero args."""
    factory = get_mailer_factory(db_path)
    cfg = cfg if cfg is not None else load_smtp_config(db_path)
    if factory is not None:
        try:
            params = list(inspect.signature(factory).parameters.values())
            positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
            mailer = factory(cfg) if positional else factory()
        except (TypeError, ValueError):
            mailer = factory(cfg)
        return mailer, True
    if not cfg.get("host"):
        return None, False
    return SmtpMailer.from_config(cfg), False

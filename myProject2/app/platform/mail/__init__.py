"""SMTP transport and mail configuration inside the per-DB sandbox."""

from app.platform.mail.mailer import (
    MailSendError,
    SmtpMailer,
    build_eml_bytes,
    build_email_message,
    classify_smtp_error,
    clear_mailer_factory,
    get_mailer_factory,
    load_smtp_config,
    normalize_recipients,
    public_smtp_view,
    recipients_hash,
    save_smtp_file,
    set_mailer_factory,
    smtp_policy_dict,
    smtp_policy_hash,
    validate_email_address,
)

__all__ = [
    "MailSendError",
    "SmtpMailer",
    "build_eml_bytes",
    "build_email_message",
    "classify_smtp_error",
    "clear_mailer_factory",
    "get_mailer_factory",
    "load_smtp_config",
    "normalize_recipients",
    "public_smtp_view",
    "recipients_hash",
    "save_smtp_file",
    "set_mailer_factory",
    "smtp_policy_dict",
    "smtp_policy_hash",
    "validate_email_address",
]

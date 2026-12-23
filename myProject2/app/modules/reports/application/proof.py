"""HMAC-SHA256 proof and send_proof tokens with sandboxed proof-secret."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from app.errors import AppError
from app.platform.config import paths_for_db
from app.platform.sandbox import ensure_private, ensure_writable

PROOF_TTL_SECONDS = 15 * 60
PROOF_KINDS = ("eml", "send")


def proof_secret_path(db_path: str | Path) -> Path:
    p = Path(db_path).resolve()
    root = p.parent.parent if p.parent.name == "db" else p.parent / "sandbox_runtime"
    return root / "config" / "proof-secret"


def load_proof_secret(db_path: str | Path) -> bytes:
    paths = paths_for_db(db_path)
    target = ensure_writable(proof_secret_path(db_path), paths.root)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        fd = None
    if fd is not None:
        try:
            key = secrets.token_bytes(32)
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
                fh.flush()
                os.fsync(fh.fileno())
            fd = None
        finally:
            if fd is not None:
                os.close(fd)
        ensure_private(target, is_dir=False)
    ensure_private(target, is_dir=False)
    with open(target, "rb") as fh:
        key = fh.read()
    if len(key) != 32:
        raise AppError("proof_secret_invalid", "proof 密钥文件损坏", 500)
    return key


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(part: str) -> bytes:
    pad = "=" * (-len(part) % 4)
    return base64.urlsafe_b64decode((part + pad).encode("ascii"))


def issue_proof(
    db_path: str | Path,
    *,
    kind: str,
    run_id: str,
    report_version: int,
    artifact_sha: str,
    smtp_policy_hash: str | None = None,
    recipients_hash: str | None = None,
    now: int | None = None,
    ttl_seconds: int = PROOF_TTL_SECONDS,
) -> tuple[str, int]:
    if kind not in PROOF_KINDS:
        raise AppError("validation_error", "proof kind 须为 eml 或 send", 422, {"field": "kind"})
    now_sec = int(time.time()) if now is None else int(now)
    exp = now_sec + int(ttl_seconds)
    payload: dict = {
        "kind": kind,
        "run_id": str(run_id),
        "report_version": int(report_version),
        "artifact_sha": str(artifact_sha),
        "exp": exp,
    }
    if kind == "send":
        payload["smtp_policy_hash"] = str(smtp_policy_hash or "")
        payload["recipients_hash"] = str(recipients_hash or "")
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload_part = _b64e(body).encode("ascii")
    sig = hmac.new(load_proof_secret(db_path), payload_part, hashlib.sha256).digest()
    return f"{payload_part.decode('ascii')}.{_b64e(sig)}", exp


def verify_proof(
    db_path: str | Path,
    token: str,
    *,
    kind: str,
    run_id: str,
    report_version: int,
    artifact_sha: str,
    smtp_policy_hash: str | None = None,
    recipients_hash: str | None = None,
    now: int | None = None,
) -> dict:
    invalid = AppError("invalid_proof", "proof 格式无效或签名不匹配", 403)
    if not isinstance(token, str) or len(token) > 8192 or token.count(".") != 1:
        raise invalid
    p_part, sig_part = token.split(".")
    if not p_part or not sig_part:
        raise invalid
    try:
        body_bytes = _b64d(p_part)
        sig = _b64d(sig_part)
        payload = json.loads(body_bytes.decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise invalid from None
    if not isinstance(payload, dict) or not isinstance(payload.get("exp"), (int, float)):
        raise invalid
    expected_sig = hmac.new(load_proof_secret(db_path), p_part.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected_sig):
        raise invalid

    now_sec = int(time.time()) if now is None else int(now)
    if float(payload["exp"]) < now_sec:
        raise AppError("proof_expired", "proof 已过期，请重新获取核对令牌", 403)

    scope_mismatch = (
        payload.get("kind") != kind
        or payload.get("run_id") != str(run_id)
        or payload.get("report_version") != int(report_version)
        or payload.get("artifact_sha") != str(artifact_sha)
    )
    if kind == "send":
        if payload.get("smtp_policy_hash") != str(smtp_policy_hash or ""):
            scope_mismatch = True
        if payload.get("recipients_hash") != str(recipients_hash or ""):
            scope_mismatch = True
    if scope_mismatch:
        raise AppError("proof_scope_mismatch", "proof 绑定的报告版本、产物、SMTP 配置或收件人范围已变化", 409)
    return payload

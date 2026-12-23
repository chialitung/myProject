"""Unit tests for HMAC proof / send_proof signing and verification."""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import hmac
import json
import os
import stat

import pytest

from app.errors import AppError
from app.modules.reports.application.proof import (
    issue_proof,
    load_proof_secret,
    proof_secret_path,
    verify_proof,
)
from app.platform.mail.mailer import (
    load_smtp_config,
    public_smtp_view,
    recipients_hash,
    save_smtp_file,
    smtp_policy_hash,
)


def _err_code(fn, *args, **kwargs) -> tuple[int, str]:
    with pytest.raises(AppError) as ei:
        fn(*args, **kwargs)
    return ei.value.http_status, ei.value.code


def test_secret_created_once_stable_and_private(db_path):
    p = proof_secret_path(db_path)
    assert not p.exists()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        keys = list(pool.map(lambda _: load_proof_secret(db_path), range(16)))
    assert all(k == keys[0] and len(k) == 32 for k in keys)
    assert load_proof_secret(db_path) == keys[0]
    mode = stat.S_IMODE(os.lstat(p).st_mode)
    from app.platform.sandbox import posix_permissions_effective

    if posix_permissions_effective(p):
        assert mode == 0o600
    assert stat.S_IMODE(os.lstat(p.parent).st_mode) in (0o700, 0o755, 0o777, 0o770)


def test_token_format_and_roundtrip(db_path):
    token, exp = issue_proof(
        db_path,
        kind="eml",
        run_id="r1",
        report_version=3,
        artifact_sha="a" * 64,
        now=1_000_000,
    )
    assert exp == 1_000_000 + 900
    parts = token.split(".")
    assert len(parts) == 2 and "=" not in token
    payload = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
    assert payload == {
        "kind": "eml",
        "run_id": "r1",
        "report_version": 3,
        "artifact_sha": "a" * 64,
        "exp": exp,
    }
    got = verify_proof(
        db_path,
        token,
        kind="eml",
        run_id="r1",
        report_version=3,
        artifact_sha="a" * 64,
        now=1_000_100,
    )
    assert got["report_version"] == 3


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "abc",
        "a.b.c",
        "!!!.???",
        None,
        123,
    ],
)
def test_invalid_proof_format_rejected(db_path, bad):
    assert _err_code(
        verify_proof,
        db_path,
        bad,
        kind="eml",
        run_id="r1",
        report_version=1,
        artifact_sha="x",
        now=100,
    ) == (403, "invalid_proof")


def test_tampered_payload_or_signature_rejected(db_path):
    token, _ = issue_proof(
        db_path, kind="eml", run_id="r1", report_version=1, artifact_sha="abc", now=100
    )
    p, s = token.split(".")
    flipped = ("A" if s[0] != "A" else "B") + s[1:]
    assert _err_code(
        verify_proof,
        db_path,
        f"{p}.{flipped}",
        kind="eml",
        run_id="r1",
        report_version=1,
        artifact_sha="abc",
        now=100,
    ) == (403, "invalid_proof")

    forged_payload = {
        "kind": "eml",
        "run_id": "r2",
        "report_version": 1,
        "artifact_sha": "abc",
        "exp": 10000,
    }
    forged_p = base64.urlsafe_b64encode(
        json.dumps(forged_payload, separators=(",", ":"), sort_keys=True).encode()
    ).rstrip(b"=").decode()
    assert _err_code(
        verify_proof,
        db_path,
        f"{forged_p}.{s}",
        kind="eml",
        run_id="r1",
        report_version=1,
        artifact_sha="abc",
        now=100,
    ) == (403, "invalid_proof")


def test_proof_expiry_boundary(db_path):
    token, exp = issue_proof(
        db_path, kind="eml", run_id="r1", report_version=1, artifact_sha="abc", now=500, ttl_seconds=900
    )
    assert exp == 1400
    # exp == now is not yet exp < now
    verify_proof(
        db_path, token, kind="eml", run_id="r1", report_version=1, artifact_sha="abc", now=exp
    )
    assert _err_code(
        verify_proof,
        db_path,
        token,
        kind="eml",
        run_id="r1",
        report_version=1,
        artifact_sha="abc",
        now=exp + 1,
    ) == (403, "proof_expired")


@pytest.mark.parametrize(
    "overrides",
    [
        {"run_id": "other-run"},
        {"report_version": 2},
        {"artifact_sha": "b" * 64},
        {"kind": "send"},
    ],
)
def test_proof_binding_mismatch_is_409(db_path, overrides):
    token, _ = issue_proof(
        db_path, kind="eml", run_id="r1", report_version=1, artifact_sha="a" * 64, now=100
    )
    params = dict(kind="eml", run_id="r1", report_version=1, artifact_sha="a" * 64, now=101)
    params.update(overrides)
    assert _err_code(verify_proof, db_path, token, **params) == (409, "proof_scope_mismatch")


def test_send_proof_smtp_and_recipient_binding(db_path):
    cfg = {
        "host": "smtp.example.com",
        "port": 465,
        "security": "ssl",
        "user": "u@example.com",
        "from_addr": "u@example.com",
        "password": "pw-1",
        "authorized_recipients": ["a@example.com", "b@example.com"],
    }
    ph = smtp_policy_hash(cfg)
    rh = recipients_hash(cfg["authorized_recipients"])
    token, _ = issue_proof(
        db_path,
        kind="send",
        run_id="r1",
        report_version=2,
        artifact_sha="c" * 64,
        smtp_policy_hash=ph,
        recipients_hash=rh,
        now=1000,
    )
    base = dict(
        kind="send",
        run_id="r1",
        report_version=2,
        artifact_sha="c" * 64,
        smtp_policy_hash=ph,
        recipients_hash=rh,
        now=1001,
    )
    verify_proof(db_path, token, **base)
    assert _err_code(
        verify_proof, db_path, token, **{**base, "smtp_policy_hash": smtp_policy_hash({**cfg, "host": "other.example.com"})}
    ) == (409, "proof_scope_mismatch")
    assert _err_code(
        verify_proof, db_path, token, **{**base, "recipients_hash": recipients_hash(["b@example.com"])}
    ) == (409, "proof_scope_mismatch")


def test_smtp_policy_hash_excludes_password_and_recipients_hash_sorted(db_path, monkeypatch):
    monkeypatch.delenv("TM_BOARD2_SMTP_PASSWORD", raising=False)
    cfg = {
        "host": "smtp.example.com",
        "port": 465,
        "security": "ssl",
        "user": "u",
        "from_addr": "from@example.com",
        "authorized_recipients": ["B@example.com", "a@example.com"],
        "password": "super-secret-password-123",
    }
    save_smtp_file(db_path, cfg, password=cfg["password"])
    loaded = load_smtp_config(db_path)
    assert loaded["password"] == "super-secret-password-123"
    assert smtp_policy_hash(loaded) == smtp_policy_hash({**loaded, "password": "other-pw"})
    assert smtp_policy_hash(loaded) != smtp_policy_hash({**loaded, "port": 587})
    assert recipients_hash(["A@example.com", "b@example.com"]) == recipients_hash(
        ["b@example.com", "a@example.com"]
    )

    view = public_smtp_view(loaded)
    assert "password" not in view
    assert view["has_password"] is True
    from app.platform.mail.mailer import smtp_config_path

    raw = open(smtp_config_path(db_path), "rb").read()
    assert b"super-secret-password-123" in raw
    load_proof_secret(db_path)
    expected_sig = hmac.new(load_proof_secret(db_path), b"abc", hashlib.sha256).digest()
    assert len(expected_sig) == 32

"""Mail security matrix: proof/send_proof, EML, atomic send status, SMTP transport."""

from __future__ import annotations

import concurrent.futures
import email
import json
import smtplib
import sqlite3
import time
from email import policy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.diagnostics import router as diagnostics_router
from app.api.reminders import router as reminders_router
from app.api.reports import router as reports_router
from app.api.settings_smtp import router as settings_smtp_router
from app.errors import AppError
from app.modules.reports.application.proof import issue_proof
from app.platform.config import paths_for_db
from app.platform.mail.mailer import (
    MailSendError,
    SmtpMailer,
    build_email_message,
    clear_mailer_factory,
    load_smtp_config,
    recipients_hash,
    set_mailer_factory,
    smtp_config_path,
    smtp_policy_hash,
)
from tests.integration.mail_stub import SmtpStub
from tests.router_test_utils import build_test_app

REPORT_DATE = "2026-12-22"


@pytest.fixture
def app_instance(db_path: Path):
    return build_test_app(
        db_path,
        [reports_router, reminders_router, settings_smtp_router, diagnostics_router],
        start_background=False,
        enable_jobs=False,
    )


@pytest.fixture
def client(app_instance):
    with TestClient(app_instance) as c:
        yield c
    clear_mailer_factory(app_instance.state.ctx.db_path)


@pytest.fixture
def h(client) -> dict[str, str]:
    token = client.get("/api/v2/session").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


def put_smtp(client, h, stub: SmtpStub | None = None, **overrides) -> dict:
    body = {
        "host": stub.host if stub else "127.0.0.1",
        "port": stub.port if stub else 25,
        "security": "none",
        "user": "user",
        "from_addr": "from@example.com",
        "password": "secret",
        "authorized_recipients": ["a@example.com", "b@example.com"],
    }
    body.update(overrides)
    resp = client.put("/api/v2/settings/smtp", json=body, headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def make_finalized(client, h, recipients=None) -> tuple[str, dict, int]:
    r = client.post(
        "/api/v2/reports/runs",
        json={"report_date": REPORT_DATE},
        headers={**h, "Idempotency-Key": f"mk-{time.time_ns()}"},
    )
    assert r.status_code == 201, r.text
    run_id = r.json()["data"]["id"]
    f = client.post(f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-1"'})
    assert f.status_code == 200, f.text
    data = f.json()["data"]
    artifact = data["artifact"]
    if recipients is not None:
        artifact["recipients_override"] = recipients
    return run_id, artifact, int(data["revision"])


def get_send_proof(client, h, run_id: str, artifact_id: str, recipients=None) -> str:
    body = {"artifact_id": artifact_id, "kind": "send"}
    if recipients is not None:
        body["recipients"] = recipients
    r = client.post(f"/api/v2/reports/runs/{run_id}/proof", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["data"]["proof"]


class FakeMailer:
    def __init__(self, mode: str | None = None, delay: float = 0.0):
        self.mode = mode
        self.delay = delay
        self.calls: list = []

    def send(self, message, recipients=None):
        if self.delay:
            time.sleep(self.delay)
        self.calls.append((message, list(recipients or [])))
        if self.mode == "timeout":
            raise TimeoutError("socket timed out")
        if self.mode == "disconnect":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        if self.mode == "data_err":
            raise smtplib.SMTPDataError(451, b"Requested action aborted")
        if self.mode == "refused":
            raise smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"Mailbox not found")})
        return {"ok": True}


def set_db_send_status(db_path: Path, artifact_id: str, status: str) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE report_artifacts SET send_status = ? WHERE id = ?", (status, artifact_id))
        conn.commit()
    finally:
        conn.close()


def get_db_send_status(db_path: Path, artifact_id: str) -> str:
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute("SELECT send_status FROM report_artifacts WHERE id = ?", (artifact_id,)).fetchone()[0]
    finally:
        conn.close()


def test_smtpmailer_real_esmtp_success_auth_and_disconnect():
    with SmtpStub() as stub:
        msg = build_email_message(
            from_addr="from@example.com",
            to=["a@example.com"],
            subject="测试周报",
            text_body="正文",
            html_bytes=b"<html><body>ok</body></html>",
        )
        ok_mailer = SmtpMailer(
            host=stub.host, port=stub.port, security="none", user="user", password="secret", from_addr="from@example.com"
        )
        res = ok_mailer.send(msg, ["a@example.com"])
        assert res["ok"] is True
        assert len(stub.messages) == 1
        assert stub.last_auth == ("user", "secret")

        bad_mailer = SmtpMailer(
            host=stub.host, port=stub.port, security="none", user="user", password="wrong", from_addr="from@example.com"
        )
        with pytest.raises(MailSendError) as ei:
            bad_mailer.send(msg, ["a@example.com"])
        assert ei.value.outcome == "failed"
        assert stub.auth_failures >= 1
        assert len(stub.messages) == 1

    with SmtpStub() as stub:
        stub.drop_mode = "after_data"
        with pytest.raises(MailSendError) as ei:
            SmtpMailer(
                host=stub.host, port=stub.port, security="none", user="user", password="secret", from_addr="from@example.com"
            ).send(msg, ["a@example.com"])
        assert ei.value.outcome == "unknown"
        assert len(stub.dropped_bodies) == 1
        assert len(stub.messages) == 0

    with SmtpStub() as stub:
        stub.reject_data_554 = True
        with pytest.raises(MailSendError) as ei:
            SmtpMailer(
                host=stub.host, port=stub.port, security="none", user="user", password="secret", from_addr="from@example.com"
            ).send(msg, ["a@example.com"])
        assert ei.value.outcome == "unknown"

    with SmtpStub() as stub:
        stub.reject_rcpt = True
        with pytest.raises(MailSendError) as ei:
            SmtpMailer(
                host=stub.host, port=stub.port, security="none", user="user", password="secret", from_addr="from@example.com"
            ).send(msg, ["a@example.com"])
        assert ei.value.outcome == "failed"


def test_eml_confirm_proof_expiry_and_valid_content(client, h, db_path):
    put_smtp(client, h)
    run_id, artifact, run_rev = make_finalized(client, h)
    aid = artifact["id"]

    r_true = client.post(f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": True, "proof": "x"}, headers=h)
    assert r_true.status_code == 422
    assert r_true.json()["error"]["code"] == "use_send_endpoint"
    r_missing = client.post(f"/api/v2/reports/artifacts/{aid}/eml", json={"proof": "x"}, headers=h)
    assert r_missing.status_code == 422

    bad_sig = client.post(
        f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": False, "proof": "abc.def"}, headers=h
    )
    assert bad_sig.status_code == 403 and bad_sig.json()["error"]["code"] == "invalid_proof"

    expired, _ = issue_proof(
        db_path,
        kind="eml",
        run_id=run_id,
        report_version=run_rev,
        artifact_sha=artifact["artifact_sha"],
        now=int(time.time()) - 901,
    )
    r_exp = client.post(
        f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": False, "proof": expired}, headers=h
    )
    assert r_exp.status_code == 403 and r_exp.json()["error"]["code"] == "proof_expired"

    p_resp = client.post(
        f"/api/v2/reports/runs/{run_id}/proof", json={"artifact_id": aid, "kind": "eml"}, headers=h
    )
    proof = p_resp.json()["data"]["proof"]
    csrf_fail = client.post(f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": False, "proof": proof})
    assert csrf_fail.status_code == 403 and csrf_fail.json()["error"]["code"] == "csrf_failed"

    ok = client.post(
        f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": False, "proof": proof}, headers=h
    )
    assert ok.status_code == 200, ok.text
    assert ok.headers["content-type"].startswith("message/rfc822")
    parsed = email.message_from_bytes(ok.content, policy=policy.default)
    assert parsed["From"] == "from@example.com"
    assert "a@example.com" in str(parsed["To"])
    html_payloads = [part.get_payload(decode=True) for part in parsed.walk() if part.get_content_subtype() == "html"]
    assert html_payloads and b"default-src 'none'" in html_payloads[0]


def test_tampered_artifact_byte_rejected_for_eml_and_download(client, h, db_path):
    put_smtp(client, h)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = client.post(
        f"/api/v2/reports/runs/{run_id}/proof", json={"artifact_id": aid, "kind": "eml"}, headers=h
    ).json()["data"]["proof"]

    p = Path(artifact["file_path"])
    p.write_bytes(p.read_bytes() + b"\n<!-- one byte tampered -->")

    r1 = client.post(f"/api/v2/reports/artifacts/{aid}/eml", json={"confirm_send": False, "proof": proof}, headers=h)
    assert r1.status_code == 409 and r1.json()["error"]["code"] == "artifact_hash_mismatch"
    r2 = client.get(f"/api/v2/reports/artifacts/{aid}/download")
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "artifact_hash_mismatch"


def test_send_confirm_proof_kind_expiry_matrix(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer()
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, run_rev = make_finalized(client, h)
    aid = artifact["id"]

    for body in ({"confirm_send": False, "send_proof": "x"}, {"confirm_send": True, "send_proof": "x"}):
        if body["confirm_send"] is True:
            continue
        resp = client.post(f"/api/v2/reports/artifacts/{aid}/send", json=body, headers=h)
        assert resp.status_code == 422
    assert fake.calls == []

    eml_proof, _ = issue_proof(
        db_path,
        kind="eml",
        run_id=run_id,
        report_version=run_rev,
        artifact_sha=artifact["artifact_sha"],
    )
    wrong_kind = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": eml_proof},
        headers=h,
    )
    assert wrong_kind.status_code == 409 and wrong_kind.json()["error"]["code"] == "proof_scope_mismatch"

    expired, _ = issue_proof(
        db_path,
        kind="send",
        run_id=run_id,
        report_version=run_rev,
        artifact_sha=artifact["artifact_sha"],
        smtp_policy_hash=smtp_policy_hash(load_smtp_config(db_path)),
        recipients_hash=recipients_hash(["a@example.com"]),
        now=int(time.time()) - 901,
    )
    r_exp = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": expired, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r_exp.status_code == 403 and r_exp.json()["error"]["code"] == "proof_expired"

    real = get_send_proof(client, h, run_id, aid, ["a@example.com"])
    p, s = real.split(".")
    forged = f"{p}.{'A' if s[0] != 'A' else 'B'}{s[1:]}"
    r_bad = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": forged, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r_bad.status_code == 403 and r_bad.json()["error"]["code"] == "invalid_proof"
    assert fake.calls == []


def test_recipient_change_and_unauthorized_and_smtp_change_rejected(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer()
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]

    proof_a = get_send_proof(client, h, run_id, aid, ["a@example.com"])
    changed_rcpt = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof_a, "recipients": ["b@example.com"]},
        headers=h,
    )
    assert changed_rcpt.status_code == 409 and changed_rcpt.json()["error"]["code"] == "proof_scope_mismatch"

    proof_unauth = get_send_proof(client, h, run_id, aid, ["c@evil.com"])
    unauth = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof_unauth, "recipients": ["c@evil.com"]},
        headers=h,
    )
    assert unauth.status_code == 403 and unauth.json()["error"]["code"] == "recipient_not_authorized"

    # Change SMTP host: old send_proof bound to previous smtp_policy_hash must fail.
    proof_old_smtp = get_send_proof(client, h, run_id, aid, ["a@example.com"])
    put_smtp(client, h, host="127.0.0.2")
    old_smtp = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof_old_smtp, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert old_smtp.status_code == 409 and old_smtp.json()["error"]["code"] == "proof_scope_mismatch"

    assert fake.calls == []
    assert get_db_send_status(db_path, aid) == "not_sent"


def test_pre_data_tamper_marks_failed_without_calling_mailer(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer()
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])

    p = Path(artifact["file_path"])
    p.write_bytes(p.read_bytes() + b"X")
    r = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r.status_code == 409
    assert r.json()["data"]["send_status"] == "failed"
    assert fake.calls == []
    assert get_db_send_status(db_path, aid) == "failed"


@pytest.mark.parametrize("state", ["sending", "sent", "failed", "unknown"])
def test_every_non_not_sent_status_blocked_with_zero_mailer_calls(client, h, db_path, state):
    put_smtp(client, h)
    fake = FakeMailer()
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])
    set_db_send_status(db_path, aid, state)

    r = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "artifact_already_sent_or_attempted"
    assert fake.calls == []


def test_unknown_after_timeout_permanently_blocks_resend(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer(mode="timeout")
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])

    first = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert first.status_code == 502
    assert first.json()["data"]["send_status"] == "unknown"
    assert len(fake.calls) == 1
    assert get_db_send_status(db_path, aid) == "unknown"

    fake.calls.clear()
    for _ in range(3):
        fresh_proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])
        r = client.post(
            f"/api/v2/reports/artifacts/{aid}/send",
            json={"confirm_send": True, "send_proof": fresh_proof, "recipients": ["a@example.com"]},
            headers=h,
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "artifact_already_sent_or_attempted"
    assert fake.calls == []


def test_failed_explicit_smtp_refusal_blocks_resend(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer(mode="refused")
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])

    r = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r.status_code == 502
    assert r.json()["data"]["send_status"] == "failed"
    assert get_db_send_status(db_path, aid) == "failed"
    fake.calls.clear()
    r2 = client.post(
        f"/api/v2/reports/artifacts/{aid}/send",
        json={"confirm_send": True, "send_proof": get_send_proof(client, h, run_id, aid, ["a@example.com"]), "recipients": ["a@example.com"]},
        headers=h,
    )
    assert r2.status_code == 409 and fake.calls == []


def test_http_send_end_to_end_real_smtp_stub(client, h, db_path):
    with SmtpStub() as stub:
        put_smtp(client, h, stub, authorized_recipients=["a@example.com"])
        run_id, artifact, _ = make_finalized(client, h)
        proof = get_send_proof(client, h, run_id, artifact["id"], ["a@example.com"])
        r = client.post(
            f"/api/v2/reports/artifacts/{artifact['id']}/send",
            json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
            headers=h,
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["send_status"] == "sent"
        assert len(stub.messages) == 1
        assert stub.messages[0]["to"] == ["a@example.com"]
        assert b"Content-Security-Policy" in stub.messages[0]["data"] or b"report.html" in stub.messages[0]["data"]

        # Real SMTP auth failure -> failed
        run2, art2, _ = make_finalized(client, h)
        put_smtp(client, h, stub, password="wrong-password", authorized_recipients=["a@example.com"])
        proof2 = get_send_proof(client, h, run2, art2["id"], ["a@example.com"])
        r2 = client.post(
            f"/api/v2/reports/artifacts/{art2['id']}/send",
            json={"confirm_send": True, "send_proof": proof2, "recipients": ["a@example.com"]},
            headers=h,
        )
        assert r2.status_code == 502 and r2.json()["data"]["send_status"] == "failed"
        assert len(stub.messages) == 1

        # Real SMTP disconnect after DATA -> unknown
        run3, art3, _ = make_finalized(client, h)
        put_smtp(client, h, stub, password="secret", authorized_recipients=["a@example.com"])
        stub.drop_mode = "after_data"
        proof3 = get_send_proof(client, h, run3, art3["id"], ["a@example.com"])
        r3 = client.post(
            f"/api/v2/reports/artifacts/{art3['id']}/send",
            json={"confirm_send": True, "send_proof": proof3, "recipients": ["a@example.com"]},
            headers=h,
        )
        assert r3.status_code == 502 and r3.json()["data"]["send_status"] == "unknown"
        assert len(stub.dropped_bodies) == 1


def test_concurrent_send_exactly_one_succeeds(client, h, db_path):
    put_smtp(client, h)
    fake = FakeMailer(delay=0.05)
    set_mailer_factory(db_path, lambda cfg: fake)
    run_id, artifact, _ = make_finalized(client, h)
    aid = artifact["id"]
    proof = get_send_proof(client, h, run_id, aid, ["a@example.com"])

    def attempt(_):
        resp = client.post(
            f"/api/v2/reports/artifacts/{aid}/send",
            json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"]},
            headers=h,
        )
        return resp.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(attempt, range(8)))
    assert codes.count(200) == 1, codes
    assert all(c in (200, 409) for c in codes)
    assert len(fake.calls) == 1


def test_smtp_password_never_echoed_and_change_pauses_plans(client, h, db_path):
    p1 = client.post(
        "/api/v2/reminders/plans",
        json={
            "name": "早会提醒",
            "schedule": {"kind": "daily", "time": "08:00", "timezone": "Asia/Shanghai"},
            "scope": {"recipients": ["a@example.com"]},
            "template": {"subject": "提醒"},
        },
        headers={**h, "Idempotency-Key": "plan-1"},
    )
    assert p1.status_code == 201
    plan_id = p1.json()["data"]["id"]
    p2 = client.post(
        "/api/v2/reminders/plans",
        json={
            "name": "停用计划",
            "enabled": False,
            "schedule": {"kind": "daily", "time": "09:00"},
            "scope": {"recipients": ["b@example.com"]},
        },
        headers={**h, "Idempotency-Key": "plan-2"},
    )
    assert p2.status_code == 201

    data = put_smtp(client, h, host="smtp1.example.com", password="plain-secret-xyz")
    assert data["has_password"] is True
    assert data["warning"] and "暂停" in data["warning"]
    assert plan_id in data["paused_plans"]

    g = client.get("/api/v2/settings/smtp")
    assert g.status_code == 200
    assert g.json()["data"]["has_password"] is True
    assert "plain-secret-xyz" not in g.text and "plain-secret-xyz" not in str(data)
    assert Path(smtp_config_path(db_path)).is_file()
    assert str(smtp_config_path(db_path)).startswith(str(paths_for_db(db_path).root))
    assert not Path.home().joinpath(".local/state/tm-board/smtp.json").samefile(smtp_config_path(db_path)) if Path.home().joinpath(".local/state/tm-board/smtp.json").exists() else True

    plans = client.get("/api/v2/reminders/plans").json()["data"]["items"]
    by_id = {p["id"]: p for p in plans}
    assert by_id[plan_id]["authorized"] is False
    assert by_id[plan_id]["pause_reason"]
    assert by_id[p2.json()["data"]["id"]]["authorized"] is True

    # Reauthorize then save identical SMTP settings (no password change) -> not paused again.
    rev = client.get("/api/v2/reminders/plans").json()["revision"]
    reauth = client.post(
        f"/api/v2/reminders/plans/{plan_id}/reauthorize", headers={**h, "If-Match": f'"rev-{rev}"'}
    )
    assert reauth.status_code == 200 and reauth.json()["data"]["authorized"] is True
    unchanged = put_smtp(client, h, host="smtp1.example.com", password=None)
    assert unchanged["warning"] == "" and unchanged["paused_plans"] == []
    after = {p["id"]: p for p in client.get("/api/v2/reminders/plans").json()["data"]["items"]}[plan_id]
    assert after["authorized"] is True

    # Password change pauses again.
    pw_change = put_smtp(client, h, host="smtp1.example.com", password="new-password-789")
    assert pw_change["paused_plans"] == [plan_id] and pw_change["warning"]

    # clear_password removes password from effective view when no env override.
    cleared = client.put(
        "/api/v2/settings/smtp", json={"clear_password": True}, headers=h
    ).json()["data"]
    assert cleared["has_password"] is False


def test_env_password_and_header_injection_protection(client, h, db_path, monkeypatch):
    monkeypatch.setenv("TM_BOARD2_SMTP_PASSWORD", "env-only-secret-pw")
    put_smtp(client, h, password=None)
    g = client.get("/api/v2/settings/smtp")
    assert g.json()["data"]["has_password"] is True
    assert "env-only-secret-pw" not in g.text
    assert "env-only-secret-pw" not in open(smtp_config_path(db_path)).read()

    for bad_field in (
        {"subject": "标题\r\nBcc: evil@example.com"},
        {"to": ["a@example.com\r\nBcc: evil@example.com"]},
        {"from_addr": "ok@example.com\nX-Inject: 1"},
    ):
        kwargs = dict(
            from_addr="ok@example.com", to=["a@example.com"], subject="正常", text_body="body"
        )
        kwargs.update(bad_field)
        with pytest.raises(AppError) as ei:
            build_email_message(**kwargs)
        assert ei.value.http_status == 422

    bad_put = client.put(
        "/api/v2/settings/smtp",
        json={"host": "127.0.0.1", "from_addr": "bad@example.com\r\nBcc: evil@example.com"},
        headers=h,
    )
    assert bad_put.status_code == 422
    assert json.loads(Path(smtp_config_path(db_path)).read_text())["from_addr"] == "from@example.com"

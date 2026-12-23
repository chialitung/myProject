"""Parity tests for reminder schedules/templates/preview/run-now, deliveries and weekly mail settings."""

from __future__ import annotations

import email
import json
import uuid
from datetime import datetime
from email import policy
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.api.reminder_templates import router as templates_router
from app.api.reminders import router as reminders_router
from app.api.reports import router as reports_router
from app.api.settings_smtp import router as smtp_router
from app.api.weekly_mail import router as weekly_mail_router
from app.modules.reminders.application.delivery import resolve_recipients
from app.modules.reminders.application.schedule import is_due_now, validate_schedule
from app.modules.reminders.integration import register_reminder_jobs
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.mail.mailer import MailSendError, clear_mailer_factory, set_mailer_factory
from tests.router_test_utils import build_test_app

REPORT_DATE = "2026-12-22"


@pytest.fixture
def app_instance(db_path: Path):
    return build_test_app(
        db_path,
        [reminders_router, templates_router, weekly_mail_router, reports_router, smtp_router],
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


class FakeMailer:
    def __init__(self, outcome: str | None = None):
        self.outcome = outcome
        self.calls: list[tuple[object, list[str]]] = []

    def send(self, msg, recipients=None):
        self.calls.append((msg, list(recipients or [])))
        if self.outcome == "failed":
            raise MailSendError("failed", "550 mailbox rejected")
        if self.outcome == "timeout":
            raise TimeoutError("smtp timeout")
        return {"ok": True}


def create_plan(client, h, body: dict, key: str = "p-key") -> tuple[int, dict]:
    resp = client.post("/api/v2/reminders/plans", json=body, headers={**h, "Idempotency-Key": f"{key}-{uuid.uuid4().hex}"})
    return resp.status_code, resp.json()


def put_smtp(client, h, **overrides) -> dict:
    body = {
        "host": "smtp.example.com",
        "port": 465,
        "security": "ssl",
        "user": "sender",
        "from_addr": "from@example.com",
        "authorized_recipients": ["a@example.com", "b@example.com", "cc@example.com"],
    }
    body.update(overrides)
    resp = client.put("/api/v2/settings/smtp", json=body, headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_custom_schedule_scope_recipients_and_preview(client, h, app_instance):
    monday = datetime(2026, 12, 21, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    sched = validate_schedule({"kind": "custom", "days": [3, 1, 1], "time": "09:00", "timezone": "Asia/Shanghai"})
    assert sched["days"] == [1, 3]
    assert is_due_now(sched, now=monday) == (True, "2026-12-21")
    assert is_due_now(sched, now=monday.replace(day=22))[0] is False
    with pytest.raises(Exception):
        validate_schedule({"kind": "custom", "days": [], "time": "09:00"})
    with pytest.raises(Exception):
        validate_schedule({"kind": "custom", "days": [0], "time": "09:00"})

    ctx = app_instance.state.ctx
    with ctx.uow() as uow:
        uow.execute("INSERT INTO stakeholders (id, name, role, email, enabled) VALUES (11, '角色甲', 'PM', 'role@example.com', 1)")
        uow.execute("INSERT INTO records (id, kind, title, status, order_no) VALUES (901, 'task', '接口联调任务', 'todo', 1)")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        resolved = resolve_recipients(conn, {"emails": ["Explicit@Example.com"], "roles": ["PM"]})
    assert resolved == ["explicit@example.com", "role@example.com"]

    draft = {
        "name": "周一三五提醒",
        "schedule": {"kind": "custom", "days": [1, 3, 5], "time": "23:59", "timezone": "Asia/Shanghai"},
        "scope": {"emails": ["explicit@example.com"]},
        "template": {"subject": "【{{project}}】{{date}} {{count}}", "body": "{{items}}\n计划={plan_name}"},
        "date": "2026-12-21",
    }
    pv = client.post("/api/v2/reminders/preview", json=draft, headers=h)
    assert pv.status_code == 200, pv.text
    data = pv.json()["data"]
    assert data["schedule_matched"] is True and data["date"] == "2026-12-21"
    assert data["count"] >= 1 and data["recipients"] == ["explicit@example.com"]
    assert "2026-12-21" in data["subject"] and "{{" not in data["subject"]
    assert "接口联调任务" in data["body"] and "计划=周一三五提醒" in data["body"]
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM reminder_deliveries").fetchone()[0] == 0

    tue = client.post("/api/v2/reminders/preview", json={**draft, "date": "2026-12-22"}, headers=h).json()["data"]
    assert tue["schedule_matched"] is False

    status, created = create_plan(client, h, {k: draft[k] for k in ("name", "schedule", "scope", "template")}, "custom-plan")
    assert status == 201
    pid = created["data"]["id"]
    saved_pv = client.post(f"/api/v2/reminders/plans/{pid}/preview", json={"date": "2026-12-21"}, headers=h)
    assert saved_pv.status_code == 200 and saved_pv.json()["data"]["subject"] == data["subject"]


def test_run_now_authorization_and_tick_send_now(client, h, app_instance):
    fake = FakeMailer()
    set_mailer_factory(app_instance.state.ctx.db_path, lambda cfg: fake)
    ctx = app_instance.state.ctx
    register_reminder_jobs(ctx, start_scheduler=False)

    status, body = create_plan(
        client,
        h,
        {
            "name": "手动计划",
            "schedule": {"kind": "daily", "time": "08:00", "timezone": "Asia/Shanghai"},
            "scope": {"recipients": ["one@example.com"]},
        },
        "manual",
    )
    assert status == 201
    pid = body["data"]["id"]
    no_confirm = client.post(f"/api/v2/reminders/plans/{pid}/run-now", json={"confirm": False}, headers=h)
    assert no_confirm.status_code == 422
    ok = client.post(f"/api/v2/reminders/plans/{pid}/run-now", json={"confirm": True}, headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["enqueued"] == 1 and len(fake.calls) == 1
    again = client.post(f"/api/v2/reminders/plans/{pid}/run-now", json={"confirm": True}, headers=h)
    assert again.status_code == 200 and len(fake.calls) == 2

    _, paused = create_plan(
        client,
        h,
        {
            "name": "未授权计划",
            "authorized": False,
            "schedule": {"kind": "daily", "time": "08:00"},
            "scope": {"recipients": ["two@example.com"]},
        },
        "paused",
    )
    denied = client.post(f"/api/v2/reminders/plans/{paused['data']['id']}/run-now", json={"confirm": True}, headers=h)
    assert denied.status_code == 409 and fake.calls and len(fake.calls) == 2

    ticked = client.post("/api/v2/reminders/tick", json={"slot_date": "2026-12-21", "time": "23:59", "send_now": True}, headers=h)
    assert ticked.status_code == 200 and ticked.json()["data"]["send_now"] is True


def test_delivery_log_meta_masking_filters_and_pagination(client, h, app_instance):
    fake = FakeMailer(outcome="failed")
    set_mailer_factory(app_instance.state.ctx.db_path, lambda cfg: fake)
    ctx = app_instance.state.ctx
    register_reminder_jobs(ctx, start_scheduler=False)
    _, created = create_plan(
        client,
        h,
        {
            "name": "失败投递计划",
            "schedule": {"kind": "daily", "time": "00:00", "timezone": "Asia/Shanghai"},
            "scope": {"recipients": ["boss@example.com"]},
        },
        "deliver-fail",
    )
    pid = created["data"]["id"]
    t = client.post("/api/v2/reminders/tick", json={"slot_date": "2026-12-21", "time": "23:59", "send_now": True}, headers=h)
    assert t.status_code == 200

    lst = client.get("/api/v2/reminders/deliveries", params={"status": "failed", "plan_id": pid, "limit": 1})
    assert lst.status_code == 200
    data = lst.json()["data"]
    assert data["total"] == 1 and data["unknown_count"] == 0 and data["unknown_count"] is not None
    item = data["items"][0]
    assert item["plan_id"] == pid and item["plan_name"] == "失败投递计划"
    assert item["recipient_masked"] == "bo***@example.com"
    assert item["attempts"] == 1 and "rejected" in item["error_message"] and item["status"] == "failed"
    assert "recipient" not in item and item["slot_date"] == "2026-12-21" and item["updated_at"]

    with ctx.uow() as uow:
        uow.execute(
            "INSERT INTO reminder_deliveries (idempotency_key, plan_id, slot_date, recipient, artifact_sha, status) "
            "VALUES ('legacy-key', ?, '2026-12-20', 'legacy@example.com', '', 'failed')",
            (pid,),
        )
    legacy = client.get("/api/v2/reminders/deliveries", params={"plan_id": pid, "status": "failed", "limit": 1, "offset": 0}).json()["data"]
    assert legacy["total"] == 2 and legacy["page"]["has_more"] is True
    assert legacy["items"][0]["id"] == "legacy-key" and legacy["items"][0]["attempts"] == 1

    with ctx.uow() as uow:
        uow.execute(
            "INSERT INTO reminder_deliveries (idempotency_key, plan_id, slot_date, recipient, artifact_sha, status) "
            "VALUES ('unknown-key', ?, '2026-12-19', 'u@example.com', '', 'unknown')",
            (pid,),
        )
    filtered = client.get("/api/v2/reminders/deliveries", params={"status": "unknown"}).json()["data"]
    assert filtered["total"] == 1 and filtered["unknown_count"] == 1


def test_reminder_templates_library_crud(client, h, app_instance):
    resp = client.get("/api/v2/settings/reminder-templates")
    assert resp.status_code == 200
    payload = resp.json()
    items = payload["data"]["items"]
    presets = [it for it in items if it["is_preset"]]
    assert len(presets) == 3 and payload["data"]["revision"] == payload["revision"]
    preset_id = presets[0]["id"]

    created = client.post(
        "/api/v2/settings/reminder-templates",
        json={
            "name": "自定义周报提醒",
            "schedule": {"kind": "custom", "days": [2, 4], "time": "10:00", "timezone": "Asia/Shanghai"},
            "scope": {"emails": ["custom@example.com"]},
            "template": {"subject": "{{project}} 自定义", "body": "第一行\n{{items}}"},
        },
        headers=h,
    )
    assert created.status_code == 201, created.text
    custom = created.json()["data"]
    assert custom["is_preset"] is False and custom["template"]["body"] == "第一行\n{{items}}"
    cid = custom["id"]

    updated = client.put(f"/api/v2/settings/reminder-templates/{cid}", json={"name": "改名模板", "template": custom["template"]}, headers=h)
    assert updated.status_code == 200 and updated.json()["data"]["name"] == "改名模板"
    assert client.put(f"/api/v2/settings/reminder-templates/{preset_id}", json={"name": "改预设"}, headers=h).status_code == 409
    cloned = client.put(f"/api/v2/settings/reminder-templates/{preset_id}", json={"clone": True}, headers=h)
    assert cloned.status_code == 201 and cloned.json()["data"]["is_preset"] is False

    store_file = paths_for_db(app_instance.state.ctx.db_path).config_dir / "reminder_templates.json"
    from app.platform.sandbox import posix_permissions_effective

    assert store_file.is_file()
    if posix_permissions_effective(app_instance.state.ctx.db_path):
        assert store_file.stat().st_mode & 0o777 == 0o600
    raw = json.loads(store_file.read_text(encoding="utf-8"))
    assert len(raw["items"]) == 2

    assert client.post(f"/api/v2/settings/reminder-templates/{preset_id}/delete", json={}, headers=h).status_code == 409
    assert client.post(f"/api/v2/settings/reminder-templates/{cid}/delete", json={}, headers=h).status_code == 200
    after = client.get("/api/v2/settings/reminder-templates").json()["data"]["items"]
    assert all(it["id"] != cid for it in after)
    assert client.post("/api/v2/settings/reminder-templates", json={"name": "坏邮箱", "scope": {"emails": ["not-an-email"]}}, headers=h).status_code == 422


def _make_finalized_unique(client, h, counter: int) -> tuple[str, dict]:
    r = client.post(
        "/api/v2/reports/runs",
        json={"report_date": REPORT_DATE},
        headers={**h, "Idempotency-Key": f"weekly-parity-{counter}"},
    )
    assert r.status_code == 201, r.text
    run_id = r.json()["data"]["id"]
    f = client.post(f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-1"'})
    assert f.status_code == 200, f.text
    return run_id, f.json()["data"]["artifact"]


def test_weekly_mail_settings_cc_send_disable_and_eml(client, h, app_instance):
    put_smtp(client, h)
    get0 = client.get("/api/v2/settings/weekly-mail")
    assert get0.status_code == 200
    d0 = get0.json()["data"]
    assert d0["enabled"] is True and d0["recipients"] == [] and d0["cc"] == []
    assert d0["effective_recipients"] == ["a@example.com", "b@example.com", "cc@example.com"] and d0["smtp_changed"] is False

    saved = client.put("/api/v2/settings/weekly-mail", json={"recipients": ["a@example.com"], "cc": ["cc@example.com"], "enabled": True}, headers=h)
    assert saved.status_code == 200 and saved.json()["data"]["smtp_changed"] is False
    assert client.put("/api/v2/settings/weekly-mail", json={"recipients": ["bad-email"]}, headers=h).status_code == 422

    put_smtp(client, h, host="smtp-changed.example.com")
    changed = client.get("/api/v2/settings/weekly-mail").json()["data"]
    assert changed["smtp_changed"] is True
    client.put("/api/v2/settings/weekly-mail", json={}, headers=h)
    assert client.get("/api/v2/settings/weekly-mail").json()["data"]["smtp_changed"] is False

    fake = FakeMailer()
    set_mailer_factory(app_instance.state.ctx.db_path, lambda cfg: fake)
    run_id, art = _make_finalized_unique(client, h, 1)
    proof = client.post(
        f"/api/v2/reports/runs/{run_id}/proof",
        json={"artifact_id": art["id"], "kind": "send", "recipients": ["a@example.com"], "cc": ["cc@example.com"]},
        headers=h,
    ).json()["data"]["proof"]
    sent = client.post(
        f"/api/v2/reports/artifacts/{art['id']}/send",
        json={"confirm_send": True, "send_proof": proof, "recipients": ["a@example.com"], "cc": ["cc@example.com"]},
        headers=h,
    )
    assert sent.status_code == 200, sent.text
    msg, rcpts = fake.calls[0]
    assert msg["To"] == "a@example.com" and "cc@example.com" in msg["Cc"]
    assert set(rcpts) == {"a@example.com", "cc@example.com"}

    run_eml, art_eml = _make_finalized_unique(client, h, 2)
    eml_proof = client.post(
        f"/api/v2/reports/runs/{run_eml}/proof",
        json={"artifact_id": art_eml["id"], "kind": "eml"},
        headers=h,
    ).json()["data"]["proof"]
    eml_resp = client.post(f"/api/v2/reports/artifacts/{art_eml['id']}/eml", json={"confirm_send": False, "proof": eml_proof}, headers=h)
    assert eml_resp.status_code == 200
    parsed = email.message_from_bytes(eml_resp.content, policy=policy.default)
    assert str(parsed["To"]) == "a@example.com" and str(parsed["Cc"]) == "cc@example.com"

    disabled = client.put("/api/v2/settings/weekly-mail", json={"enabled": False}, headers=h).json()["data"]
    assert disabled["enabled"] is False
    run2, art2 = _make_finalized_unique(client, h, 3)
    proof2 = client.post(
        f"/api/v2/reports/runs/{run2}/proof",
        json={"artifact_id": art2["id"], "kind": "send"},
        headers=h,
    ).json()["data"]["proof"]
    blocked = client.post(
        f"/api/v2/reports/artifacts/{art2['id']}/send",
        json={"confirm_send": True, "send_proof": proof2, "recipients": ["a@example.com"]},
        headers=h,
    )
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "weekly_mail_disabled"
    assert len(fake.calls) == 1

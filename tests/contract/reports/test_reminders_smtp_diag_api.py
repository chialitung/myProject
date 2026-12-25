"""Contract tests for reminders CRUD/reauthorize, tick/deliveries and read-only diagnostics."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from app.modules.reminders.integration import register_reminder_jobs, set_mailer_factory
from app.platform.db import engine


def create_plan(client, h, *, key="p1", name="晨会提醒", recipients=None, enabled=True) -> tuple[dict, int]:
    r = client.post(
        "/api/v2/reminders/plans",
        json={
            "name": name,
            "enabled": enabled,
            "schedule": {"kind": "daily", "time": "08:00", "timezone": "Asia/Shanghai"},
            "scope": {"recipients": recipients or ["a@example.com"]},
            "template": {"subject": "{plan_name} {date}", "body": "摘要"},
        },
        headers={**h, "Idempotency-Key": key},
    )
    assert r.status_code == 201, r.text
    return r.json()["data"], int(r.json()["revision"])


def test_plan_crud_if_match_pause_and_reauthorize(client, h):
    plan, rev1 = create_plan(client, h)
    pid = plan["id"]
    assert plan["warning"] == "" and plan["authorized"] is True

    # Missing If-Match -> 428; stale If-Match -> 412.
    no_im = client.patch(f"/api/v2/reminders/plans/{pid}", json={"name": "改名"}, headers=h)
    assert no_im.status_code == 428
    stale = client.patch(
        f"/api/v2/reminders/plans/{pid}", json={"name": "改名"}, headers={**h, "If-Match": '"rev-0"'}
    )
    assert stale.status_code == 412

    # Edit schedule only -> remains authorized, bumps revision.
    edited = client.patch(
        f"/api/v2/reminders/plans/{pid}",
        json={"schedule": {"kind": "weekdays", "time": "09:30", "timezone": "Asia/Shanghai"}},
        headers={**h, "If-Match": f'"rev-{rev1}"'},
    )
    assert edited.status_code == 200
    rev2 = edited.json()["revision"]
    assert edited.json()["data"]["schedule"]["kind"] == "weekdays"
    assert "warning" in edited.json()["data"]

    # Changing scope recipients pauses authorization unless reauthorize=true.
    paused = client.patch(
        f"/api/v2/reminders/plans/{pid}",
        json={"scope": {"recipients": ["b@example.com"]}},
        headers={**h, "If-Match": f'"rev-{rev2}"'},
    )
    assert paused.status_code == 200
    pdata = paused.json()["data"]
    assert pdata["authorized"] is False and pdata["pause_reason"] and pdata["warning"]
    rev3 = paused.json()["revision"]

    # Editing schedule or enabled must NOT auto-restore authorization.
    still_paused = client.patch(
        f"/api/v2/reminders/plans/{pid}",
        json={"schedule": {"kind": "daily", "time": "10:00"}, "enabled": True},
        headers={**h, "If-Match": f'"rev-{rev3}"'},
    )
    assert still_paused.status_code == 200
    assert still_paused.json()["data"]["authorized"] is False

    # reauthorize=true explicitly restores.
    rev4 = still_paused.json()["revision"]
    reauth = client.post(
        f"/api/v2/reminders/plans/{pid}/reauthorize", headers={**h, "If-Match": f'"rev-{rev4}"'}
    )
    assert reauth.status_code == 200 and reauth.json()["data"]["authorized"] is True
    assert reauth.json()["data"]["pause_reason"] == "" and "warning" in reauth.json()["data"]

    # Delete with If-Match.
    rev5 = reauth.json()["revision"]
    dele = client.post(
        f"/api/v2/reminders/plans/{pid}/delete", headers={**h, "If-Match": f'"rev-{rev5}"'}
    )
    assert dele.status_code == 200 and dele.json()["data"]["deleted"] is True
    items = client.get("/api/v2/reminders/plans").json()["data"]["items"]
    assert all(p["id"] != pid for p in items)


def test_invalid_schedule_rejected(client, h):
    r = client.post(
        "/api/v2/reminders/plans",
        json={"name": "坏调度", "schedule": {"kind": "hourly", "time": "25:99"}, "scope": {}},
        headers={**h, "Idempotency-Key": "bad-sched"},
    )
    assert r.status_code == 422


def test_manual_tick_deliveries_and_send_now(client, h, db_path):
    class FakeMailer:
        def __init__(self):
            self.calls = []

        def send(self, msg, recipients=None):
            self.calls.append(list(recipients or []))
            return {"ok": True}

    fake = FakeMailer()
    set_mailer_factory(db_path, lambda cfg: fake)
    ctx = client.app.state.ctx
    register_reminder_jobs(ctx, start_scheduler=False)

    create_plan(client, h, key="tick-p", recipients=["a@example.com", "b@example.com"])
    # Time 23:59 ensures most daily plans due or force time override.
    r1 = client.post("/api/v2/reminders/tick", json={"slot_date": "2026-12-21", "time": "23:59"}, headers=h)
    assert r1.status_code == 200, r1.text
    d1 = r1.json()["data"]
    assert d1["enqueued"] == 2 and len(d1["job_ids"]) == 2

    r2 = client.post("/api/v2/reminders/tick", json={"slot_date": "2026-12-21", "time": "23:59"}, headers=h)
    assert r2.json()["data"]["enqueued"] == 0 and len(r2.json()["data"]["job_ids"]) == 0

    # send_now runs due jobs synchronously via JobRunner.
    create_plan(client, h, key="tick-p2", name="午间提醒", recipients=["c@example.com"])
    r3 = client.post(
        "/api/v2/reminders/tick",
        json={"slot_date": "2026-12-21", "time": "23:59", "send_now": True},
        headers=h,
    )
    assert r3.status_code == 200
    # Include first two queued deliveries as well (their job rows are already queued).
    ctx.job_runner.run_until_idle(timeout=10.0)
    assert len(fake.calls) == 3

    deliveries = client.get("/api/v2/reminders/deliveries", params={"limit": 50})
    assert deliveries.status_code == 200
    body = deliveries.json()["data"]
    assert "warning" in body and len(body["items"]) >= 3
    statuses = {row["status"] for row in body["items"]}
    assert "sent" in statuses


def test_diagnostics_fields_and_db_hash_unchanged(client, db_path: Path):
    # Ensure a checkpoint so main DB file is stable, and compute hash before and after.
    conn = engine.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    r = client.get("/api/v2/diagnostics")
    assert r.status_code == 200
    assert "etag" in r.headers
    data = r.json()["data"]
    assert data["database"]["integrity_check"] == "ok"
    assert data["database"]["foreign_key_violations"] == 0
    assert data["database"]["page_size"] > 0 and data["database"]["page_count"] > 0
    assert data["database"]["journal_mode"].lower() == "wal"
    assert data["database"]["size_bytes"] == db_path.stat().st_size
    assert isinstance(data["job_queue"]["by_status"], dict)
    assert isinstance(data["reminder_deliveries"]["by_status"], dict)
    assert "unsettled" in data["ai_usage"]
    assert data["knowledge"]["status"] in ("ready", "not_configured")
    assert data["vector"]["status"] in ("ready", "not_configured")
    assert isinstance(data["posix_permissions_effective"], bool)
    assert isinstance(data["warnings"], list)
    from app.platform.sandbox import posix_permissions_effective

    if not posix_permissions_effective(db_path):
        assert data["posix_permissions_effective"] is False
        assert any("POSIX" in w for w in data["warnings"])

    # Independent URI mode=ro integrity/FK probe also leaves main DB file untouched.
    ro = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert ro.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert len(ro.execute("PRAGMA foreign_key_check").fetchall()) == 0
    finally:
        ro.close()

    after = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert before == after


def test_diagnostics_degrades_cleanly_without_m3_tables(client, db_path: Path):
    from app.modules.reports.application.diagnostics import collect_diagnostics

    conn = engine.connect(db_path)
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'knowledge_%' OR name LIKE 'ai_%')"
            ).fetchall()
        ]
        conn.execute("PRAGMA foreign_keys = OFF")
        for t in names:
            conn.execute(f"DROP TABLE IF EXISTS {t}")
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()
    data, rev = collect_diagnostics(db_path)
    assert rev >= 0
    assert data["ai_usage"]["status"] == "not_configured" and data["ai_usage"]["unsettled"] == 0
    assert data["knowledge"]["status"] == "not_configured"
    assert data["database"]["integrity_check"] == "ok"

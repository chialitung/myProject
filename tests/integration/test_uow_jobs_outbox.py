from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork
from app.platform.events.hub import EventHub
from app.platform.jobs.queue import JobQueue
from app.platform.jobs.runner import JobRunner
from app.platform.outbox import OutboxPublisher, publish_pending


def _wait_for(pred, timeout=5.0, interval=0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return bool(pred())


def test_job_enqueue_idempotency_and_concurrency_limits(tmp_path):
    db = tmp_path / "db" / "b.sqlite3"
    migrate = JobQueue(db)
    from app.platform.db.migrate import migrate as run_migrate

    run_migrate(db)
    j1 = migrate.enqueue("task.job", {"a": 1}, priority=50, idempotency_key="k-1", max_attempts=2)
    j2 = migrate.enqueue("task.job", {"a": 2}, priority=10, idempotency_key="k-1", max_attempts=5)
    assert j1 == j2
    assert len(migrate.list_jobs()) == 1

    lock = threading.Lock()
    active_ai = 0
    peak_ai = 0
    active_all = 0
    peak_all = 0

    def ai_handler(ctx):
        nonlocal active_ai, peak_ai, active_all, peak_all
        with lock:
            active_ai += 1
            active_all += 1
            peak_ai = max(peak_ai, active_ai)
            peak_all = max(peak_all, active_all)
        time.sleep(0.06)
        with lock:
            active_ai -= 1
            active_all -= 1
        return {"ok": True}

    def normal_handler(ctx):
        nonlocal active_all, peak_all
        with lock:
            active_all += 1
            peak_all = max(peak_all, active_all)
        time.sleep(0.05)
        with lock:
            active_all -= 1
        return {"ok": True}

    for i in range(16):
        migrate.enqueue("ai.work", {"i": i})
    for i in range(10):
        migrate.enqueue("plain.work", {"i": i})

    runner = JobRunner(
        db, {"ai.work": ai_handler, "plain.work": normal_handler},
        max_workers=8, ai_max_workers=4, poll_interval=0.01, heartbeat_interval=0.1,
    )
    runner.start()
    try:
        assert runner.run_until_idle(timeout=15)
    finally:
        runner.stop()
    assert peak_ai <= 4 and peak_all <= 8
    counts = migrate.counts()
    assert counts["succeeded"] == 26 and counts["failed"] == 0
    # task.job had no registered handler on this runner -> stays queued (dedup kept 1 row).
    assert counts["queued"] == 1 and migrate.get(j1)["kind"] == "task.job"


def test_job_retry_cancel_and_heartbeat(tmp_path):
    from app.platform.db.migrate import migrate as run_migrate

    db = tmp_path / "db" / "b.sqlite3"
    run_migrate(db)
    jq = JobQueue(db)
    attempts_seen: list[int] = []

    def flaky(ctx):
        attempts_seen.append(ctx.job["attempts"])
        if ctx.job["attempts"] < 3:
            raise RuntimeError("临时失败")
        return {"attempts": ctx.job["attempts"]}

    def always_fail(ctx):
        raise RuntimeError("永久失败")

    def cooperative_cancel(ctx):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ctx.check_cancelled()
            time.sleep(0.02)
        return {"finished_without_cancel": True}

    def slow_ok(ctx):
        time.sleep(0.55)
        return {"slow": True}

    runner = JobRunner(
        db,
        {"flaky": flaky, "always": always_fail, "cancel.me": cooperative_cancel, "slow.ok": slow_ok},
        max_workers=8, poll_interval=0.02, heartbeat_interval=0.06, backoff_seconds=0.05,
    )
    j_flaky = jq.enqueue("flaky", max_attempts=3)
    j_fail = jq.enqueue("always", max_attempts=2)
    j_cancel = jq.enqueue("cancel.me", max_attempts=3)
    j_slow = jq.enqueue("slow.ok", max_attempts=1)

    runner.start()
    try:
        assert _wait_for(lambda: jq.get(j_flaky)["status"] == "succeeded", timeout=8)
        assert _wait_for(lambda: jq.get(j_fail)["status"] == "failed", timeout=8)
        assert _wait_for(lambda: jq.get(j_cancel)["status"] == "running", timeout=5)
        lease_before = jq.get(j_slow)["lease_until"]
        assert _wait_for(lambda: (jq.get(j_slow)["lease_until"] or "") != lease_before, timeout=3), "租约心跳未续期"

        runner.cancel(j_cancel)
        assert _wait_for(lambda: jq.get(j_cancel)["status"] == "cancelled", timeout=5)
        assert runner.run_until_idle(timeout=8)
    finally:
        runner.stop()

    jf = jq.get(j_flaky)
    assert jf["status"] == "succeeded" and jf["attempts"] == 3 and jf["progress"] == 1.0
    assert json.loads(jf["result_json"]) == {"attempts": 3}
    jfl = jq.get(j_fail)
    assert jfl["status"] == "failed" and jfl["attempts"] == 2 and "永久失败" in jfl["error_json"]
    assert jq.get(j_slow)["status"] == "succeeded"


def test_crash_recovery_expired_lease_and_no_reexecution(tmp_path):
    from app.platform.db.migrate import migrate as run_migrate

    db = tmp_path / "db" / "b.sqlite3"
    run_migrate(db)
    jq = JobQueue(db)
    runs = []

    def handler(ctx):
        runs.append(ctx.job["id"])
        return {"ok": True}

    job_ok = jq.enqueue("recoverable", max_attempts=3)
    job_max = jq.enqueue("exhausted", max_attempts=2)
    job_done = jq.enqueue("done.once", max_attempts=3)

    past = (datetime.now(UTC) - timedelta(seconds=60)).isoformat(timespec="microseconds")
    conn = engine.connect(db)
    conn.execute(
        "UPDATE job_queue SET status='running', lease_token='dead1', lease_until=?, attempts=1 WHERE id=?",
        (past, job_ok),
    )
    conn.execute(
        "UPDATE job_queue SET status='running', lease_token='dead2', lease_until=?, attempts=2 WHERE id=?",
        (past, job_max),
    )
    conn.close()

    claimed = jq.claim(job_done)
    assert claimed is not None
    jq.complete(job_done, claimed["lease_token"], {"finished": True})
    assert jq.get(job_done)["status"] == "succeeded"

    stats = jq.recover_expired()
    assert stats == {"requeued": 1, "failed": 1}
    assert jq.get(job_ok)["status"] == "queued"
    assert jq.get(job_max)["status"] == "failed"

    runner = JobRunner(db, {"recoverable": handler, "exhausted": handler}, poll_interval=0.01)
    runner.start()
    try:
        assert runner.run_until_idle(timeout=8)
    finally:
        runner.stop()
    assert runs.count(job_ok) == 1 and runs.count(job_done) == 0


def test_outbox_rollback_publish_restart_and_sse_delivery(tmp_path):
    from app.platform.db.migrate import migrate as run_migrate

    db = tmp_path / "db" / "b.sqlite3"
    run_migrate(db)

    # Rollback leaves zero outbox rows.
    with pytest.raises(ValueError):
        with UnitOfWork(db) as uow:
            uow.add_outbox("record.changed", {"ids": [1]})
            raise ValueError("abort")
    with engine.connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0] == 0

    # Simulate crash leaving an unpublished row before app starts.
    with UnitOfWork(db) as uow:
        uow.add_outbox("record.changed", {"ids": [42], "scopes": ["record"]})
    with engine.connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM outbox_events WHERE published_at IS NULL").fetchone()[0] == 1

    app = create_app(db, sse_heartbeat_seconds=0.25, outbox_poll_seconds=0.05)
    with TestClient(app) as client:
        # Reconnect with Last-Event-ID gets immediate revision hint.
        with client.stream("GET", "/api/v2/events", headers={"Last-Event-ID": "1"}) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            lines = []
            for line in resp.iter_lines():
                lines.append(line)
                if line == "" and len(lines) >= 4:
                    break
            text = "\n".join(lines)
            assert "event: revision" in text and "revision" in text

        # Fresh subscriber catches the committed revision after outbox background publish.
        chunks: list[str] = []

        def reader():
            with client.stream("GET", "/api/v2/events") as r:
                for chunk in r.iter_text():
                    chunks.append(chunk)
                    if any('"ids":[43]' in c for c in chunks):
                        break

        # Subscribe first, then emit a new outbox row so background publisher delivers it live.
        with UnitOfWork(db) as uow:
            uow.add_outbox("record.changed", {"ids": [43], "scopes": ["record"]})
        pub = OutboxPublisher(db, app.state.ctx.hub, poll_interval=0.05)
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        assert _wait_for(lambda: pub.publish_once() > 0, timeout=3)
        t.join(timeout=4)
        assert any('"ids":[43]' in c for c in chunks), chunks
        with engine.connection(db) as conn:
            remaining = conn.execute("SELECT COUNT(*) FROM outbox_events WHERE published_at IS NULL").fetchone()[0]
        assert remaining == 0


def test_sse_heartbeat_and_clean_shutdown(tmp_path):
    from app.platform.db.migrate import migrate as run_migrate

    db = tmp_path / "db" / "b.sqlite3"
    run_migrate(db)
    app = create_app(db, sse_heartbeat_seconds=0.2)
    client = TestClient(app)
    client.__enter__()
    finished = threading.Event()
    got_ping = []

    def hold_stream():
        with client.stream("GET", "/api/v2/events") as r:
            for line in r.iter_lines():
                if line.startswith(": ping"):
                    got_ping.append(line)
                    finished.set()
                # keep stream open until server closes it on shutdown

    t = threading.Thread(target=hold_stream, daemon=True)
    t.start()
    assert finished.wait(timeout=4), "未收到 SSE 心跳"
    # Exit app lifespan while SSE stream is still open: must shut down cleanly without hanging.
    client.__exit__(None, None, None)
    t.join(timeout=4)
    assert not t.is_alive(), "SSE 连接在 app 关闭时未干净退出"


@pytest.mark.asyncio
async def test_event_hub_slow_subscriber_evicted_and_close():
    hub = EventHub(max_queue_size=5)
    slow = hub.subscribe(maxsize=3)
    fast = hub.subscribe(maxsize=50)
    for i in range(10):
        hub.publish({"revision": i, "scopes": ["record"], "ids": [i]}, event_id=i)
    assert slow.closed and slow.sub_id not in hub._subs
    assert fast.queue.qsize() == 10
    assert hub.subscriber_count == 1

    hub.close()
    assert hub.closed and hub.subscriber_count == 0
    drained = []
    async for item in fast:
        drained.append(item)
    assert len(drained) == 0  # queue cleared to push close sentinel promptly


def test_outbox_publish_pending_helper_marks_rows(tmp_path):
    from app.platform.db.migrate import migrate as run_migrate

    db = tmp_path / "b.sqlite3"
    run_migrate(db)
    with UnitOfWork(db) as uow:
        uow.add_outbox("module.changed", {"ids": [3]})
    hub = EventHub()
    sub = hub.subscribe(maxsize=10)
    assert publish_pending(db, hub) == 1
    assert publish_pending(db, hub) == 0
    assert sub.queue.qsize() == 1
    text = sub.queue.get_nowait()
    assert '"ids":[3]' in text and '"scopes":["module"]' in text


def test_worker_losing_lease_cannot_cancel_budget_pause(db_path):
    def pause(ctx):
        with engine.connection(db_path) as conn:
            conn.execute(
                "UPDATE job_queue SET status='paused_budget', lease_token=NULL, lease_until=NULL WHERE id=?",
                (ctx.job_id,),
            )
            conn.commit()
        # Simulate the heartbeat detecting the released lease before the worker exits.
        ctx.cancel_event.set()
        ctx.check_cancelled()

    runner = JobRunner(db_path, {"pause": pause})
    job_id = runner.queue.enqueue("pause")
    try:
        assert runner.run_until_idle()
        assert runner.queue.get(job_id)["status"] == "paused_budget"
        assert runner.cancel(job_id)
        assert runner.queue.get(job_id)["status"] == "cancelled"
    finally:
        runner.stop()


def test_cancel_from_stale_worker_does_not_touch_new_lease(db_path):
    queue = JobQueue(db_path)
    job_id = queue.enqueue("work")
    old = queue.claim(job_id)["lease_token"]
    queue.release_lease(job_id, old)
    assert not queue.cancel(job_id, lease_token=old)
    current = queue.claim(job_id)["lease_token"]
    assert not queue.cancel(job_id, lease_token=old)
    assert queue.get(job_id)["status"] == "running"
    assert queue.cancel(job_id, lease_token=current)

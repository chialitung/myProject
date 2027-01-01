"""SQLite persistent job queue with atomic lease tokens and idempotent enqueue."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.platform.db import engine


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_iso(value: datetime | str | None = None) -> str:
    if value is None:
        dt = utc_now()
    elif isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        dt = dt.astimezone(UTC)
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.isoformat(timespec="microseconds")


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class JobQueue:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        return engine.connect(self.db_path)

    @contextmanager
    def _txn(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _emit_event(self, conn: sqlite3.Connection, job_id: str, status: str) -> None:
        rev = engine.current_revision(conn)
        payload = json.dumps(
            {
                "revision": rev,
                "scopes": ["job"],
                "ids": [job_id],
                "job_id": job_id,
                "status": status,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        conn.execute(
            "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES ('job.changed', ?, ?)",
            (payload, to_iso()),
        )

    def enqueue(
        self,
        kind: str,
        payload: dict | None = None,
        run_at: datetime | str | None = None,
        priority: int = 100,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
    ) -> str:
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("任务 kind 不能为空")
        job_id = uuid.uuid4().hex
        now = to_iso()
        due = to_iso(run_at)
        body = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
        with self._txn() as conn:
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT id FROM job_queue WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing is not None:
                    return str(existing[0])
            conn.execute(
                "INSERT INTO job_queue "
                "(id, kind, payload_json, status, priority, run_at, attempts, max_attempts, "
                "idempotency_key, created_at, updated_at) "
                "VALUES (?, ?, ?, 'queued', ?, ?, 0, ?, ?, ?, ?)",
                (job_id, kind, body, int(priority), due, int(max_attempts), idempotency_key, now, now),
            )
            self._emit_event(conn, job_id, "queued")
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            return _row_dict(conn.execute("SELECT * FROM job_queue WHERE id = ?", (job_id,)).fetchone())
        finally:
            conn.close()

    def list_jobs(self, status: str | None = None, *, limit: int = 200) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if status is None:
                rows = conn.execute(
                    "SELECT * FROM job_queue ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM job_queue WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def counts(self, kinds: list[str] | None = None) -> dict[str, int]:
        conn = self._connect()
        try:
            out = {k: 0 for k in ("queued", "running", "succeeded", "failed", "cancelled", "paused_budget")}
            sql = "SELECT status, COUNT(*) FROM job_queue"
            params: list[Any] = []
            if kinds:
                sql += f" WHERE kind IN ({','.join('?' for _ in kinds)})"
                params.extend(kinds)
            sql += " GROUP BY status"
            for status, n in conn.execute(sql, params).fetchall():
                out[status] = int(n)
            return out
        finally:
            conn.close()

    def peek_due(self, *, limit: int = 32, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        now = to_iso()
        sql = (
            "SELECT * FROM job_queue WHERE ((status = 'queued' AND run_at <= ?) "
            "OR (status = 'running' AND (lease_until IS NULL OR lease_until < ?)))"
        )
        params: list[Any] = [now, now]
        if kinds:
            marks = ",".join("?" for _ in kinds)
            sql += f" AND kind IN ({marks})"
            params.extend(kinds)
        sql += " ORDER BY priority ASC, run_at ASC, created_at ASC LIMIT ?"
        params.append(limit)
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def claim(self, job_id: str, lease_seconds: float = 15.0) -> dict[str, Any] | None:
        now_dt = utc_now()
        now = to_iso(now_dt)
        lease_until = to_iso(now_dt + timedelta(seconds=lease_seconds))
        token = uuid.uuid4().hex
        conn = self._connect()
        try:
            row = conn.execute(
                "UPDATE job_queue SET status = 'running', lease_token = ?, lease_until = ?, "
                "heartbeat_at = ?, attempts = attempts + 1, updated_at = ? "
                "WHERE id = ? AND ((status = 'queued' AND run_at <= ?) "
                "OR (status = 'running' AND (lease_until IS NULL OR lease_until < ?))) "
                "RETURNING *",
                (token, lease_until, now, now, job_id, now, now),
            ).fetchone()
            return _row_dict(row)
        finally:
            conn.close()

    def heartbeat(
        self, job_id: str, lease_token: str, lease_seconds: float = 15.0
    ) -> bool:
        now_dt = utc_now()
        now = to_iso(now_dt)
        lease_until = to_iso(now_dt + timedelta(seconds=lease_seconds))
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE job_queue SET lease_until = ?, heartbeat_at = ?, updated_at = ? "
                "WHERE id = ? AND lease_token = ? AND status = 'running'",
                (lease_until, now, now, job_id, lease_token),
            )
            return cur.rowcount == 1
        finally:
            conn.close()

    def update_progress(
        self, job_id: str, progress: float, message: str = "", lease_token: str | None = None
    ) -> bool:
        now = to_iso()
        value = max(0.0, min(1.0, float(progress)))
        sql = "UPDATE job_queue SET progress = ?, progress_message = ?, updated_at = ? WHERE id = ?"
        params: list[Any] = [value, message, now, job_id]
        if lease_token is not None:
            sql += " AND lease_token = ? AND status = 'running'"
            params.append(lease_token)
        conn = self._connect()
        try:
            cur = conn.execute(sql, params)
            return cur.rowcount == 1
        finally:
            conn.close()

    def complete(
        self, job_id: str, lease_token: str, result: dict | list | None = None
    ) -> bool:
        now = to_iso()
        result_json = json.dumps(result, ensure_ascii=False, sort_keys=True) if result is not None else None
        with self._txn() as conn:
            cur = conn.execute(
                "UPDATE job_queue SET status = 'succeeded', result_json = ?, error_json = NULL, "
                "progress = 1.0, lease_token = NULL, lease_until = NULL, updated_at = ? "
                "WHERE id = ? AND lease_token = ? AND status = 'running'",
                (result_json, now, job_id, lease_token),
            )
            if cur.rowcount == 1:
                self._emit_event(conn, job_id, "succeeded")
                return True
            return False

    def fail_or_retry(
        self,
        job_id: str,
        lease_token: str,
        error: dict | str,
        *,
        backoff_seconds: float = 2.0,
        retryable: bool = True,
    ) -> bool:
        err = error if isinstance(error, dict) else {"message": str(error)}
        err_json = json.dumps(err, ensure_ascii=False, sort_keys=True)
        now_dt = utc_now()
        now = to_iso(now_dt)
        with self._txn() as conn:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM job_queue WHERE id = ? AND lease_token = ? "
                "AND status = 'running'",
                (job_id, lease_token),
            ).fetchone()
            if row is None:
                return False
            attempts, max_attempts = int(row[0]), int(row[1])
            if retryable and attempts < max_attempts:
                delay = min(60.0, max(0.0, backoff_seconds) * (2 ** max(0, attempts - 1)))
                run_at = to_iso(now_dt + timedelta(seconds=delay))
                cur = conn.execute(
                    "UPDATE job_queue SET status = 'queued', run_at = ?, lease_token = NULL, "
                    "lease_until = NULL, error_json = ?, updated_at = ? WHERE id = ?",
                    (run_at, err_json, now, job_id),
                )
                new_status = "queued"
            else:
                cur = conn.execute(
                    "UPDATE job_queue SET status = 'failed', lease_token = NULL, lease_until = NULL, "
                    "error_json = ?, updated_at = ? WHERE id = ?",
                    (err_json, now, job_id),
                )
                new_status = "failed"
            if cur.rowcount == 1:
                self._emit_event(conn, job_id, new_status)
                return True
            return False

    def release_lease(self, job_id: str, lease_token: str) -> None:
        now = to_iso()
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE job_queue SET status = 'queued', lease_token = NULL, lease_until = NULL, "
                "updated_at = ? WHERE id = ? AND lease_token = ? AND status = 'running'",
                (now, job_id, lease_token),
            )
        finally:
            conn.close()

    def cancel(self, job_id: str, *, lease_token: str | None = None) -> bool:
        now = to_iso()
        with self._txn() as conn:
            cur = conn.execute(
                "UPDATE job_queue SET status = 'cancelled', lease_token = NULL, lease_until = NULL, "
                "updated_at = ? WHERE id = ? AND status IN ('queued','running','paused_budget') "
                "AND (? IS NULL OR (status = 'running' AND lease_token = ?))",
                (now, job_id, lease_token, lease_token),
            )
            if cur.rowcount == 1:
                self._emit_event(conn, job_id, "cancelled")
                return True
            return False

    def recover_expired(self, now: datetime | str | None = None) -> dict[str, int]:
        cutoff = to_iso(now) if now is not None else to_iso()
        stamp = to_iso()
        requeued = 0
        failed = 0
        with self._txn() as conn:
            rows = conn.execute(
                "SELECT id, attempts, max_attempts FROM job_queue "
                "WHERE status = 'running' AND (lease_until IS NULL OR lease_until < ?)",
                (cutoff,),
            ).fetchall()
            for row in rows:
                jid, attempts, max_attempts = str(row[0]), int(row[1]), int(row[2])
                if attempts >= max_attempts:
                    conn.execute(
                        "UPDATE job_queue SET status = 'failed', lease_token = NULL, lease_until = NULL, "
                        "error_json = ?, updated_at = ? WHERE id = ?",
                        ('{"code":"lease_expired","message":"租约过期且超过最大重试次数"}', stamp, jid),
                    )
                    failed += 1
                    status = "failed"
                else:
                    conn.execute(
                        "UPDATE job_queue SET status = 'queued', lease_token = NULL, lease_until = NULL, "
                        "run_at = ?, updated_at = ? WHERE id = ?",
                        (stamp, stamp, jid),
                    )
                    requeued += 1
                    status = "queued"
                self._emit_event(conn, jid, status)

            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "ai_usage_ledger" in tables:
                running_jobs = {
                    r[0] for r in conn.execute(
                        "SELECT id FROM job_queue WHERE status = 'running'"
                    ).fetchall()
                }
                for (job_id,) in conn.execute(
                    "SELECT DISTINCT job_id FROM ai_usage_ledger WHERE status = 'reserved'"
                ).fetchall():
                    if job_id not in running_jobs:
                        conn.execute(
                            "UPDATE ai_usage_ledger SET status = 'unsettled', updated_at = ? "
                            "WHERE job_id = ? AND status = 'reserved'",
                            (stamp, job_id),
                        )
                if "ai_job_steps" in tables:
                    conn.execute(
                        "UPDATE ai_job_steps SET status = 'needs_review', updated_at = ? "
                        "WHERE status = 'running'",
                        (stamp,),
                    )
        return {"requeued": requeued, "failed": failed}

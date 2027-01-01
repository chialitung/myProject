"""Job progress, checkpoint persistence and budget initialisation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.platform.db import engine


def emit_job_progress(
    db_path: str | Path,
    hub: Any,
    job_id: str,
    status: str,
    progress: float,
    message: str,
    *,
    persist_queue_progress: bool = True,
) -> None:
    now = datetime.now(UTC).isoformat()
    with engine.connection(db_path, readonly=True) as rconn:
        rev_row = rconn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
        rev = int(rev_row[0]) if rev_row else 0
    payload = {
        "revision": rev,
        "scopes": ["job", "ai"],
        "ids": [job_id],
        "job_id": job_id,
        "status": status,
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
        "progress_message": message,
        "message": message,
    }
    if hub is not None:
        hub.publish(payload, event="job", event_id=rev)
    conn = engine.connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if persist_queue_progress:
            conn.execute(
                "UPDATE job_queue SET progress = ?, progress_message = ?, updated_at = ? WHERE id = ?",
                (max(0.0, min(1.0, float(progress))), message, now, job_id),
            )
        conn.execute(
            "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES ('job.changed', ?, ?)",
            (json.dumps(payload, ensure_ascii=False), now),
        )
        conn.commit()
    finally:
        conn.close()


def _read_step(db_path: str | Path, job_id: str, step_key: str, input_hash: str) -> dict | None:
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT status, input_hash, result_json FROM ai_job_steps WHERE job_id = ? AND step_key = ?",
            (job_id, step_key),
        ).fetchone()
    if row and row[0] == "succeeded" and row[1] == input_hash and row[2]:
        try:
            return json.loads(row[2])
        except ValueError:
            return None
    return None


def _write_step(
    db_path: str | Path,
    job_id: str,
    step_key: str,
    status: str,
    input_hash: str,
    result: dict | None = None,
    error: dict | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO ai_job_steps "
            "(job_id, step_key, status, input_hash, attempt, result_json, error_json, updated_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(job_id, step_key) DO UPDATE SET status = excluded.status, "
            "input_hash = excluded.input_hash, attempt = ai_job_steps.attempt + 1, "
            "result_json = excluded.result_json, error_json = excluded.error_json, updated_at = excluded.updated_at",
            (
                job_id, step_key, status, input_hash,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _prepare_budget_row(db_path: Path, job_id: str) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
            "SELECT id, json_extract(payload_json, '$.max_tokens'), json_extract(payload_json, '$.max_cost_yuan'), 0, 0, ? "
            "FROM job_queue WHERE id = ?",
            (now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _save_job_result_json(db_path: Path, job_id: str, result: dict) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "UPDATE job_queue SET result_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(result, ensure_ascii=False), now, job_id),
        )
        conn.commit()
    finally:
        conn.close()

"""Public read-only reminder queries shared with other modules."""

from __future__ import annotations

import sqlite3


def list_enabled_authorized_plans(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM reminder_plans WHERE enabled = 1 AND authorized = 1 AND pause_reason = '' ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]

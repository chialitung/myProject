"""Public database access and read-only readiness probe."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.platform.db.connections import (
    DEFAULT_BUSY_TIMEOUT_MS,
    connect,
    connection,
    current_revision,
    journal_profile,
)
from app.platform.db.schema import latest_version

__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS", "connect", "connection", "current_revision", "journal_profile",
    "readiness_report",
]


def readiness_report(db_path: str | Path) -> tuple[bool, dict]:
    info: dict = {"db": Path(db_path).name}
    try:
        with connection(db_path, readonly=True) as conn:
            conn.execute("SELECT 1").fetchone()
            row = conn.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()
            version = int(row[0]) if row and row[0] is not None else 0
            required = latest_version()
            info["schema_version"] = version
            info["required_version"] = required
            rev_row = conn.execute(
                "SELECT revision FROM workspace_meta WHERE id = 1"
            ).fetchone()
            info["revision"] = int(rev_row[0]) if rev_row else 0
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            info["foreign_keys"] = bool(fk)
            ok = version >= required and rev_row is not None
            info["ready"] = ok
            return ok, info
    except (sqlite3.Error, OSError) as exc:
        info["error"] = type(exc).__name__
        info["ready"] = False
        return False, info

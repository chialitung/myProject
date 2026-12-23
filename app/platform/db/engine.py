"""sqlite3 connection factory, PRAGMA policy and DB readiness probes."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.platform import sandbox

DEFAULT_BUSY_TIMEOUT_MS = 5000


def journal_profile() -> tuple[str, str]:
    mode = os.environ.get("TM_BOARD2_JOURNAL_MODE", "WAL").strip().upper()
    if mode not in ("WAL", "DELETE", "TRUNCATE", "PERSIST"):
        mode = "WAL"
    sync = "NORMAL" if mode == "WAL" else "FULL"
    return mode, sync


def connect(
    db_path: str | Path,
    *,
    readonly: bool = False,
    journal_mode: str | None = None,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> sqlite3.Connection:
    resolved = sandbox.resolve_checked(db_path)
    if not readonly:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        target = str(resolved)
        uri = False
    else:
        if not resolved.exists():
            raise FileNotFoundError(str(resolved))
        target = f"{resolved.as_uri()}?mode=ro"
        uri = True
    conn = sqlite3.connect(
        target,
        timeout=max(busy_timeout_ms, 100) / 1000.0,
        isolation_level=None,
        check_same_thread=False,
        uri=uri,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    if not readonly:
        mode, sync = journal_profile()
        if journal_mode:
            mode = journal_mode.upper()
            sync = "NORMAL" if mode == "WAL" else "FULL"
        conn.execute(f"PRAGMA journal_mode = {mode}").fetchone()
        conn.execute(f"PRAGMA synchronous = {sync}")
    return conn


@contextmanager
def connection(
    db_path: str | Path, *, readonly: bool = False
) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path, readonly=readonly)
    try:
        yield conn
    finally:
        conn.close()


def current_revision(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT revision FROM workspace_meta WHERE id = 1").fetchone()
    return int(row[0]) if row else 0


def readiness_report(db_path: str | Path) -> tuple[bool, dict]:
    from app.platform.db.migrate import latest_version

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

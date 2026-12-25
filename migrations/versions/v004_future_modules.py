"""Future modules share the modules table distinguished by kind and soft deletion."""

from __future__ import annotations

import sqlite3

version = 4
name = "future_modules"


def up(conn: sqlite3.Connection) -> None:
    conn.execute(
        "ALTER TABLE modules ADD COLUMN kind TEXT NOT NULL DEFAULT 'formal' "
        "CHECK(kind IN ('formal','future'))"
    )
    conn.execute(
        "ALTER TABLE modules ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0 "
        "CHECK(deleted IN (0,1))"
    )
    conn.execute("CREATE INDEX idx_modules_kind_deleted ON modules(kind, deleted)")

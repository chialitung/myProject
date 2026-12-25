"""Version 6: allow doing status for risk and agenda records in the CHECK constraint."""

from __future__ import annotations

import sqlite3

version = 6
name = "record_doing_status"
foreign_keys_off = True

COLUMNS = (
    "id", "kind", "title", "status", "module_id", "stage_id", "owner", "order_no",
    "plan_start", "due_date", "actual_date", "created_at", "updated_at", "source_progress",
    "need_info", "revision", "extra_json",
)

TABLE_DDL = """
CREATE TABLE records_new_status_check (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('task','risk','agenda')),
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    module_id INTEGER REFERENCES modules(id) ON DELETE RESTRICT,
    stage_id INTEGER REFERENCES stages(id) ON DELETE RESTRICT,
    owner TEXT,
    order_no INTEGER NOT NULL DEFAULT 0,
    plan_start TEXT,
    due_date TEXT,
    actual_date TEXT,
    created_at TEXT,
    updated_at TEXT,
    source_progress TEXT,
    need_info INTEGER NOT NULL DEFAULT 0 CHECK(need_info IN (0, 1)),
    revision INTEGER NOT NULL DEFAULT 1,
    extra_json TEXT NOT NULL DEFAULT '{}',
    CHECK(
        (kind = 'task' AND status IN ('todo','doing','done')) OR
        (kind = 'risk' AND status IN ('open','doing','resolved','ignored')) OR
        (kind = 'agenda' AND status IN ('open','doing','done'))
    )
)
"""

INDEX_DDLS = (
    "CREATE INDEX idx_records_kind_status_order ON records(kind, status, order_no, id)",
    "CREATE INDEX idx_records_module_stage ON records(module_id, stage_id)",
    "CREATE INDEX idx_records_due_date ON records(due_date)",
    "CREATE INDEX idx_records_owner ON records(owner)",
    "CREATE INDEX idx_records_stage_status ON records(stage_id, status)",
)


def up(conn: sqlite3.Connection) -> None:
    conn.execute(TABLE_DDL)
    cols = ", ".join(COLUMNS)
    conn.execute(f"INSERT INTO records_new_status_check ({cols}) SELECT {cols} FROM records")
    old_count = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
    new_count = int(conn.execute("SELECT COUNT(*) FROM records_new_status_check").fetchone()[0])
    if old_count != new_count:
        raise RuntimeError(f"records 迁移行数不一致: {old_count} != {new_count}")
    conn.execute("DROP TABLE records")
    conn.execute("ALTER TABLE records_new_status_check RENAME TO records")
    for ddl in INDEX_DDLS:
        conn.execute(ddl)
    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_errors:
        raise RuntimeError(f"records 迁移后外键校验失败: {len(fk_errors)} 条")

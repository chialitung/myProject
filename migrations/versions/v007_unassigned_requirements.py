"""Allow requirements to enter the pool before module assignment."""

import sqlite3

version = 7
name = "unassigned_requirements"
foreign_keys_off = True


def up(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE requirements_new (
            id TEXT PRIMARY KEY,
            module_id INTEGER REFERENCES modules(id) ON DELETE RESTRICT,
            title TEXT NOT NULL,
            requester TEXT NOT NULL,
            proposed_at TEXT NOT NULL,
            description TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('review','scheduled','deferred','discarded')),
            version TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
    """)
    cols = "id, module_id, title, requester, proposed_at, description, status, version, reason, updated_at"
    conn.execute(f"INSERT INTO requirements_new ({cols}) SELECT {cols} FROM requirements")
    if conn.execute(f"SELECT {cols} FROM requirements EXCEPT SELECT {cols} FROM requirements_new").fetchone():
        raise RuntimeError("需求迁移数据不一致")
    conn.execute("DROP TABLE requirements")
    conn.execute("ALTER TABLE requirements_new RENAME TO requirements")
    conn.execute("CREATE INDEX idx_requirements_status ON requirements(status)")
    conn.execute("CREATE INDEX idx_requirements_module ON requirements(module_id)")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("需求迁移后外键校验失败")

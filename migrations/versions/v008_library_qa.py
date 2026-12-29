"""Local file library, version tagging, business links and QA scope fields."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

version = 8
name = "library_qa"

DEFAULT_ENTITY_FLAGS = {
    "task": True,
    "risk": True,
    "agenda": True,
    "requirement": True,
    "progress": True,
}


def _add_column(conn: sqlite3.Connection, table: str, ddl: str) -> None:
    col_name = ddl.split()[0]
    cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col_name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def up(conn: sqlite3.Connection) -> None:
    now = datetime.now(UTC).isoformat()
    for stmt in """
CREATE TABLE IF NOT EXISTS library_root (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_category (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER REFERENCES material_category(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_material_category_parent ON material_category(parent_id, sort_order, id);

CREATE TABLE IF NOT EXISTS material_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category_id INTEGER REFERENCES material_category(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'other' CHECK(kind IN ('prototype','deliverable','screenshot','rule','other')),
    note TEXT NOT NULL DEFAULT '',
    qa_enabled INTEGER NOT NULL DEFAULT 0 CHECK(qa_enabled IN (0, 1)),
    version_policy TEXT NOT NULL DEFAULT 'all' CHECK(version_policy IN ('all', 'final')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_material_item_category ON material_item(category_id, kind, id);
CREATE INDEX IF NOT EXISTS idx_material_item_qa ON material_item(qa_enabled, id);

CREATE TABLE IF NOT EXISTS material_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES material_item(id) ON DELETE CASCADE,
    version_label TEXT NOT NULL DEFAULT '',
    version_seq INTEGER NOT NULL DEFAULT 1,
    version_date TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    byte_size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    is_final INTEGER NOT NULL DEFAULT 0 CHECK(is_final IN (0, 1)),
    tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_material_version_final ON material_version(material_id) WHERE is_final = 1;
CREATE INDEX IF NOT EXISTS idx_material_version_mat ON material_version(material_id, version_seq, id);
CREATE INDEX IF NOT EXISTS idx_material_version_path ON material_version(file_path);

CREATE TABLE IF NOT EXISTS material_biz_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES material_item(id) ON DELETE CASCADE,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('module','stage','task','risk','agenda','requirement')),
    target_id TEXT NOT NULL,
    version_mode TEXT NOT NULL DEFAULT 'latest' CHECK(version_mode IN ('latest', 'final', 'pinned')),
    pinned_version_id INTEGER REFERENCES material_version(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_material_biz_link_mat ON material_biz_link(material_id, target_kind, target_id);
CREATE INDEX IF NOT EXISTS idx_material_biz_link_target ON material_biz_link(target_kind, target_id);

CREATE TABLE IF NOT EXISTS material_rel (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src_material_id INTEGER NOT NULL REFERENCES material_item(id) ON DELETE CASCADE,
    dst_material_id INTEGER NOT NULL REFERENCES material_item(id) ON DELETE CASCADE,
    rel_type TEXT NOT NULL DEFAULT 'related' CHECK(rel_type IN ('related', 'derived_from', 'supersedes', 'attachment')),
    created_at TEXT NOT NULL,
    UNIQUE(src_material_id, dst_material_id, rel_type),
    CHECK(src_material_id <> dst_material_id)
);
CREATE INDEX IF NOT EXISTS idx_material_rel_dst ON material_rel(dst_material_id, rel_type);

CREATE TABLE IF NOT EXISTS qa_scope_config (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    entity_flags_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
""".split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute(
        "INSERT OR IGNORE INTO qa_scope_config (id, entity_flags_json, updated_at) VALUES (1, ?, ?)",
        (json.dumps(DEFAULT_ENTITY_FLAGS, ensure_ascii=False), now),
    )

    _add_column(conn, "knowledge_docs", "origin_kind TEXT NOT NULL DEFAULT 'document'")
    _add_column(conn, "knowledge_docs", "module_id INTEGER")
    _add_column(conn, "knowledge_docs", "stage_id INTEGER")
    _add_column(conn, "knowledge_docs", "material_id INTEGER")
    _add_column(conn, "knowledge_docs", "version_id INTEGER")
    _add_column(conn, "knowledge_docs", "version_label TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_docs", "version_seq INTEGER")
    _add_column(conn, "knowledge_docs", "version_date TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_docs", "is_final INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "knowledge_docs", "in_qa_scope INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "knowledge_docs", "index_status TEXT NOT NULL DEFAULT 'ready'")
    _add_column(conn, "knowledge_docs", "index_error TEXT NOT NULL DEFAULT ''")

    _add_column(conn, "knowledge_chunks", "stage_id INTEGER")
    _add_column(conn, "knowledge_chunks", "heading_path TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_chunks", "locator TEXT NOT NULL DEFAULT ''")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_docs_qa ON knowledge_docs(in_qa_scope, origin_kind, module_id, stage_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_docs_material ON knowledge_docs(material_id, version_seq)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_docs_version ON knowledge_docs(version_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_stage ON knowledge_chunks(stage_id)")

    # Align legacy synthetic record/module docs metadata without wiping their chunks.
    conn.execute(
        "UPDATE knowledge_docs SET "
        "origin_kind = CASE WHEN source_type = 'module' THEN 'module' ELSE 'record' END, "
        "in_qa_scope = 1, "
        "module_id = CASE WHEN source_type = 'module' THEN "
        "CAST(substr(source_ref, 8) AS INTEGER) ELSE module_id END"
    )

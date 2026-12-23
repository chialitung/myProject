"""v001 initial core business and platform schema (section 5 blueprint)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

version = 1
name = "init"

DDL = """
CREATE TABLE projects (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'in_progress',
    start_date TEXT,
    end_date TEXT,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    updated_at TEXT NOT NULL
);

CREATE TABLE modules (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL DEFAULT 1 CHECK(project_id = 1),
    code TEXT,
    name TEXT NOT NULL,
    source TEXT,
    note TEXT,
    order_no INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX idx_modules_project_order ON modules(project_id, order_no);

CREATE TABLE stages (
    id INTEGER PRIMARY KEY,
    module_id INTEGER NOT NULL REFERENCES modules(id) ON DELETE RESTRICT,
    seq INTEGER NOT NULL DEFAULT 1,
    stage_key TEXT NOT NULL CHECK(stage_key IN ('product','ui','fs','dev','st','uat','deploy')),
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'not_started'
        CHECK(status IN ('not_started','in_progress','done','blocked','na')),
    plan_start TEXT,
    plan_end TEXT,
    actual_start TEXT,
    actual_end TEXT,
    progress REAL NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
    next_action TEXT,
    note TEXT,
    actual_end_source TEXT,
    is_estimated INTEGER NOT NULL DEFAULT 0 CHECK(is_estimated IN (0, 1)),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
    order_no INTEGER NOT NULL DEFAULT 0,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX idx_stages_module_order ON stages(module_id, order_no);

CREATE TABLE stakeholders (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1))
);
CREATE INDEX idx_stakeholders_name ON stakeholders(name);

CREATE TABLE records (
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
        (kind = 'risk' AND status IN ('open','resolved','ignored')) OR
        (kind = 'agenda' AND status IN ('open','done'))
    )
);
CREATE INDEX idx_records_kind_status_order ON records(kind, status, order_no, id);
CREATE INDEX idx_records_module_stage ON records(module_id, stage_id);
CREATE INDEX idx_records_due_date ON records(due_date);
CREATE INDEX idx_records_owner ON records(owner);
CREATE INDEX idx_records_stage_status ON records(stage_id, status);

CREATE TABLE task_details (
    record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
    detail TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    risk_desc TEXT,
    risk_action TEXT,
    risk_owner TEXT,
    risk_due TEXT
);

CREATE TABLE risk_details (
    record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
    description TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    due TEXT,
    resolved_at TEXT
);

CREATE TABLE agenda_details (
    record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
    agenda_type TEXT NOT NULL CHECK(agenda_type IN ('report','communicate','decide')),
    detail TEXT NOT NULL DEFAULT '',
    conclusion TEXT NOT NULL DEFAULT '',
    done_date TEXT,
    completion_task_id INTEGER REFERENCES records(id) ON DELETE SET NULL,
    completion_task_pending INTEGER NOT NULL DEFAULT 0 CHECK(completion_task_pending IN (0, 1))
);
CREATE INDEX idx_agenda_details_completion_task ON agenda_details(completion_task_id);

CREATE TABLE agenda_task_links (
    agenda_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    task_id INTEGER NOT NULL,
    PRIMARY KEY(agenda_id, task_id)
);
CREATE INDEX idx_agenda_task_links_task ON agenda_task_links(task_id);

CREATE TABLE agenda_risk_links (
    agenda_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    risk_id INTEGER NOT NULL,
    PRIMARY KEY(agenda_id, risk_id)
);
CREATE INDEX idx_agenda_risk_links_risk ON agenda_risk_links(risk_id);

CREATE TABLE progress_entries (
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    entry_date TEXT NOT NULL,
    body TEXT NOT NULL,
    created_seq INTEGER,
    PRIMARY KEY(record_id, id)
);
CREATE INDEX idx_progress_entries_record ON progress_entries(record_id);

CREATE TABLE record_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src_kind TEXT NOT NULL,
    src_id INTEGER NOT NULL,
    dst_kind TEXT NOT NULL,
    dst_id INTEGER NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('related','depends','progress','next')),
    progress_id TEXT,
    progress_key TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(src_kind, src_id, dst_kind, dst_id, type, progress_key),
    CHECK(NOT(src_kind = dst_kind AND src_id = dst_id))
);
CREATE INDEX idx_record_links_src ON record_links(src_kind, src_id);
CREATE INDEX idx_record_links_dst ON record_links(dst_kind, dst_id);

CREATE TABLE tombstones (
    kind TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    deleted_at TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(kind, entity_id)
);

CREATE TABLE id_alloc (
    kind TEXT PRIMARY KEY,
    next_id INTEGER NOT NULL CHECK(next_id >= 1)
);

CREATE TABLE workspace_meta (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    revision INTEGER NOT NULL DEFAULT 0,
    schema_version INTEGER NOT NULL DEFAULT 1,
    business_date TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_revision INTEGER NOT NULL,
    actor TEXT NOT NULL DEFAULT 'user',
    source TEXT NOT NULL DEFAULT 'ui',
    command_type TEXT NOT NULL,
    entity_kind TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_audit_entity ON audit_log(entity_kind, entity_id, id DESC);
CREATE INDEX idx_audit_revision ON audit_log(workspace_revision);

CREATE TABLE idempotency_keys (
    key TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    workspace_revision INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE outbox_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    published_at TEXT
);
CREATE INDEX idx_outbox_unpublished ON outbox_events(published_at, seq);

CREATE TABLE job_queue (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK(status IN ('queued','running','succeeded','failed','cancelled','paused_budget')),
    priority INTEGER NOT NULL DEFAULT 100,
    run_at TEXT NOT NULL,
    lease_token TEXT,
    lease_until TEXT,
    heartbeat_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    idempotency_key TEXT UNIQUE,
    progress REAL NOT NULL DEFAULT 0,
    progress_message TEXT NOT NULL DEFAULT '',
    result_json TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_job_queue_poll ON job_queue(status, run_at, priority);

CREATE TABLE saved_views (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    view_kind TEXT NOT NULL
        CHECK(view_kind IN ('workbench','kanban','table','gantt','graph','dashboard')),
    config_json TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0, 1)),
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_saved_views_kind ON saved_views(view_kind);

CREATE TABLE requirements (
    id TEXT PRIMARY KEY,
    module_id INTEGER NOT NULL REFERENCES modules(id) ON DELETE RESTRICT,
    title TEXT NOT NULL,
    requester TEXT NOT NULL,
    proposed_at TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('review','scheduled','deferred','discarded')),
    version TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_requirements_status ON requirements(status);
CREATE INDEX idx_requirements_module ON requirements(module_id);

CREATE TABLE requirement_progress (
    requirement_id TEXT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    id TEXT NOT NULL,
    entry_date TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY(requirement_id, seq),
    UNIQUE(requirement_id, id)
);
CREATE INDEX idx_requirement_progress_req ON requirement_progress(requirement_id);

CREATE TABLE requirement_links (
    src_id TEXT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
    dst_id TEXT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK(type IN ('contains','depends','evolves','replaces','duplicate')),
    PRIMARY KEY(src_id, dst_id, type),
    CHECK(src_id <> dst_id)
);
CREATE INDEX idx_requirement_links_dst ON requirement_links(dst_id);

CREATE VIRTUAL TABLE record_fts USING fts5(
    title, body, owner, kind UNINDEXED, tokenize='trigram'
);
"""


def up(conn: sqlite3.Connection) -> None:
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    now = datetime.now(UTC).isoformat()
    for kind in ("record", "module", "stage", "task", "risk", "agenda"):
        conn.execute("INSERT OR IGNORE INTO id_alloc (kind, next_id) VALUES (?, 1)", (kind,))
    conn.execute(
        "INSERT OR IGNORE INTO workspace_meta "
        "(id, revision, schema_version, business_date, updated_at) VALUES (1, 0, 1, ?, ?)",
        (now[:10], now),
    )

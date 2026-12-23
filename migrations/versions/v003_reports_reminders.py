"""v003 reports, report slots/artifacts and reminder plans/deliveries schema."""

from __future__ import annotations

import sqlite3

version = 3
name = "reports_reminders"

DDL = """
CREATE TABLE report_runs (
    id TEXT PRIMARY KEY,
    report_date TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','generating','ready','failed','finalized')),
    quality_review TEXT NOT NULL DEFAULT 'pending',
    model TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    facts_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE report_slots (
    run_id TEXT NOT NULL REFERENCES report_runs(id) ON DELETE CASCADE,
    slot_key TEXT NOT NULL,
    title TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    narrative_md TEXT NOT NULL DEFAULT '',
    edited_by_user INTEGER NOT NULL DEFAULT 0 CHECK(edited_by_user IN (0, 1)),
    source_hash TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(run_id, slot_key)
);
CREATE INDEX idx_report_slots_run ON report_slots(run_id);

CREATE TABLE report_artifacts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES report_runs(id) ON DELETE CASCADE,
    artifact_sha TEXT NOT NULL,
    file_path TEXT NOT NULL,
    recipient_snapshot_json TEXT NOT NULL,
    smtp_policy_hash TEXT NOT NULL,
    send_status TEXT NOT NULL DEFAULT 'not_sent'
        CHECK(send_status IN ('not_sent','sending','sent','failed','unknown')),
    created_at TEXT NOT NULL,
    sent_at TEXT,
    UNIQUE(run_id, artifact_sha)
);
CREATE INDEX idx_report_artifacts_sha_status ON report_artifacts(artifact_sha, send_status);

CREATE TABLE reminder_plans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    schedule_json TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    template_json TEXT NOT NULL,
    authorized INTEGER NOT NULL DEFAULT 1 CHECK(authorized IN (0, 1)),
    pause_reason TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE reminder_deliveries (
    idempotency_key TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    slot_date TEXT NOT NULL,
    recipient TEXT NOT NULL,
    artifact_sha TEXT NOT NULL,
    status TEXT NOT NULL,
    sent_at TEXT
);
CREATE INDEX idx_reminder_deliveries_plan_slot
    ON reminder_deliveries(plan_id, slot_date);
"""


def up(conn: sqlite3.Connection) -> None:
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)

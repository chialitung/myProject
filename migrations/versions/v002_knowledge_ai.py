"""Version 2: AI ledger/cache/steps/budgets and knowledge base tables."""

from __future__ import annotations

import sqlite3

version = 2
name = "knowledge_ai"

DDL = """
CREATE TABLE ai_usage_ledger (
    id TEXT PRIMARY KEY,
    job_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    purpose TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('reserved','settled','released','unsettled')),
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_yuan REAL NOT NULL DEFAULT 0,
    actual_cost_yuan REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_ai_ledger_job ON ai_usage_ledger(job_id, status);
CREATE INDEX idx_ai_ledger_status ON ai_usage_ledger(status, created_at DESC);

CREATE TABLE ai_cache (
    cache_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model TEXT NOT NULL,
    response_json TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_ai_cache_kind ON ai_cache(kind, created_at);

CREATE TABLE ai_job_steps (
    job_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    status TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    error_json TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(job_id, step_key)
);
CREATE INDEX idx_ai_steps_job_status ON ai_job_steps(job_id, status);

CREATE TABLE ai_job_budgets (
    job_id TEXT PRIMARY KEY,
    max_tokens INTEGER,
    max_cost_yuan REAL,
    extra_tokens INTEGER NOT NULL DEFAULT 0,
    extra_cost_yuan REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE knowledge_docs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_knowledge_docs_source ON knowledge_docs(source_type, source_ref);

CREATE TABLE knowledge_doc_texts (
    doc_id TEXT PRIMARY KEY REFERENCES knowledge_docs(id) ON DELETE CASCADE,
    text TEXT NOT NULL
);

CREATE TABLE knowledge_chunks (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES knowledge_docs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    text TEXT NOT NULL,
    module_id INTEGER,
    record_key TEXT,
    sha256 TEXT NOT NULL,
    generation INTEGER NOT NULL,
    UNIQUE(doc_id, seq, generation)
);
CREATE INDEX idx_knowledge_chunks_gen ON knowledge_chunks(generation, doc_id);
CREATE INDEX idx_knowledge_chunks_record ON knowledge_chunks(record_key);

CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    text, chunk_id UNINDEXED, generation UNINDEXED, tokenize='trigram'
);

CREATE TABLE knowledge_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE knowledge_vector_state (
    chunk_id TEXT PRIMARY KEY,
    content_sha256 TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    dirty INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
"""


def up(conn: sqlite3.Connection) -> None:
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    for key, value in (
        ("active_generation", "1"),
        ("building_generation", ""),
        ("outbox_cursor", "0"),
    ):
        conn.execute(
            "INSERT OR IGNORE INTO knowledge_meta (key, value) VALUES (?, ?)",
            (key, value),
        )

"""Version 5: durable AI material documents, applications, evidences and requirement-record links."""

from __future__ import annotations

import sqlite3

version = 5
name = "ai_material_evidence"

DDL = """
CREATE TABLE ai_material_documents (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'text/plain',
    source_text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_ai_mat_docs_job ON ai_material_documents(job_id);
CREATE INDEX idx_ai_mat_docs_hash ON ai_material_documents(text_hash);

CREATE TABLE ai_material_applications (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    document_id TEXT NOT NULL REFERENCES ai_material_documents(id),
    candidate_id TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('requirement','task','risk','agenda')),
    target_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'create' CHECK(operation IN ('create','update','link')),
    candidate_snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(job_id, candidate_id)
);
CREATE INDEX idx_ai_mat_app_target ON ai_material_applications(target_kind, target_id);
CREATE INDEX idx_ai_mat_app_doc ON ai_material_applications(document_id);

CREATE TABLE ai_material_evidences (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES ai_material_applications(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES ai_material_documents(id),
    job_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('requirement','task','risk','agenda')),
    target_id TEXT NOT NULL,
    quote TEXT NOT NULL,
    start_offset INTEGER,
    end_offset INTEGER,
    chunk_index INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE(application_id, evidence_id)
);
CREATE INDEX idx_ai_mat_ev_target ON ai_material_evidences(target_kind, target_id);
CREATE INDEX idx_ai_mat_ev_eid ON ai_material_evidences(evidence_id);

CREATE TABLE requirement_record_links (
    id TEXT PRIMARY KEY,
    requirement_id TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('task','risk','agenda')),
    target_id TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('realizes','affects')),
    evidence_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(requirement_id, target_kind, target_id, type)
);
CREATE INDEX idx_req_rec_links_req ON requirement_record_links(requirement_id);
CREATE INDEX idx_req_rec_links_target ON requirement_record_links(target_kind, target_id);

CREATE TABLE ai_material_relation_evidences (
    link_kind TEXT NOT NULL,
    link_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (link_kind, link_id, evidence_id)
);
CREATE INDEX idx_ai_mat_rel_ev_link ON ai_material_relation_evidences(link_kind, link_id);
CREATE INDEX idx_ai_mat_rel_ev_job ON ai_material_relation_evidences(job_id);
"""


def up(conn: sqlite3.Connection) -> None:
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)

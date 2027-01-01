from __future__ import annotations

import sqlite3

import pytest

from app.platform.db import engine
from app.platform.db.migrate import latest_version, migrate


def test_v5_tables_columns_fk_and_constraints(tmp_path):
    db = tmp_path / "db" / "board.sqlite3"
    expected_version = latest_version()
    assert expected_version >= 8
    assert migrate(db) == expected_version
    assert migrate(db) == expected_version

    conn = engine.connect(db)
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        expected = {
            "ai_material_documents",
            "ai_material_applications",
            "ai_material_evidences",
            "requirement_record_links",
            "ai_material_relation_evidences",
        }
        assert expected <= tables

        for t in ("ai_material_applications", "ai_material_evidences", "requirement_record_links"):
            cols = {row[1]: row[2] for row in conn.execute(f"PRAGMA table_info({t})").fetchall()}
            assert cols.get("target_id") == "TEXT", (t, cols)

        for t in expected:
            fks = conn.execute(f"PRAGMA foreign_key_list({t})").fetchall()
            assert all(row[2] != "job_queue" for row in fks), (t, fks)

        now = "2026-12-24T00:00:00+00:00"
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO ai_material_documents (id, job_id, source_text, text_hash, created_at) "
            "VALUES ('doc1', 'job-missing-in-queue', '原文内容', 'h1', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO ai_material_applications "
            "(id, job_id, document_id, candidate_id, target_kind, target_id, candidate_snapshot, created_at) "
            "VALUES ('app1', 'job-missing-in-queue', 'doc1', 'c1', 'task', '101', '{}', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO ai_material_evidences "
            "(id, application_id, document_id, job_id, candidate_id, evidence_id, target_kind, target_id, quote, created_at) "
            "VALUES ('e1', 'app1', 'doc1', 'job-missing-in-queue', 'c1', 'ev1', 'task', '101', '原文内容', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO requirement_record_links (id, requirement_id, target_kind, target_id, type, created_at) "
            "VALUES ('l1', 'Q1', 'task', '101', 'realizes', ?)",
            (now,),
        )
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ai_material_applications "
                "(id, job_id, document_id, candidate_id, target_kind, target_id, candidate_snapshot, created_at) "
                "VALUES ('app_bad_kind', 'j2', 'doc1', 'c2', 'module', '1', '{}', ?)",
                (now,),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ai_material_applications "
                "(id, job_id, document_id, candidate_id, target_kind, target_id, candidate_snapshot, created_at) "
                "VALUES ('app_dup', 'job-missing-in-queue', 'doc1', 'c1', 'task', '102', '{}', ?)",
                (now,),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ai_material_evidences "
                "(id, application_id, document_id, job_id, candidate_id, evidence_id, target_kind, target_id, quote, created_at) "
                "VALUES ('e_orphan', 'app_missing', 'doc1', 'j', 'c', 'evx', 'task', '1', 'q', ?)",
                (now,),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO requirement_record_links (id, requirement_id, target_kind, target_id, type, created_at) "
                "VALUES ('l_mit', 'Q1', 'task', '101', 'mitigates', ?)",
                (now,),
            )
        conn.rollback()

        # operation=link 合法，其他非法 operation 被 CHECK 拒绝
        conn.execute(
            "INSERT INTO ai_material_applications "
            "(id, job_id, document_id, candidate_id, target_kind, target_id, operation, candidate_snapshot, created_at) "
            "VALUES ('app_link', 'job-missing-in-queue', 'doc1', 'c-link', 'requirement', 'Q7', 'link', '{}', ?)",
            (now,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ai_material_applications "
                "(id, job_id, document_id, candidate_id, target_kind, target_id, operation, candidate_snapshot, created_at) "
                "VALUES ('app_bad_op', 'job-missing-in-queue', 'doc1', 'c-bad-op', 'requirement', 'Q7', 'delete', '{}', ?)",
                (now,),
            )
        conn.rollback()

        conn.execute(
            "INSERT INTO ai_material_relation_evidences (link_kind, link_id, job_id, evidence_id, created_at) "
            "VALUES ('record_link', '99', 'job-missing-in-queue', 'ev1', ?)",
            (now,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ai_material_relation_evidences (link_kind, link_id, job_id, evidence_id, created_at) "
                "VALUES ('record_link', '99', 'job-missing-in-queue', 'ev1', ?)",
                (now,),
            )
        conn.rollback()

        # job_queue 清空后文档、映射、证据与关系证据仍在
        conn.execute("DELETE FROM job_queue")
        assert conn.execute("SELECT COUNT(*) FROM ai_material_documents").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM ai_material_applications").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM ai_material_evidences").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM ai_material_relation_evidences").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.database_admin import router as database_router
from app.modules.knowledge.service import (
    add_document,
    build_full_index,
    run_incremental_once,
    vectors_db_path,
)
from app.modules.records.application.handlers import create_record
from app.platform.db import engine
from app.platform.db.migrate import latest_version


@pytest.fixture
def db_client(app):
    paths = {getattr(r, "path", "") for r in app.routes}
    if "/api/v2/database/tables" not in paths:
        before = len(app.router.routes)
        app.include_router(database_router)
        added = app.router.routes[before:]
        del app.router.routes[before:]
        app.router.routes[0:0] = added
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf(db_client):
    resp = db_client.get("/api/v2/session")
    token = resp.json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


def _seed_records(app) -> list[int]:
    ctx = app.state.ctx
    with ctx.uow() as uow:
        uow.execute("INSERT OR IGNORE INTO modules (id, name) VALUES (1, '数据库管理模块')")
        uow.execute(
            "INSERT OR IGNORE INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')"
        )
    ids: list[int] = []
    for title, due in (
        ("机密任务标题AlphaUnique", "2026-12-31"),
        ("数据库配置核对BetaUnique", "2026-11-15"),
    ):
        with ctx.uow() as uow:
            rec = create_record(uow, "task", {
                "title": title,
                "stage_id": 1,
                "module_id": 1,
                "owner": "测试员",
                "due_date": due,
                "detail": "机密业务详情不应泄露SecretDetail",
            })
        ids.append(int(rec["id"]))
    return ids


def test_tables_catalog_structure_and_no_business_values(db_client, app):
    secret_title = "机密任务标题AlphaUnique"
    secret_body = "仅存在文档正文中的绝密短语DocSecret999"
    _seed_records(app)
    add_document(app.state.ctx, "运维手册", secret_body, source_type="document")

    resp = db_client.get("/api/v2/database/tables")
    assert resp.status_code == 200
    body = resp.json()
    assert "revision" in body
    data = body["data"]
    assert data["schema_version"] == latest_version()
    assert secret_title not in resp.text
    assert secret_body not in resp.text
    assert "机密业务详情不应泄露SecretDetail" not in resp.text

    tables = data["tables"]
    names = [t["name"] for t in tables]
    assert names == sorted(names)
    assert "records" in names and "knowledge_chunks" in names and "record_fts" in names

    by_name = {t["name"]: t for t in tables}
    for t in tables:
        assert isinstance(t["row_count"], int) and t["row_count"] >= 0
        assert isinstance(t["internal"], bool)
        assert isinstance(t["columns"], list) and isinstance(t["foreign_keys"], list)
        assert isinstance(t["indexes"], list)
    assert by_name["record_fts_config"]["internal"] is True
    assert by_name["record_fts"]["internal"] is False

    rec_table = by_name["records"]
    cols = {c["name"]: c for c in rec_table["columns"]}
    assert cols["id"]["pk"] is True and cols["title"]["type"] == "TEXT"
    assert isinstance(cols["title"]["notnull"], bool)
    fk_targets = {(fk["column"], fk["ref_table"], fk["ref_column"]) for fk in rec_table["foreign_keys"]}
    assert ("module_id", "modules", "id") in fk_targets
    assert any(ix["name"] == "idx_records_due_date" for ix in rec_table["indexes"])
    assert rec_table["row_count"] == 2


def test_database_check_all_eight_keys_and_post_alias(db_client, csrf):
    resp = db_client.get("/api/v2/database/check")
    assert resp.status_code == 200
    payload = resp.json()
    data = payload["data"]
    expected_keys = {
        "integrity_check",
        "foreign_keys",
        "schema_migrations",
        "empty_titles",
        "invalid_dates",
        "knowledge_consistency",
        "report_artifacts",
        "smtp_config",
    }
    checks = data["checks"]
    assert {c["key"] for c in checks} == expected_keys
    assert len(checks) == 8
    assert isinstance(data["ok"], bool)
    assert isinstance(data["checked_at"], str) and data["checked_at"]
    assert data["ok"] is True
    by_key = {c["key"]: c for c in checks}
    for c in checks:
        assert c["status"] in ("ok", "warn", "error")
        assert isinstance(c["count"], int)
        assert isinstance(c["detail"], str)
    assert by_key["integrity_check"]["status"] == "ok"
    assert by_key["foreign_keys"]["status"] == "ok"
    assert by_key["schema_migrations"]["status"] == "ok"
    assert by_key["empty_titles"]["status"] == "ok"
    assert by_key["invalid_dates"]["status"] == "ok"
    assert by_key["report_artifacts"]["status"] == "ok"
    assert by_key["report_artifacts"]["detail"] == "暂无报告产物"

    post_resp = db_client.post("/api/v2/database/check", headers=csrf)
    assert post_resp.status_code == 200
    assert {c["key"] for c in post_resp.json()["data"]["checks"]} == expected_keys

    # Invalid calendar date triggers warn on invalid_dates
    app_db = db_client.app.state.ctx.db_path
    conn = engine.connect(app_db)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (99, '校验模块')")
        conn.execute(
            "INSERT INTO records (kind, title, status, due_date) VALUES ('task', '日期校验', 'todo', '2026-02-30')"
        )
        conn.commit()
    finally:
        conn.close()
    data2 = db_client.get("/api/v2/database/check").json()["data"]
    assert by_key["invalid_dates"]["key"] in {c["key"] for c in data2["checks"]}
    assert {c["key"]: c for c in data2["checks"]}["invalid_dates"]["status"] == "warn"


def test_knowledge_status_defaults_and_vector_toggle(db_client, csrf):
    st0 = db_client.get("/api/v2/knowledge/status").json()["data"]
    assert st0["index_enabled"] is True
    assert st0["index_paused"] is False
    assert st0["semantic_user_enabled"] is True
    assert st0["semantic_enabled"] is False
    assert "未安装" in st0["degradation_reason"]
    assert "BM25" in st0["degradation_reason"]

    r_dis = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "disable_vector"})
    assert r_dis.status_code == 200
    d1 = r_dis.json()["data"]
    assert d1["semantic_user_enabled"] is False
    assert d1["semantic_enabled"] is False
    assert d1["mode"] == "keyword"
    assert "BM25" in d1["degradation_reason"] and "停用" in d1["degradation_reason"]

    st_after_dis = db_client.get("/api/v2/knowledge/status").json()["data"]
    assert st_after_dis["semantic_user_enabled"] is False
    assert st_after_dis["degradation_reason"] == d1["degradation_reason"]

    r_en = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "enable_vector"})
    assert r_en.status_code == 200
    d2 = r_en.json()["data"]
    assert d2["semantic_user_enabled"] is True
    assert d2["semantic_enabled"] is False
    assert "未安装" in d2["degradation_reason"]

    bad = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "unknown_action"})
    assert bad.status_code == 422


def test_index_disable_enable_and_pause_resume(db_client, app, csrf):
    ctx = app.state.ctx
    ids = _seed_records(app)

    r = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "disable_index"})
    assert r.status_code == 200 and r.json()["data"]["index_enabled"] is False

    with engine.connection(ctx.db_path, readonly=True) as conn:
        chunks_before = int(conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0])

    n_disabled = run_incremental_once(ctx)
    full_disabled = build_full_index(ctx)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        chunks_after = int(conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0])
    assert n_disabled == 0
    assert chunks_after == chunks_before
    assert full_disabled.get("skipped") is True

    r_en = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "enable_index"})
    assert r_en.status_code == 200
    assert r_en.json()["data"]["index_enabled"] is True
    assert run_incremental_once(ctx) >= 1

    r_pause = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "pause"})
    assert r_pause.status_code == 200 and r_pause.json()["data"]["index_paused"] is True

    with ctx.uow() as uow:
        uow.add_outbox("record.changed", {"action": "touch", "kind": "task", "id": ids[0], "ids": [ids[0]]})
        conn_row = uow.execute("SELECT title FROM records WHERE id = ?", (ids[0],)).fetchone()
        assert conn_row is not None

    assert run_incremental_once(ctx) == 0
    reindex_blocked = db_client.post("/api/v2/knowledge/reindex", headers=csrf, json={"mode": "full"})
    assert reindex_blocked.status_code == 409
    assert "恢复" in reindex_blocked.json()["error"]["message"]

    r_resume = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "resume"})
    assert r_resume.status_code == 200
    res_data = r_resume.json()["data"]
    assert res_data["index_paused"] is False
    assert isinstance(res_data["processed_events"], int) and res_data["processed_events"] >= 1


def test_clear_index_preserves_docs_records_and_no_orphans(db_client, app, csrf):
    ctx = app.state.ctx
    _seed_records(app)
    run_incremental_once(ctx)
    add_document(ctx, "手工文档甲", "手工文档甲的正文内容，包含部署步骤。", source_type="document")
    add_document(ctx, "手工文档乙", "手工文档乙的正文内容，包含回滚步骤。", source_type="document")

    vpath = vectors_db_path(ctx.db_path)
    vconn = sqlite3.connect(str(vpath))
    try:
        vconn.execute(
            "CREATE TABLE IF NOT EXISTS chunk_vectors ("
            "chunk_id TEXT PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL, "
            "vector BLOB NOT NULL, updated_at TEXT NOT NULL)"
        )
        vconn.execute(
            "INSERT OR REPLACE INTO chunk_vectors (chunk_id, model, dim, vector, updated_at) "
            "VALUES ('chk_orphan_ghost', 'test', 4, X'0000803F0000803F0000803F0000803F', '2026-01-01')"
        )
        vconn.commit()
    finally:
        vconn.close()

    with engine.connection(ctx.db_path, readonly=True) as conn:
        docs_before = {str(r[0]) for r in conn.execute("SELECT id FROM knowledge_docs").fetchall()}
        records_before = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
        gen_before = int(conn.execute(
            "SELECT value FROM knowledge_meta WHERE key = 'active_generation'"
        ).fetchone()[0])

    docs_api_before = db_client.get("/api/v2/knowledge/documents").json()["data"]["total"]

    # Pause first: clear_index should auto-resume and rebuild
    db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "pause"})
    resp = db_client.post("/api/v2/knowledge/control", headers=csrf, json={"action": "clear_index"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["rebuilt"] is True
    assert data["index_paused"] is False and data["index_enabled"] is True

    with engine.connection(ctx.db_path, readonly=True) as conn:
        docs_after = {str(r[0]) for r in conn.execute("SELECT id FROM knowledge_docs").fetchall()}
        records_after = int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0])
        active_gen = int(data["active_generation"])
        chunk_ids = {
            str(r[0])
            for r in conn.execute("SELECT id FROM knowledge_chunks WHERE generation = ?", (active_gen,)).fetchall()
        }
        all_chunk_ids = {str(r[0]) for r in conn.execute("SELECT id FROM knowledge_chunks").fetchall()}
        all_gens = {int(r[0]) for r in conn.execute("SELECT DISTINCT generation FROM knowledge_chunks").fetchall()}
        fts_count = int(conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0])
        vec_state_ids = {str(r[0]) for r in conn.execute("SELECT chunk_id FROM knowledge_vector_state").fetchall()}

    assert docs_after == docs_before
    assert len(docs_after) > 0
    assert records_after == records_before == 2
    assert all_gens == {active_gen}
    assert active_gen != gen_before
    assert fts_count == len(chunk_ids)
    assert vec_state_ids.issubset(all_chunk_ids)

    vc = sqlite3.connect(str(vpath))
    try:
        vec_ids = {str(r[0]) for r in vc.execute("SELECT chunk_id FROM chunk_vectors").fetchall()}
    finally:
        vc.close()
    assert vec_ids.issubset(all_chunk_ids)
    assert "chk_orphan_ghost" not in vec_ids

    docs_api = db_client.get("/api/v2/knowledge/documents").json()["data"]
    assert docs_api["total"] == docs_api_before


def test_version_info_and_session_offline_red_line(db_client):
    resp = db_client.get("/api/v2/database/version-info")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["version"] == "2.0.0"
    assert data["update_enabled"] is False
    assert data["update_mode"] == "offline_package"
    assert data["mode_label"] == "离线整包升级"

    session = db_client.get("/api/v2/session").json()["data"]
    assert session["update_enabled"] is False

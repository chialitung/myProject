from __future__ import annotations

import json
from pathlib import Path

from app.bootstrap.context import AppContext
from app.modules.knowledge import entity_sync, evolution, file_indexer, qa_service
from app.platform.db import engine


class FakeVectorClient:
    model = "fake-vec-4d"

    def __init__(self, state: str = "ready") -> None:
        self._state = state
        self.embed_calls: list[list[str]] = []

    def status(self):
        return {"state": self._state, "configured": self._state != "not_installed", "model": self.model}

    def embed(self, texts, timeout=None):
        self.embed_calls.append(list(texts))
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    def close(self):
        pass


def _insert_material(conn, mid: int, title: str, qa_enabled: int = 1, policy: str = "all") -> None:
    conn.execute(
        "INSERT INTO material_item (id, title, qa_enabled, version_policy, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, '2026-01-01', '2026-01-01')",
        (mid, title, qa_enabled, policy),
    )


def _insert_version(conn, vid: int, mid: int, label: str, seq: int, date: str, path: Path, is_final: int = 0) -> None:
    import hashlib

    raw = path.read_bytes() if path.is_file() else b""
    conn.execute(
        "INSERT INTO material_version (id, material_id, version_label, version_seq, version_date, file_path, sha256, byte_size, is_final, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01', '2026-01-01')",
        (vid, mid, label, seq, date, str(path), hashlib.sha256(raw).hexdigest(), len(raw), is_final),
    )


def test_file_evolution_order_diff_and_collapse_keeps_latest(db_path: Path, tmp_path: Path):
    texts = {
        101: ("V1.2", 2, "2026-02-01", "冻结时间为周二。"),
        102: ("V1.10", 3, "2026-03-01", "冻结时间为周三。"),
        103: ("V1.11", 4, "2026-03-05", "冻结时间为周三。"),
        104: ("V1.12", 5, "2026-03-10", "冻结时间为周三。"),
    }
    conn = engine.connect(db_path)
    try:
        _insert_material(conn, 1, "排期规范")
        for vid, (label, seq, date, body) in texts.items():
            p = tmp_path / f"v{vid}.txt"
            p.write_text(body, encoding="utf-8")
            _insert_version(conn, vid, 1, label, seq, date, p, is_final=1 if vid == 104 else 0)
        conn.commit()
    finally:
        conn.close()

    ctx = AppContext(db_path)
    try:
        vclient = FakeVectorClient()
        ctx._vector_client = vclient
        stats = file_indexer.sync_versions(ctx, encode_vectors=True)
        assert stats["synced"] == 4 and stats["errors"] == 0
        assert len(vclient.embed_calls) == 4

        with engine.connection(db_path, readonly=True) as rconn:
            ev = evolution.compute_file_evolution(rconn, 1)
        assert ev is not None and ev["group_key"] == "material:1" and ev["current_ref"] == "file_version:104"
        nodes = ev["nodes"]
        # V1.2 (seq=2) stays before V1.10 (seq=3); v3 collapses, latest v4 kept as last node
        assert nodes[0]["version_id"] == 101 and nodes[0]["version_label"] == "V1.2"
        assert nodes[0]["added"] == [] and nodes[0]["removed"] == []
        assert nodes[1]["version_id"] == 102 and nodes[1]["version_label"] == "V1.10"
        assert "冻结时间为周三。" in nodes[1]["added"]
        assert "冻结时间为周二。" in nodes[1]["removed"]
        assert nodes[-1]["version_id"] == 104 and nodes[-1]["is_latest"] is True
        assert nodes[-1]["collapsed_count"] == 2
        assert all("ref" in n and n["ref"].startswith("file_version:") for n in nodes)

        # focus alignment picks matching heading chunk
        conn2 = engine.connect(db_path)
        try:
            conn2.execute(
                "INSERT INTO knowledge_chunks (id, doc_id, seq, text, module_id, record_key, sha256, generation, heading_path, locator) "
                "SELECT 'extra-chk-104', 'kb-file-v104', 99, '完全无关的仓库地址说明', NULL, 'file_version:104', 'x', generation, '其他章节', 'page:2' "
                "FROM knowledge_chunks WHERE doc_id = 'kb-file-v104' LIMIT 1"
            )
            conn2.commit()
        finally:
            conn2.close()
        with engine.connection(db_path, readonly=True) as rconn:
            ev2 = evolution.compute_file_evolution(rconn, 1, focus_text="冻结时间")
        assert "冻结时间" in ev2["nodes"][-1]["preview_text"] or "冻结时间" in str(ev2["nodes"][-1])
    finally:
        ctx.close_services()


def test_entity_evolution_audit_progress_order_labels_and_limit(db_path: Path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '订单模块')")
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, owner) VALUES (12, 'task', '支付对账任务', 'doing', 1, '李四')"
        )
        audits = [
            ("2026-03-01T08:00:00+00:00", "record.create", None, json.dumps({"title": "支付对账任务", "status": "todo"}, ensure_ascii=False)),
            (
                "2026-03-03T09:00:00+00:00",
                "record.update",
                json.dumps({"status": "todo", "progress": [], "revision": 1}),
                json.dumps({"status": "doing", "progress": [1], "revision": 2}),
            ),
        ]
        for ts, cmd, bj, aj in audits:
            conn.execute(
                "INSERT INTO audit_log (workspace_revision, command_type, entity_kind, entity_id, before_json, after_json, created_at) "
                "VALUES (1, ?, 'task', '12', ?, ?, ?)",
                (cmd, bj, aj, ts),
            )
        conn.execute(
            "INSERT INTO progress_entries (record_id, id, entry_date, body, created_seq) VALUES (12, 'p1', '2026-03-02', '完成初步核对', 1)"
        )
        conn.execute("INSERT INTO requirements (id, module_id, title, requester, proposed_at, description, status, version, reason, updated_at) VALUES ('REQ-1', 1, '导出需求', '王五', '2026-03-01', '支持导出', 'review', 'V1', '', '2026-03-04')")
        conn.execute(
            "INSERT INTO audit_log (workspace_revision, command_type, entity_kind, entity_id, before_json, after_json, created_at) "
            "VALUES (1, 'create_requirement', 'requirement', 'REQ-1', NULL, ?, '2026-03-01T08:00:00+00:00')",
            (json.dumps({"title": "导出需求", "status": "review", "version": "V1"}, ensure_ascii=False),),
        )
        conn.execute(
            "INSERT INTO audit_log (workspace_revision, command_type, entity_kind, entity_id, before_json, after_json, created_at) "
            "VALUES (2, 'save_requirement', 'requirement', 'REQ-1', ?, ?, '2026-03-04T08:00:00+00:00')",
            (json.dumps({"title": "导出需求", "status": "review", "version": "V1"}, ensure_ascii=False), json.dumps({"title": "导出需求", "status": "scheduled", "version": "V2"}, ensure_ascii=False)),
        )
        conn.execute("INSERT INTO requirement_progress (requirement_id, seq, id, entry_date, body) VALUES ('REQ-1', 1, 'rp1', '2026-03-02', '补充导出字段说明')")
        conn.commit()
    finally:
        conn.close()

    with engine.connection(db_path, readonly=True) as rconn:
        ev = evolution.compute_entity_evolution(rconn, "task:12")
        assert ev is not None and ev["axis_type"] == "updated_at" and ev["title"] == "支付对账任务"
        kinds = [n["kind"] for n in ev["nodes"]]
        assert kinds == ["create", "progress", "update"]
        assert [n["date"][:10] for n in ev["nodes"]] == ["2026-03-01", "2026-03-02", "2026-03-03"]
        upd = ev["nodes"][-1]
        assert upd["field_changes"] == [{"field": "status", "label": "状态", "from": "todo", "to": "doing"}]
        assert all(n["ref"] == "task:12" for n in ev["nodes"])

        limited = evolution.compute_entity_evolution(rconn, "task:12", limit=2)
        assert [n["kind"] for n in limited["nodes"]] == ["progress", "update"]

        rev = evolution.compute_entity_evolution(rconn, "requirement:REQ-1")
        assert rev is not None and rev["title"] == "导出需求"
        assert rev["nodes"][0]["kind"] == "create"
        upd_req = [n for n in rev["nodes"] if n["kind"] == "update"][0]
        labels = {c["label"] for c in upd_req["field_changes"]}
        assert labels == {"状态", "版本"}

        # Requirement progress merged & chronological: create 03-01, progress 03-02, update 03-04
        dates = [n["date"][:10] for n in rev["nodes"]]
        assert dates == sorted(dates) and "2026-03-02" in dates

        missing = evolution.compute_entity_evolution(rconn, "task:9999")
        assert missing is None


def test_entity_sync_progress_records_metadata_and_scope_flags(db_path: Path):
    ctx = AppContext(db_path)
    try:
        vclient = FakeVectorClient(state="not_installed")
        ctx._vector_client = vclient

        def seed():
            with ctx.uow() as uow:
                uow.execute("INSERT OR IGNORE INTO modules (id, name) VALUES (1, '订单模块')")
                uow.execute("INSERT OR IGNORE INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
                uow.execute("INSERT OR IGNORE INTO records (id, kind, title, status, module_id, stage_id) VALUES (7, 'task', '库存同步改造', 'doing', 1, 1)")
                uow.execute("INSERT OR IGNORE INTO task_details (record_id, detail) VALUES (7, '同步库存明细')")
                uow.execute("INSERT OR REPLACE INTO progress_entries (record_id, id, entry_date, body, created_seq) VALUES (7, 'pg1', '2026-12-01', '联调完成百分之八十', 1)")
                uow.execute("INSERT OR IGNORE INTO requirements (id, module_id, title, requester, proposed_at, description, status, version, updated_at) VALUES ('REQ-9', 1, '导出需求', '张三', '2026-12-01', '导出对账单', 'review', 'V1', '2026-12-01')")
                uow.execute("INSERT OR REPLACE INTO requirement_progress (requirement_id, seq, id, entry_date, body) VALUES ('REQ-9', 1, 'rpg1', '2026-12-02', '需求评审已通过')")

        seed()
        entity_sync.sync_all_entities(ctx)
        with engine.connection(db_path, readonly=True) as conn:
            tdoc = dict(conn.execute("SELECT * FROM knowledge_docs WHERE id = 'kb-task-7'").fetchone())
            assert tdoc["origin_kind"] == "task" and tdoc["source_type"] == "record"
            assert tdoc["module_id"] == 1 and tdoc["stage_id"] == 1 and tdoc["in_qa_scope"] == 1
            tdoc_text = conn.execute("SELECT text FROM knowledge_doc_texts WHERE doc_id = 'kb-task-7'").fetchone()[0]
            assert "联调完成百分之八十" not in tdoc_text
            pdocs = conn.execute("SELECT * FROM knowledge_docs WHERE origin_kind = 'progress'").fetchall()
            assert len(pdocs) == 2
            assert all(d["source_type"] == "progress" and d["source_ref"].startswith("progress:") for d in pdocs)
            rkeys = {r[0] for r in conn.execute("SELECT record_key FROM knowledge_chunks WHERE doc_id LIKE 'kb-prog-%'").fetchall()}
            assert "task:7" in rkeys and "requirement:REQ-9" in rkeys
            locs = {r[0] for r in conn.execute("SELECT locator FROM knowledge_chunks WHERE doc_id LIKE 'kb-prog-%'").fetchall()}
            assert "进展 2026-12-01" in locs

        # Legacy metadata row fixed without chunk rewrite even when text unchanged
        with engine.connect(db_path) as conn:
            conn.execute("UPDATE knowledge_docs SET origin_kind = 'record', module_id = NULL WHERE id = 'kb-task-7'")
            conn.commit()
        st = entity_sync.sync_all_entities(ctx)
        assert st["skipped"] >= 1
        with engine.connection(db_path, readonly=True) as conn:
            row = conn.execute("SELECT origin_kind, module_id FROM knowledge_docs WHERE id = 'kb-task-7'").fetchone()
            assert row[0] == "task" and row[1] == 1

        # Disable progress flag -> in_qa_scope=0 and no progress hits in search_scoped
        conn = engine.connect(db_path)
        try:
            conn.execute(
                "UPDATE qa_scope_config SET entity_flags_json = ? WHERE id = 1",
                (json.dumps({"task": True, "risk": True, "agenda": True, "requirement": True, "progress": False}),),
            )
            conn.commit()
        finally:
            conn.close()
        entity_sync.sync_all_entities(ctx)
        with engine.connection(db_path, readonly=True) as conn:
            assert all(r[0] == 0 for r in conn.execute("SELECT in_qa_scope FROM knowledge_docs WHERE origin_kind = 'progress'").fetchall())
        sr = qa_service.search_scoped(ctx, "联调完成百分之八十", include_types=["progress"])
        assert sr["items"] == []

        # Orphan cleanup when source progress deleted
        with engine.connect(db_path) as conn:
            conn.execute("DELETE FROM progress_entries WHERE record_id = 7 AND id = 'pg1'")
            conn.commit()
        entity_sync.sync_all_entities(ctx)
        with engine.connection(db_path, readonly=True) as conn:
            pdocs_left = conn.execute("SELECT COUNT(*) FROM knowledge_docs WHERE origin_kind = 'progress'").fetchone()[0]
            assert pdocs_left == 1
    finally:
        ctx.close_services()


def test_file_indexer_version_policy_and_vector_skip(db_path: Path, tmp_path: Path):
    ctx = AppContext(db_path)
    try:
        vc = FakeVectorClient(state="ready")
        ctx._vector_client = vc
        conn = engine.connect(db_path)
        try:
            _insert_material(conn, 2, "接口规范", qa_enabled=1, policy="all")
            p1 = tmp_path / "a1.txt"
            p1.write_text("接口鉴权采用令牌方式，旧版流程。", encoding="utf-8")
            p2 = tmp_path / "a2.txt"
            p2.write_text("接口鉴权采用签名方式，新版流程。", encoding="utf-8")
            _insert_version(conn, 201, 2, "V1", 1, "2026-01-01", p1, is_final=0)
            _insert_version(conn, 202, 2, "V2", 2, "2026-02-01", p2, is_final=1)
            conn.commit()
        finally:
            conn.close()

        st1 = file_indexer.sync_versions(ctx)
        assert st1["synced"] == 2 and st1["encoded_vectors"] > 0
        embed_batches = len(vc.embed_calls)
        st2 = file_indexer.sync_versions(ctx)
        assert st2["skipped"] == 2 and len(vc.embed_calls) == embed_batches

        sr = qa_service.search_scoped(ctx, "接口鉴权", include_types=["file"])
        refs = {i["ref"] for i in sr["items"]}
        assert "file_version:201" in refs or "file_version:202" in refs

        # Switch policy to final -> non-final version removed immediately
        scope, _job = qa_service.update_qa_scope(ctx, material_ids=[2], material_enabled=True, version_policy="final")
        assert scope["summary"]["enabled_versions"] == 1
        with engine.connection(db_path, readonly=True) as conn:
            assert conn.execute("SELECT COUNT(*) FROM knowledge_docs WHERE id = 'kb-file-v201'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM knowledge_docs WHERE id = 'kb-file-v202'").fetchone()[0] == 1
        sr_out = qa_service.search_scoped(ctx, "旧版流程", include_types=["file"])
        assert all(it["ref"] != "file_version:201" for it in sr_out["items"])
    finally:
        ctx.close_services()

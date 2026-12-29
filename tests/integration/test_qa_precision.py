from __future__ import annotations

import array
import sqlite3
from pathlib import Path

import pytest

from app.bootstrap.context import AppContext
from app.modules.knowledge import entity_sync, qa_service
from app.modules.knowledge import service as kservice
from app.platform.db import engine
from app.platform.db.migrate import migrate


class _FixedVectorClient:
    model = "fake-vector"

    def status(self):
        return {"state": "ready", "configured": True, "model": "fake-vector"}

    def embed(self, texts, timeout=None):
        return [[1.0, 0.0] for _ in texts]

    def close(self):
        pass


def _make_ctx(tmp_path: Path) -> AppContext:
    db = tmp_path / "prec.sqlite3"
    migrate(db)
    return AppContext(db)


def _seed_tasks(ctx: AppContext) -> None:
    with engine.connection(ctx.db_path) as conn:
        for mid, name in ((1, "模块一"), (2, "模块二")):
            conn.execute("INSERT OR IGNORE INTO modules (id, name) VALUES (?, ?)", (mid, name))
        rows = [
            (11, "UI完稿确认", "done", 1),
            (12, "FS完稿确认", "done", 1),
            (13, "UI完稿确认", "doing", 2),
            (14, "确认PEEL与IDP关系，重构IDP填写工具", "done", 1),
        ]
        for rid, title, status, mid in rows:
            conn.execute(
                "INSERT INTO records (id, kind, title, status, module_id, owner, created_at, updated_at) "
                "VALUES (?, 'task', ?, ?, ?, '测试员', '2025-01-01', '2025-01-01')",
                (rid, title, status, mid),
            )
        conn.commit()
    entity_sync.sync_entities(ctx, [("task", rid) for rid in (11, 12, 13, 14)], encode_vectors=False)


def _write_vec(db_path: Path, chunk_id: str, vals: list[float]) -> None:
    vp = kservice.vectors_db_path(db_path)
    conn = sqlite3.connect(str(vp))
    try:
        conn.execute(kservice._VECTOR_DB_DDL)
        conn.execute(
            "INSERT OR REPLACE INTO chunk_vectors (chunk_id, model, dim, vector, updated_at) VALUES (?, ?, ?, ?, '2025-01-01')",
            (chunk_id, "fake-vector", len(vals), array.array("f", vals).tobytes()),
        )
        conn.commit()
    finally:
        conn.close()


def test_extract_query_latin_terms():
    terms = qa_service.extract_query_latin_terms("UI完稿确认和 FS 以及 REQ-99、V2.1、the IDP 与 a")
    assert terms == ["ui", "fs", "req-99", "v2.1", "idp"]


def test_exact_title_and_latin_weight_keyword_mode(tmp_path):
    ctx = _make_ctx(tmp_path)
    try:
        _seed_tasks(ctx)
        sr = qa_service.search_scoped(ctx, "UI完稿确认这个工作项是什么状态？", include_types=["task"], mode="keyword")
        refs = [it["ref"] for it in sr["items"]]
        assert refs and refs[0] in ("task:11", "task:13")
        assert sr["items"][0]["title_exact"] is True
        assert "task:11" in refs and "task:13" in refs
        pos_ui_max = max(refs.index("task:11"), refs.index("task:13"))
        if "task:12" in refs:
            assert pos_ui_max < refs.index("task:12")

        sr_code = qa_service.search_scoped(ctx, "PEEL与IDP关系", include_types=["task"], mode="keyword")
        assert sr_code["items"][0]["ref"] == "task:14"
    finally:
        ctx.close_services()


def test_exact_title_and_latin_weight_beats_conflicting_vector(tmp_path, monkeypatch):
    ctx = _make_ctx(tmp_path)
    try:
        _seed_tasks(ctx)
        ctx._vector_client = _FixedVectorClient()

        with engine.connection(ctx.db_path, readonly=True) as conn:
            active_gen = int(kservice.get_meta(conn, "active_generation", "1") or 1)
            pairs = conn.execute(
                "SELECT c.id, d.source_ref FROM knowledge_chunks c JOIN knowledge_docs d ON d.id = c.doc_id "
                "WHERE c.generation = ? AND d.origin_kind = 'task'",
                (active_gen,),
            ).fetchall()

        for cid, ref in pairs:
            cos_val = 0.99 if ref == "task:12" else 0.80 if ref in ("task:11", "task:13") else 0.5
            _write_vec(ctx.db_path, cid, [cos_val, 1.0])
        monkeypatch.setattr(
            qa_service, "_cosine",
            lambda a, b: 0.99 if b[0] == pytest.approx(0.99) else (0.80 if b[0] == pytest.approx(0.80) else 0.5),
        )

        sr = qa_service.search_scoped(ctx, "UI完稿确认这个工作项是什么状态？", include_types=["task"], mode="hybrid")
        assert sr["mode_used"] == "hybrid"
        refs = [it["ref"] for it in sr["items"]]
        assert refs and refs[0] in ("task:11", "task:13")
        assert "task:11" in refs and "task:13" in refs
        pos_ui_max = max(refs.index("task:11"), refs.index("task:13"))
        if "task:12" in refs:
            assert pos_ui_max < refs.index("task:12")
    finally:
        ctx.close_services()

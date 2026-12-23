from __future__ import annotations

import sys

import pytest

from app.bootstrap.context import AppContext
from app.modules.knowledge.infrastructure.vector_client import VectorUnavailable
from app.modules.knowledge.service import (
    add_document,
    build_full_index,
    delete_document,
    get_meta,
    list_documents,
    run_incremental_once,
    search_knowledge,
)
from app.modules.records.application.handlers import create_record, update_record
from app.platform.db import engine


def _assert_clean_modules():
    for mod in ("numpy", "onnxruntime", "fastembed"):
        assert mod not in sys.modules


def test_generation_atomic_publish_and_interrupted_build_keeps_old_searchable(db_path):
    _assert_clean_modules()
    ctx = AppContext(db_path)
    try:
        r1 = add_document(ctx, "网关运维手册", "支付网关超时阈值为 30 秒，重试间隔 5 秒。", source_type="document")
        gen1 = r1["generation"]
        assert search_knowledge(ctx, "支付网关", mode="keyword")["hits"]

        def boom_hook():
            raise RuntimeError("模拟构建中途服务崩溃重启")

        with pytest.raises(RuntimeError):
            build_full_index(ctx, before_publish_hook=boom_hook)

        with engine.connection(db_path, readonly=True) as conn:
            assert int(get_meta(conn, "active_generation")) == gen1
            assert (get_meta(conn, "building_generation") or "") == ""
        hits_after_crash = search_knowledge(ctx, "支付网关", mode="keyword")
        assert len(hits_after_crash["hits"]) >= 1
        assert all(h["title"] == "网关运维手册" for h in hits_after_crash["hits"])

        r2 = add_document(ctx, "库存同步说明", "库存同步每日凌晨执行批量核对。", source_type="document")
        assert r2["generation"] > gen1
        assert len(search_knowledge(ctx, "库存同步", mode="keyword")["hits"]) >= 1
        assert search_knowledge(ctx, "支付网关", mode="keyword")["hits"]  # old doc still indexed in new generation

        delete_document(ctx, r2["id"])
        assert len(search_knowledge(ctx, "库存同步", mode="keyword")["hits"]) == 0
        assert len(list_documents(ctx)) == 1
    finally:
        ctx.close_services()
    _assert_clean_modules()


def test_outbox_incremental_and_unchanged_skips_vector_reencode(db_path):
    ctx = AppContext(db_path)
    embed_calls: list[int] = []

    class CountingVectorClient:
        model = "counting-stub"

        def status(self):
            return {"state": "ready", "configured": True, "model": "counting-stub"}

        def embed(self, texts, timeout=None):
            embed_calls.append(len(texts))
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

        def close(self):
            pass

    ctx._vector_client = CountingVectorClient()
    try:
        with ctx.uow() as uow:
            uow.execute("INSERT INTO modules (id, name) VALUES (1, '订单模块')")
            uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
        with ctx.uow() as uow:
            created = create_record(uow, "task", {
                "title": "量子纠缠订单同步", "stage_id": 1, "module_id": 1,
                "owner": "张三", "due_date": "2026-12-31", "detail": "量子纠缠订单同步详情",
            })

        n1 = run_incremental_once(ctx)
        assert n1 >= 1
        hits = search_knowledge(ctx, "量子纠缠", mode="keyword")
        assert any("量子纠缠订单同步" in h["text"] for h in hits["hits"])

        # Second incremental run with no new outbox -> 0 processed, 0 embed calls
        calls_before = len(embed_calls)
        n2 = run_incremental_once(ctx)
        assert n2 == 0 and len(embed_calls) == calls_before

        # Emit a no-op outbox event for the same unchanged record content -> hash equal -> skip re-encode
        with ctx.uow() as uow:
            uow.add_outbox("record.changed", {"action": "touch", "kind": "task", "id": created["id"], "ids": [created["id"]]})
        calls_before = len(embed_calls)
        run_incremental_once(ctx)
        assert len(embed_calls) == calls_before  # unchanged sha256 -> no vector re-encoding

        # Update record title via handler -> outbox triggers content change -> updated chunk searchable
        with ctx.uow() as uow:
            update_record(uow, "task", created["id"], {"title": "量子跃迁订单同步改名", "detail": "量子纠缠订单同步详情"})
        run_incremental_once(ctx)
        assert len(search_knowledge(ctx, "量子跃迁", mode="keyword")["hits"]) >= 1
    finally:
        ctx.close_services()


def test_hybrid_rrf_with_vectors_and_breaker_degradation_reason(db_path, tmp_path, monkeypatch):
    import textwrap

    _assert_clean_modules()
    stub = tmp_path / "stub_vec.py"
    stub.write_text(textwrap.dedent(
        """
        import json, sys
        for line in sys.stdin:
            m = json.loads(line)
            rid = m.get("request_id")
            if m.get("type") == "hello":
                sys.stdout.write(json.dumps({"type":"hello","request_id":rid,"model":"stub-v1","dim":4}) + "\\n")
            elif m.get("type") == "embed":
                vecs = [[1.0, 0.2, 0.1, 0.0] for _ in m.get("texts", [])]
                sys.stdout.write(json.dumps({"type":"result","request_id":rid,"vectors":vecs}) + "\\n")
            sys.stdout.flush()
        """
    ), encoding="utf-8")
    ctx = AppContext(db_path)
    try:
        add_document(ctx, "支付风控规则", "支付风控规则包含黑白名单校验与设备指纹比对。", source_type="document")
        from app.modules.knowledge.infrastructure.vector_client import VectorClient

        vclient = VectorClient(python_path=sys.executable, worker_script=stub)
        ctx._vector_client = vclient
        try:
            res = search_knowledge(ctx, "支付风控", mode="hybrid")
            assert res["mode_used"] == "hybrid"
            assert res["degradation_reason"] is None
            assert res["hits"] and res["hits"][0]["score"] > 0
        finally:
            vclient.close()

        # Broken worker (crash) degrades to BM25 with Chinese reason and still returns hits
        broken_stub = tmp_path / "broken_vec.py"
        broken_stub.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
        broken_client = VectorClient(
            python_path=sys.executable, worker_script=broken_stub,
            embed_timeout=0.5, hello_timeout=0.5, backoff_base=0.0, sleep_fn=lambda s: None,
        )
        ctx._vector_client = broken_client
        try:
            deg = search_knowledge(ctx, "支付风控", mode="hybrid")
            assert deg["mode_used"] == "keyword"
            assert deg["degradation_reason"] and isinstance(deg["degradation_reason"], str)
            assert len(deg["hits"]) >= 1
        finally:
            broken_client.close()
        _assert_clean_modules()
    finally:
        ctx.close_services()

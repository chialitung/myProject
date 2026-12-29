from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.errors import register_exception_handlers
from app.api.library import router as library_router
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.ai.errors import AiProviderError
from app.modules.ai.providers import FakeProvider
from app.modules.knowledge import entity_sync, file_indexer, qa_service
from app.modules.library import search as library_search
from app.modules.library import service as library_service
from app.platform.db import engine
from app.platform.db.migrate import migrate


class NoVectorClient:
    model = None

    def status(self):
        return {"state": "not_installed", "configured": False, "model": None}

    def embed(self, texts, timeout=None):
        raise RuntimeError("keyword mode must not embed")

    def close(self):
        pass


class FakeFuzzyGateway:
    def __init__(self):
        self.keywords = ["书面确认", "排期条件"]
        self.selected = None
        self.expand_error = None
        self.filter_error = None
        self.calls = []
        self.filter_payloads = []

    def complete_structured(self, req):
        self.calls.append(req)
        assert req.allow_external is False
        if req.purpose == "library_fuzzy_expand":
            if self.expand_error is not None:
                raise self.expand_error
            return SimpleNamespace(data={"keywords": list(self.keywords)})
        if req.purpose == "library_fuzzy_filter":
            self.filter_payloads.append(req.user_payload)
            if self.filter_error is not None:
                raise self.filter_error
            cands = req.user_payload["candidates"]
            selected = self.selected if self.selected is not None else [c["id"] for c in cands[:8]]
            return SimpleNamespace(data={"selected": list(selected)})
        raise AssertionError(f"unexpected LLM purpose: {req.purpose}")


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        qa_service, "get_qa_gateway", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected QA gateway"))
    )
    db_path = tmp_path / "db" / "board.sqlite3"
    migrate(db_path)
    ctx = AppContext(db_path)
    ctx._vector_client = NoVectorClient()
    fake_llm = FakeFuzzyGateway()
    ctx._fuzzy_llm_gateway = fake_llm
    app = FastAPI()
    app.include_router(library_router)
    register_exception_handlers(app)
    app.state.ctx = ctx
    with TestClient(app) as client:
        yield client, ctx, fake_llm
    ctx.close_services()


def _search(client: TestClient, q: str, source: str = "all", limit: int = 30) -> dict:
    resp = client.get("/api/v2/library/search", params={"q": q, "source": source, "limit": limit})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body["revision"], int)
    return body["data"]


def test_qa_disabled_md_is_indexed_and_found_by_fuzzy_search(env, tmp_path: Path):
    client, ctx, _llm = env
    md = tmp_path / "采购审批规则.md"
    md.write_text("# 特殊采购审批\n超过十五个工作日必须由分管副总审批，并留存书面记录。\n", encoding="utf-8")
    created = library_service.create_material(
        ctx.db_path, "特殊采购审批规范", kind="rule", qa_enabled=False, file_paths=[str(md)]
    )
    vid = created["versions"][0]["id"]
    assert created["qa_enabled"] is False

    data = _search(client, "十五个工作日分管副总", source="file")
    assert data["total"] >= 1 and data["total"] == len(data["items"])
    assert data["filter_applied"] is True
    hits = [it for it in data["items"] if it["version_id"] == vid]
    assert hits, data
    item = hits[0]
    assert item["source"] == "file" and item["source_label"] == "资料原文"
    assert item["title"] == "特殊采购审批规范" and item["file_path"] == str(md)
    assert item["snippet"] and item["match_kind"] in ("content", "both")
    assert item["is_latest"] is True and item["status"] == ""

    with engine.connection(ctx.db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT index_status, in_qa_scope FROM knowledge_docs WHERE version_id = ?", (vid,)
        ).fetchone()
        assert tuple(row) == ("ready", 1)


def test_unsupported_zip_found_by_metadata_and_not_reindexed(env, tmp_path: Path):
    client, ctx, _llm = env
    zp = tmp_path / "高保真原型打包-V2.zip"
    zp.write_bytes(b"PK\x03\x04\xff\xfe\x00\x80\x81binary")
    created = library_service.create_material(
        ctx.db_path, "原型交互稿", kind="prototype", qa_enabled=False, file_paths=[str(zp)]
    )
    vid = created["versions"][0]["id"]

    data = _search(client, "高保真原型打包", source="file")
    items = [it for it in data["items"] if it["version_id"] == vid]
    assert items, data
    item = items[0]
    assert item["match_kind"] == "metadata"
    assert item["file_path"] == str(zp) and item["title"] == "原型交互稿"

    with engine.connection(ctx.db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT index_status, index_error FROM knowledge_docs WHERE version_id = ?", (vid,)
        ).fetchone()
        assert row[0] == "unsupported" and not row[1]
        assert int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ?", (f"kb-file-v{vid}",)
        ).fetchone()[0]) == 0

    stats = file_indexer.sync_versions(ctx, encode_vectors=False)
    assert stats["skipped"] >= 1 and stats["errors"] == 0


def test_version_policy_final_still_limits_body_index(env, tmp_path: Path):
    _client, ctx, _llm = env
    p1 = tmp_path / "v1.txt"
    p2 = tmp_path / "v2.txt"
    p1.write_text("旧版独有词：北辰沙盘演练审批流程。", encoding="utf-8")
    p2.write_text("新版独有词：紫宸沙盘演练审批流程。", encoding="utf-8")
    m = library_service.create_material(
        ctx.db_path, "沙盘流程", qa_enabled=False, version_policy="final", file_paths=[str(p1)]
    )
    v1 = m["versions"][0]["id"]
    m = library_service.add_version(ctx.db_path, m["id"], str(p2), is_final=True)
    v2 = m["versions"][-1]["id"]
    library_service.update_version(ctx.db_path, v1, {"is_final": False})
    file_indexer.sync_versions(ctx, encode_vectors=False)

    fuzzy = library_search.fuzzy_search_library(ctx, "北辰沙盘演练", source="file")
    assert all(
        it["match_kind"] != "content" for it in fuzzy["items"] if it["version_id"] == v1
    )
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert conn.execute("SELECT 1 FROM knowledge_docs WHERE version_id = ?", (v1,)).fetchone() is None
    fuzzy_v2 = library_search.fuzzy_search_library(ctx, "紫宸沙盘演练", source="file")
    assert any(it["version_id"] == v2 and it["match_kind"] in ("content", "both") for it in fuzzy_v2["items"])


def test_task_search_scope_and_status(env):
    client, ctx, _llm = env
    with engine.connection(ctx.db_path) as conn:
        conn.execute(
            "INSERT INTO records (id, kind, title, status, owner, created_at, updated_at) "
            "VALUES (901, 'task', '星穹联动排期确认', 'doing', '测试员', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO task_details (record_id, detail) VALUES (901, '星穹联动排期需提前核对依赖项')"
        )
    entity_sync.sync_entities(ctx, [("task", 901)], encode_vectors=False)

    data = _search(client, "星穹联动排期", source="task")
    items = [it for it in data["items"] if it["ref"] == "task:901"]
    assert items, data
    item = items[0]
    assert item["title"] == "星穹联动排期确认"
    assert item["status"] == "doing" and item["source_label"] == "工作项"
    assert item["is_final"] is False and item["is_latest"] is False and item["file_path"] == ""

    file_only = _search(client, "星穹联动排期", source="file")
    assert all(it["source"] == "file" for it in file_only["items"])
    assert all(it["ref"] != "task:901" for it in file_only["items"])


def test_ollama_expand_filter_pipeline_whitelist_and_more_items(env, tmp_path: Path):
    client, ctx, llm = env
    md = tmp_path / "排期规则.md"
    md.write_text("需求经过书面确认后满足排期条件，即可安排迭代开发。", encoding="utf-8")
    m1 = library_service.create_material(
        ctx.db_path, "排期管理规则", qa_enabled=False, file_paths=[str(md)]
    )
    zp = tmp_path / "项目书面确认单.zip"
    zp.write_bytes(b"PK\x03\x04\xff\xfe\x00\x80")
    m2 = library_service.create_material(
        ctx.db_path, "确认归档包", qa_enabled=False, file_paths=[str(zp)]
    )
    vid_zip = m2["versions"][0]["id"]

    llm.keywords = ["书面确认", "排期条件"]
    llm.selected = ["C999", "C2", "C2"]
    data = _search(client, "口头同意了能排期吗", source="all")

    assert "书面确认" in data["keywords"] and "排期条件" in data["keywords"]
    assert data["filter_applied"] is True and data["filter_note"] == ""
    assert data["total"] == len(data["items"]) == 1

    payload = llm.filter_payloads[-1]
    sent_cands = payload["candidates"]
    assert len(sent_cands) >= 2
    assert data["items"][0]["title"] == sent_cands[1]["title"]
    selected_key = data["items"][0]["key"]
    assert all(it["key"] != selected_key for it in data["more_items"])
    assert len(data["more_items"]) >= 1 and len(data["more_items"]) <= 20

    combined = [*data["items"], *data["more_items"]]
    zip_hits = [it for it in combined if it["version_id"] == vid_zip]
    assert zip_hits and zip_hits[0]["match_kind"] == "metadata"
    assert vid_zip != m1["versions"][0]["id"]
    cands_json_len = len(json.dumps(sent_cands, ensure_ascii=False))
    assert cands_json_len <= 2000

    filter_req = next(r for r in llm.calls if r.purpose == "library_fuzzy_filter")
    assert filter_req.max_tokens == 150 and filter_req.allow_external is False

    llm.selected = []
    empty_sel = _search(client, "口头同意了能排期吗", source="all")
    assert empty_sel["filter_applied"] is True
    assert empty_sel["items"] == [] and empty_sel["total"] == 0
    assert len(empty_sel["more_items"]) >= 1


def test_ollama_failure_degrades_to_local_recall(env, tmp_path: Path):
    client, ctx, llm = env
    md = tmp_path / "容灾审批.md"
    md.write_text("遇到星瀚容灾演练时超过十五个工作日必须由分管副总审批。", encoding="utf-8")
    m = library_service.create_material(
        ctx.db_path, "容灾审批规范", qa_enabled=False, file_paths=[str(md)]
    )
    vid = m["versions"][0]["id"]

    llm.expand_error = AiProviderError("Ollama 未启动", retryable=False)
    llm.filter_error = TimeoutError("read timed out")
    data = _search(client, "十五个工作日分管副总", source="file")

    assert data["filter_applied"] is False and data["more_items"] == []
    assert data["filter_note"] and "语义筛选" in data["filter_note"]
    assert data["keywords"] and data["total"] == len(data["items"])
    assert any(it["version_id"] == vid for it in data["items"])

    llm.filter_error = None
    llm.selected = None
    partial = _search(client, "十五个工作日分管副总", source="file")
    assert partial["filter_applied"] is True and partial["filter_note"]
    assert any(it["version_id"] == vid for it in partial["items"])


def test_real_ai_gateway_with_fake_provider_adapter(env, tmp_path: Path):
    _client, ctx, _llm = env
    md = tmp_path / "网关规则.md"
    md.write_text("星河验收门禁通过后由产品经理签字确认。", encoding="utf-8")
    m = library_service.create_material(
        ctx.db_path, "星河验收规范", qa_enabled=False, file_paths=[str(md)]
    )
    provider = FakeProvider(by_purpose={
        "library_fuzzy_expand": [{"keywords": ["验收门禁", "签字确认"]}],
        "library_fuzzy_filter": [{"selected": ["C1"]}],
    })
    data = library_search.fuzzy_search_library(
        ctx, "星河验收门禁", source="file", llm_override=provider
    )
    assert data["filter_applied"] is True and data["filter_note"] == ""
    assert "验收门禁" in data["keywords"] and data["total"] == len(data["items"]) == 1
    assert data["items"][0]["version_id"] == m["versions"][0]["id"]
    assert all(r.allow_external is False for r in provider.calls)


def test_validation_and_respect_scope_for_files_contract(env):
    _client, ctx, _llm = env
    with engine.connection(ctx.db_path) as conn:
        conn.execute(
            "INSERT INTO records (id, kind, title, status, created_at, updated_at) "
            "VALUES (902, 'task', '荧惑专项保密任务', 'todo', '2026-01-01', '2026-01-01')"
        )
    entity_sync.sync_entities(ctx, [("task", 902)], encode_vectors=False)
    with engine.connection(ctx.db_path) as conn:
        conn.execute("UPDATE knowledge_docs SET in_qa_scope = 0 WHERE origin_kind = 'task'")

    strict = qa_service.search_scoped(ctx, "荧惑专项保密任务", include_types=["task"])
    relaxed = qa_service.search_scoped(ctx, "荧惑专项保密任务", include_types=["task"], respect_scope_for_files=False)
    assert strict["items"] == [] and relaxed["items"] == []

    empty = _search(_client, "   ", source="all")
    assert empty["total"] == 0 and empty["items"] == [] and empty["query"] == ""
    assert empty["keywords"] == [] and empty["filter_applied"] is False
    assert empty["more_items"] == [] and empty["filter_note"] == ""
    resp = _client.get("/api/v2/library/search", params={"q": "词", "source": "bogus"})
    assert resp.status_code == 422
    with pytest.raises(AppError) as exc:
        library_search.fuzzy_search_library(ctx, "词", source="bogus")
    assert exc.value.code == "validation_error" and exc.value.http_status == 422

    long_q = "十五个工作日分管副总" * 20
    truncated = library_search.fuzzy_search_library(ctx, long_q, limit=500)
    assert truncated["query"] == long_q[:200]


def test_mixed_file_and_entity_tie_sort_never_raises(tmp_path, monkeypatch):
    """Regression: file sort key int vs entity sort key str used to crash on equal scores (500)."""
    from types import SimpleNamespace

    from app.bootstrap.context import AppContext
    from app.modules.library import search as lib_search
    from app.platform.db import engine
    from app.platform.db.migrate import migrate

    db = tmp_path / "tie.sqlite3"
    migrate(db)
    ctx = AppContext(db)
    fpath = tmp_path / "note.md"
    fpath.write_text("测试文本", encoding="utf-8")
    with engine.connection(ctx.db_path) as conn:
        conn.execute(
            "INSERT INTO material_item (id, title, kind, qa_enabled, version_policy, created_at, updated_at) "
            "VALUES (91, '同分资料', 'other', 1, 'all', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO material_version (id, material_id, version_label, version_seq, file_path, sha256, created_at, updated_at) "
            "VALUES (9001, 91, 'V1', 1, ?, 'abc', '2026-01-01', '2026-01-01')",
            (str(fpath),),
        )
        conn.execute(
            "INSERT INTO records (id, kind, title, status, created_at, updated_at) "
            "VALUES (777, 'task', '同分任务', 'todo', '2026-01-01', '2026-01-01')"
        )
        conn.commit()

    def fake_scoped(*a, **kw):
        return {
            "items": [
                {"origin_kind": "file", "ref": "file_version:9001", "score": 0.0, "title_exact": False, "text": "测试文本", "snippet": "测试文本"},
                {"origin_kind": "task", "ref": "task:777", "score": 0.0, "title_exact": False, "text": "同分任务内容", "snippet": "同分任务内容"},
            ],
            "mode_used": "keyword",
            "degradation_reason": None,
        }

    monkeypatch.setattr(lib_search.qa_service, "search_scoped", fake_scoped)
    monkeypatch.setattr(lib_search, "_metadata_rows", lambda *a, **kw: [])

    class FakeLLM:
        def complete_structured(self, req):
            data = {"keywords": ["测试"]} if req.purpose == "library_fuzzy_expand" else {"selected": ["C1", "C2"]}
            return SimpleNamespace(data=data)

    out = lib_search.fuzzy_search_library(ctx, "完全无直接命中的词", source="all", llm_override=FakeLLM())
    assert out["total"] == 2
    sources = {it["source"] for it in out["items"]}
    assert sources == {"file", "task"}
    ctx.close_services()

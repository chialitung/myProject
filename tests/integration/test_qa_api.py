from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.qa import router as qa_router
from app.main import create_app
from app.modules.ai.errors import AiProviderError
from app.modules.ai.providers import FakeProvider
from app.modules.knowledge import entity_sync, file_indexer, qa_service
from app.platform.db import engine


class NoVectorClient:
    model = None

    def status(self):
        return {"state": "not_installed", "configured": False, "model": None}

    def embed(self, texts, timeout=None):
        raise RuntimeError("should not embed when not_installed")

    def close(self):
        pass


@pytest.fixture
def qa_client(db_path, monkeypatch):
    def fake_get(url, timeout=None, **kwargs):
        class Resp:
            status_code = 200

            def json(self):
                return {"models": [{"name": "qwen3.5:4b"}, {"name": "qwen2.5:7b-instruct-q4_k_m"}]}

        return Resp()

    monkeypatch.setattr(qa_service.httpx, "get", fake_get)
    app = create_app(db_path, start_background=False, enable_jobs=False)
    app.include_router(qa_router)
    spa = [r for r in app.router.routes if getattr(r, "name", "") == "spa_index"]
    for r in spa:
        app.router.routes.remove(r)
    app.router.routes.extend(spa)
    with TestClient(app) as c:
        ctx = app.state.ctx
        ctx._vector_client = NoVectorClient()
        csrf = c.get("/api/v2/session")
        assert csrf.status_code == 200
        headers = {"X-CSRF-Token": csrf.json()["data"]["csrf_token"], "X-Requested-With": "XMLHttpRequest"}
        yield c, ctx, headers


def _seed_material(conn, mid: int, title: str, versions: list[tuple[int, str, int, str, Path, int]]) -> None:
    conn.execute(
        "INSERT INTO material_item (id, title, qa_enabled, version_policy, created_at, updated_at) VALUES (?, ?, 1, 'all', '2026-01-01', '2026-01-01')",
        (mid, title),
    )
    for vid, label, seq, vdate, path, is_final in versions:
        raw = path.read_bytes()
        conn.execute(
            "INSERT INTO material_version (id, material_id, version_label, version_seq, version_date, file_path, sha256, byte_size, is_final, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01', '2026-01-01')",
            (vid, mid, label, seq, vdate, str(path), hashlib.sha256(raw).hexdigest(), len(raw), is_final),
        )


def test_qa_api_scope_sync_status_and_policy_exclusion(qa_client, tmp_path):
    client, ctx, csrf_headers = qa_client
    p1 = tmp_path / "m1_v1.txt"
    p1.write_text("财务报销流程最终审批时限为五个工作日，唯一旧版词蓝莓。", encoding="utf-8")
    p2 = tmp_path / "m1_v2.txt"
    p2.write_text("财务报销流程最终审批时限为三个工作日，唯一新版词樱桃。", encoding="utf-8")
    conn = engine.connect(ctx.db_path)
    try:
        _seed_material(conn, 11, "财务报销规范", [
            (1101, "V1.0", 1, "2026-01-01", p1, 1),
            (1102, "V2.0", 2, "2026-02-01", p2, 0),
        ])
        conn.commit()
    finally:
        conn.close()

    r = client.get("/api/v2/qa/scope")
    assert r.status_code == 200 and r.json()["data"]["entity_flags"]["task"] is True

    r = client.put(
        "/api/v2/qa/scope",
        json={"entity_flags": {"task": False}, "material_ids": [11], "material_enabled": True, "version_policy": "all"},
        headers=csrf_headers,
    )
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["entity_flags"]["task"] is False and d["summary"]["enabled_versions"] == 2

    r = client.post("/api/v2/qa/index/sync", json={"full": True, "wait": True}, headers=csrf_headers)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["mode"] == "sync"
    assert r.json()["data"]["result"]["files"]["synced"] >= 2

    r_async = client.post("/api/v2/qa/index/sync", json={"full": False, "wait": False}, headers=csrf_headers)
    assert r_async.status_code == 200 and r_async.json()["data"]["mode"] == "async"
    assert r_async.json()["data"]["job_id"] and r_async.json()["data"]["status"] == "queued"

    sr_all = qa_service.search_scoped(ctx, "蓝莓", include_types=["file"])
    assert sr_all["items"] and sr_all["items"][0]["ref"] == "file_version:1101"

    # Switch to final only -> non-final removed immediately and 0 hits for its exclusive term
    r2 = client.put("/api/v2/qa/scope", json={"material_ids": [11], "version_policy": "final"}, headers=csrf_headers)
    assert r2.status_code == 200
    sr_final = qa_service.search_scoped(ctx, "樱桃", include_types=["file"])
    assert sr_final["items"] == []
    sr_final2 = qa_service.search_scoped(ctx, "蓝莓", include_types=["file"])
    assert len(sr_final2["items"]) >= 1

    st = client.get("/api/v2/qa/index/status")
    assert st.status_code == 200
    sd = st.json()["data"]
    assert sd["file_doc_count"] == 1 and sd["pending_versions"] == 0
    assert sd["file_docs"] == 1 and sd["vector_state"] == sd["vector_status"] and "vector_model" in sd
    assert sd["ollama_state"] == "ready" and sd["qa_model"] == qa_service.QA_MODEL_DEFAULT
    assert "vectorized_count" in sd and "scanned_files" in sd and "index_errors" in sd


def test_search_scoped_group_diversity_and_multi_version_current_basis(qa_client, tmp_path):
    _client, ctx, _h = qa_client
    conn = engine.connect(ctx.db_path)
    try:
        for m_idx, mid in enumerate((21, 22), start=1):
            vers = []
            for v in range(1, 4):
                p = tmp_path / f"mat{m_idx}_v{v}.txt"
                extra = f"质量门禁抽检比例规则保持一致，第{v}版补充说明{m_idx}号样本。"
                if v == 3:
                    extra += f" 最新基准条款{mid}。"
                p.write_text(extra, encoding="utf-8")
                vers.append((mid * 10 + v, f"V1.{v}", v, f"2026-0{v}-01", p, 1 if v == 1 else 0))
            _seed_material(conn, mid, f"质量门禁资料{m_idx}", vers)
        conn.execute("INSERT INTO modules (id, name) VALUES (9, '质量模块')")
        conn.execute("INSERT INTO records (id, kind, title, status, module_id, owner) VALUES (31, 'task', '质量门禁抽检规则落地', 'doing', 9, '赵六')")
        conn.execute("INSERT INTO task_details (record_id, detail) VALUES (31, '推进质量门禁抽检比例规则宣贯')")
        conn.commit()
    finally:
        conn.close()

    file_indexer.sync_versions(ctx, encode_vectors=False)
    entity_sync.sync_all_entities(ctx, encode_vectors=False)
    # Clear is_final on older versions so both materials' is_final is v1 while latest is v3
    sr = qa_service.search_scoped(ctx, "质量门禁抽检比例规则 最新基准条款21 落地", limit_groups=4, max_items=8)
    gks = {g["group_key"] for g in sr["groups"]}
    assert "material:21" in gks and "material:22" in gks
    assert any(gk.startswith("task:") or gk.startswith("requirement:") for gk in gks) or any(it["origin_kind"] == "task" for it in sr["items"])
    file_items = [it for it in sr["items"] if it["origin_kind"] == "file"]
    # Should not be flooded with 3 versions of the same material: at most 2 per material group
    for gk in ("material:21", "material:22"):
        cnt = sum(1 for it in file_items if it["group_key"] == gk)
        assert cnt <= 2
    assert any(it["is_latest"] and it["version_seq"] == 3 for it in file_items)

    # qa_enabled=False no longer excludes file body text from the index
    conn = engine.connect(ctx.db_path)
    try:
        conn.execute("UPDATE material_item SET qa_enabled = 0 WHERE id = 21")
        conn.commit()
    finally:
        conn.close()
    qa_service.update_qa_scope(ctx)
    sr_ex = qa_service.search_scoped(ctx, "最新基准条款21", include_types=["file"])
    assert any(it["ref"] == "file_version:213" for it in sr_ex["items"])


def test_ask_events_order_ref_validation_and_error_fallback(qa_client, tmp_path):
    _client, ctx, _h = qa_client
    p1 = tmp_path / "rule_v1.txt"
    p1.write_text("合同用印审批时限为三个工作日。", encoding="utf-8")
    p2 = tmp_path / "rule_v2.txt"
    p2.write_text("合同用印审批时限为五个工作日。", encoding="utf-8")
    conn = engine.connect(ctx.db_path)
    try:
        _seed_material(conn, 31, "用印审批规范", [
            (3101, "V1.0", 1, "2026-01-01", p1, 1),
            (3102, "V2.0", 2, "2026-02-01", p2, 0),
        ])
        conn.commit()
    finally:
        conn.close()
    file_indexer.sync_versions(ctx, encode_vectors=False)

    fake = FakeProvider(default={
        "conclusion": "情况说明",
        "answer": "当前为五个工作日 [ref:file_version:3102]，旧版为三个工作日 [ref:file_version:3101]，伪造 [ref:fake]",
        "evolution_summary": "由三个工作日调整为五个工作日 [ref:file_version:3101]",
        "current_basis_ref": "file_version:3102",
    })
    ctx._qa_provider_override = fake

    events = list(qa_service.ask_qa_events(ctx, "合同用印审批时限现在是多少"))
    names = [e["event"] for e in events]
    assert names == ["sources", "evolution", "done"]
    assert events[0]["data"]["items"]
    ev_groups = events[1]["data"]["groups"]
    assert any(g["group_key"] == "material:31" and len(g["nodes"]) >= 2 for g in ev_groups)

    done = events[2]["data"]
    assert done["ok"] is True
    assert "file_version:3101" in done["refs"] and "file_version:3102" in done["refs"]
    assert "fake" in done["hallucinated_refs"]
    assert "[ref:fake]" not in done["text"]
    assert done["current_basis_ref"] == "file_version:3102"
    assert fake.calls[0].purpose == "rule_qa"
    assert fake.calls[0].allow_external is False

    # Bad current_basis_ref cleared
    ctx._qa_provider_override = FakeProvider(default={
        "conclusion": "可以", "answer": "可以 [ref:file_version:3102]", "evolution_summary": "", "current_basis_ref": "bogus",
    })
    ev2 = list(qa_service.ask_qa_events(ctx, "合同用印审批时限"))
    assert ev2[-1]["data"]["current_basis_ref"] == ""
    assert ev2[-1]["data"]["conclusion"] == "可以"

    # Ollama failure -> sources emitted once, then evolution, done ok=False
    ctx._qa_provider_override = FakeProvider(default=AiProviderError("模型网络连接失败：Connection refused", retryable=False))
    ev3 = list(qa_service.ask_qa_events(ctx, "合同用印审批时限为何调整"))
    names3 = [e["event"] for e in ev3]
    assert names3.count("sources") == 1 and names3[-1] == "done"
    d3 = ev3[-1]["data"]
    assert d3["ok"] is False and d3["conclusion"] == "情况说明" and d3["error_code"]


def test_ask_api_sse_and_validation(qa_client):
    client, ctx, csrf_headers = qa_client
    ctx._qa_provider_override = FakeProvider(default={
        "conclusion": "情况说明",
        "answer": "未找到相关资料 [ref:fake]",
        "evolution_summary": "",
        "current_basis_ref": "",
    })
    resp = client.post("/api/v2/qa/ask", json={"question": "随便问一个不存在的内容"}, headers=csrf_headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers.get("cache-control") == "no-cache"
    body = resp.text
    assert "event: sources" in body and "event: evolution" in body and "event: done" in body
    done_payloads = []
    cur_event = None
    for line in body.splitlines():
        if line.startswith("event: "):
            cur_event = line[len("event: "):].strip()
        elif line.startswith("data: ") and cur_event == "done":
            done_payloads.append(json.loads(line[len("data: "):]))
    assert len(done_payloads) == 1 and done_payloads[0]["ok"] is True

    assert client.post("/api/v2/qa/ask", json={"question": "  "}, headers=csrf_headers).status_code == 422
    assert client.post("/api/v2/qa/ask", json={"question": "长" * 2001}, headers=csrf_headers).status_code == 422
    assert client.post("/api/v2/qa/ask", json={"question": "ok", "include_types": ["bad"]}, headers=csrf_headers).status_code == 422
    assert client.put("/api/v2/qa/scope", json={"version_policy": "bad"}, headers=csrf_headers).status_code == 422


def test_search_scoped_progress_includes_latest_date(qa_client):
    _c, ctx, _h = qa_client
    with engine.connection(ctx.db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO modules (id, name) VALUES (77, '联调模块')")
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, owner, created_at, updated_at) "
            "VALUES (777, 'task', '支付联调任务', 'doing', 77, '李工', '2025-01-01', '2025-01-05')"
        )
        conn.execute("INSERT INTO progress_entries (record_id, id, entry_date, body) VALUES (777, 'pa', '2025-01-02', '联调联调 环境阻塞未解决')")
        conn.execute("INSERT INTO progress_entries (record_id, id, entry_date, body) VALUES (777, 'pb', '2025-01-05', '联调已通过沙箱验收')")
        conn.commit()
    entity_sync.sync_entities(ctx, [("task", 777)], encode_vectors=False)
    sr = qa_service.search_scoped(ctx, "联调 进展", include_types=["task", "progress"], limit_groups=2, max_items=6)
    sr_ev = qa_service.build_evolution_groups(ctx, sr["groups"])
    ctx_text = qa_service.build_qa_context_text(sr, sr_ev)
    assert "最新进展（日期最大）" in ctx_text
    assert "2025-01-05" in ctx_text and "联调已通过沙箱验收" in ctx_text

from __future__ import annotations

import pytest

from app.modules.ai import prompts
from app.modules.ai.adjudicator import adjudicate_item, load_whitelist
from app.modules.ai.jsonutil import parse_llm_json, validate_schema
from app.platform.db import engine
from app.platform.db.migrate import migrate


def _walk_nodes(node, path="$"):
    if isinstance(node, dict):
        yield path, node
        for k, v in node.get("properties", {}).items():
            yield from _walk_nodes(v, f"{path}.{k}")
        if isinstance(node.get("items"), dict):
            yield from _walk_nodes(node["items"], f"{path}[]")


def test_prompt_modules_and_closed_enums():
    required = [
        "material_extract", "material_name_cluster", "material_gap_fill",
        "precheck_deep", "copilot_chat", "narrative",
    ]
    for name in required:
        mod = prompts.PROMPTS[name]
        assert isinstance(mod.PROMPT_VERSION, str) and mod.PROMPT_VERSION.strip()
        assert isinstance(mod.SCHEMA, dict) and isinstance(mod.response_schema, dict)
        for path, node in _walk_nodes(mod.SCHEMA):
            if "enum" in node:
                vals = node["enum"]
                assert isinstance(vals, list) and vals, f"{name}{path} enum empty"
                for v in vals:
                    if isinstance(v, str):
                        assert "/" not in v, f"{name}{path} 组合枚举: {v}"
    ver, sys_p, sc = prompts.get_prompt("material_extract")
    assert ver == prompts.material_extract.PROMPT_VERSION and sys_p and sc


def test_response_parser_syntax_only_and_bad_json():
    obj, rep = parse_llm_json('{"items": [1, 2]}')
    assert obj == {"items": [1, 2]} and rep is False
    obj2, rep2 = parse_llm_json('好的，结果如下：\n```json\n{"items": [{"a": 1}],}\n```\n以上。')
    assert obj2 == {"items": [{"a": 1}]} and rep2 is True
    obj3, rep3 = parse_llm_json('{"items": ["x"]} trailing note')
    assert obj3 == {"items": ["x"]} and rep3 is True
    with pytest.raises(ValueError):
        parse_llm_json("完全不是 JSON")


def test_validate_schema_type_strictness():
    schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
    assert validate_schema({"n": True}, schema) != []  # bool is not integer
    assert validate_schema({"n": 3}, schema) == []
    assert validate_schema({}, schema) != []


def test_per_item_isolation_20_items_3_bad_types(db_path):
    src = "\n".join(f"第{i}项任务由张三在7天内完成开发并测试。" for i in range(20))
    items = [
        {"title": f"任务{i}", "kind": "task", "evidence_quote": f"第{i}项任务由张三在7天内完成开发并测试。"}
        for i in range(20)
    ]
    items[3]["kind"] = "沟通/决策"
    items[10]["title"] = {"nested": "wrong type"}
    items[15]["module_id"] = "not-a-number"

    wl_conn = engine.connect(db_path)
    wl = load_whitelist(wl_conn)
    wl_conn.close()
    out = [adjudicate_item(it, source_text=src, whitelist=wl) for it in items]
    good_surviving = sum(1 for c in out if c["status"] in ("accepted", "needs_review"))
    assert good_surviving >= 19  # only bad ones non-accepted, all present in needs_review too
    assert all(c["status"] in ("accepted", "needs_review") for c in out)
    assert out[3]["data"].get("kind") is None and "invalid_enum" in out[3]["reason_codes"]
    assert out[10]["data"].get("title") is None and "invalid_field_type" in out[10]["reason_codes"]
    assert "invalid_field_type" in out[15]["reason_codes"]


def test_v002_migration_tables_fk_indexes_and_idempotent(tmp_path):
    db = tmp_path / "db" / "board.sqlite3"
    v = migrate(db)
    assert v >= 2 and migrate(db) == v
    conn = engine.connect(db)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for t in (
            "ai_usage_ledger", "ai_cache", "ai_job_steps", "ai_job_budgets",
            "knowledge_docs", "knowledge_doc_texts", "knowledge_chunks", "knowledge_fts",
            "knowledge_meta", "knowledge_vector_state",
        ):
            assert t in names, t
        assert conn.execute("SELECT value FROM knowledge_meta WHERE key='active_generation'").fetchone()[0] == "1"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        fks = conn.execute("PRAGMA foreign_key_list(knowledge_chunks)").fetchall()
        assert any(r[2] == "knowledge_docs" for r in fks)
        # FK enforced
        with pytest.raises(Exception):
            conn.execute("INSERT INTO knowledge_chunks (id, doc_id, seq, text, sha256, generation) VALUES ('x', 'no-doc', 0, 't', 's', 1)")
        conn.execute("INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES ('支付网关超时故障排查', 'c1', 1)")
        assert conn.execute("SELECT chunk_id FROM knowledge_fts WHERE knowledge_fts MATCH ?", ("支付网关",)).fetchone()[0] == "c1"
        with pytest.raises(Exception):
            conn.execute("INSERT INTO ai_usage_ledger (id, provider, model, purpose, status, created_at, updated_at) VALUES ('b', 'p', 'm', 'x', 'bad_status', 't', 't')")
    finally:
        conn.close()

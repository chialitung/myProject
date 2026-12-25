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


def test_v5_and_v4_prompt_fields_and_legacy_evidence_quote_offset():
    from app.modules.ai.prompts import material_extract

    assert material_extract.PROMPT_VERSION == "material_extract.v5"
    assert material_extract.V4_PROMPT_VERSION == "material_extract.v4"
    assert material_extract.ENUM_KINDS == ["requirement", "task", "risk", "agenda"]
    minimal_props = material_extract.ITEM_SCHEMA["properties"]
    assert set(minimal_props) == {"kind", "title", "quotes", "temporal", "certainty", "fact_role"}
    props = material_extract.V4_ITEM_SCHEMA["properties"]
    for key in (
        "evidences", "evidence_quote", "operation", "origin", "certainty",
        "statement", "user_story", "acceptance_criteria", "priority", "target_requirement_id",
        "event", "cause", "impact", "trigger", "mitigation", "review_date",
    ):
        assert key in props

    chunk = "张三需在7天内完成支付接口联调并提交报告。"
    quote = "张三需在7天内完成支付接口联调"
    full_text = "前导背景段落占位内容二十个字以内填充。" + chunk
    abs_offset = full_text.index(chunk)
    c = adjudicate_item(
        {"title": "完成支付接口联调", "kind": "task", "evidence_quote": quote},
        source_text=chunk,
        abs_offset=abs_offset,
    )
    assert c["status"] == "accepted" and c["default_selected"] is True
    assert c["operation"] == "create" and c["origin"] == "explicit" and c["certainty"] == "confirmed"
    assert len(c["evidences"]) == 1
    ev = c["evidences"][0]
    assert ev["evidence_id"] and ev["verified"] is True
    assert ev["start"] == abs_offset + chunk.index(quote)
    assert ev["end"] == ev["start"] + len(quote)
    assert full_text[ev["start"] : ev["end"]] == quote
    assert c["evidence_start"] == ev["start"] and c["evidence_end"] == ev["end"]


def test_v4_multi_evidence_independent_locate_and_evidence_ids():
    chunk = "第一句：张三需在5天内完成开发。第二句：预算20万元。第三句：李四负责验收。"
    prefix = "前面还有一段别的材料内容。" * 3
    abs_offset = len(prefix)
    full_text = prefix + chunk
    c = adjudicate_item(
        {
            "title": "支付开发与预算验收",
            "kind": "task",
            "evidences": [
                {"quote": "张三需在5天内完成开发", "evidence_id": "model-injected"},
                "预算20万元",
            ],
            "evidence_quote": "李四负责验收",
        },
        source_text=chunk,
        abs_offset=abs_offset,
    )
    assert len(c["evidences"]) == 3
    ids = [ev["evidence_id"] for ev in c["evidences"]]
    assert all(ids) and len(set(ids)) == 3 and "model-injected" not in ids
    for ev in c["evidences"]:
        assert ev["verified"] is True
        assert full_text[ev["start"] : ev["end"]] == ev["quote"]
        assert ev["start"] >= abs_offset
    assert c["status"] == "accepted"

    mixed = adjudicate_item(
        {
            "title": "部分证据不可定位",
            "kind": "task",
            "evidences": ["张三需在5天内完成开发", "这句是编造的证据不在原文里"],
        },
        source_text=chunk,
    )
    assert mixed["status"] == "needs_review" and mixed["default_selected"] is False
    assert "evidence_not_found" in mixed["reason_codes"]
    assert mixed["evidences"][0]["verified"] is True
    assert mixed["evidences"][1]["verified"] is False and mixed["evidences"][1]["start"] is None
    assert mixed["evidence_start"] == mixed["evidences"][0]["start"]


def test_requested_kinds_hard_filter_and_recursive_item_schema():
    src = "系统需支持高并发数据导出功能。导出接口响应可能超时影响用户体验。"
    task_c = adjudicate_item(
        {"title": "支持高并发数据导出", "kind": "task", "evidence_quote": "系统需支持高并发数据导出功能"},
        source_text=src,
        requested_kinds=["risk"],
    )
    assert task_c["status"] == "rejected" and task_c["filtered_out"] is True
    assert task_c["default_selected"] is False and "kind_not_requested" in task_c["reason_codes"]

    risk_c = adjudicate_item(
        {"title": "导出接口超时风险", "kind": "risk", "evidence_quote": "导出接口响应可能超时"},
        source_text=src,
        requested_kinds=["risk"],
    )
    assert risk_c["filtered_out"] is False and risk_c["status"] == "accepted"

    messy = adjudicate_item(
        {
            "title": "递归校验需求",
            "kind": "requirement",
            "statement": "支持导出",
            "acceptance_criteria": ["响应小于1秒", 42],
            "open_questions": "不是数组",
            "operation": "replace",
            "origin": "guessed",
            "certainty": "sure",
            "evidences": [{"quote": 123}],
            "evidence_quote": "系统需支持高并发数据导出功能",
        },
        source_text=src,
    )
    assert "invalid_field_type" in messy["reason_codes"]
    assert "invalid_enum" in messy["reason_codes"]
    assert messy["data"]["acceptance_criteria"] == ["响应小于1秒"]
    assert messy["data"]["open_questions"] is None
    assert messy["operation"] == "create" and messy["origin"] == "explicit" and messy["certainty"] == "confirmed"


def test_inferred_risk_and_requirement_update_default_unselected():
    wl = {
        "requirement_ids": {"REQ-1"}, "record_ids": set(), "module_ids": set(),
        "stage_ids": set(), "allowed_prefixes": {"requirement", "task", "risk", "agenda", "module", "stage"},
    }
    src = "系统需支持批量导入功能，目标10秒内完成。导入接口在高并发下可能超时。"
    called_kinds = []

    def fake_precheck(kind, data):
        called_kinds.append(kind)
        return {"issues": [{"severity": "error", "code": "x", "message": "非记录对象不应进记录预检"}]}

    inferred = adjudicate_item(
        {"title": "导入超时风险", "kind": "risk", "origin": "inferred", "evidence_quote": "导入接口在高并发下可能超时"},
        source_text=src,
        precheck_fn=fake_precheck,
    )
    assert inferred["default_selected"] is False and inferred["status"] == "needs_review"
    assert "manual_confirmation_required" in inferred["reason_codes"]

    req_update = adjudicate_item(
        {
            "title": "批量导入需求更新", "kind": "requirement", "operation": "update",
            "target_requirement_id": "REQ-1", "statement": "支持批量导入",
            "priority": "P1", "acceptance_criteria": ["10秒内完成"],
            "evidences": ["系统需支持批量导入功能，目标10秒内完成。"],
        },
        source_text=src,
        whitelist=wl,
        precheck_fn=fake_precheck,
    )
    assert req_update["kind"] == "requirement"
    assert req_update["default_selected"] is False and req_update["status"] == "needs_review"
    assert req_update["data"]["target_requirement_id"] == "REQ-1"
    assert req_update["data"]["priority"] == "P1"

    req_create = adjudicate_item(
        {
            "title": "批量导入需求", "kind": "requirement", "operation": "create", "requester": "王五",
            "statement": "支持批量导入", "evidences": ["系统需支持批量导入功能"],
        },
        source_text=src,
        precheck_fn=fake_precheck,
    )
    assert req_create["status"] == "accepted" and req_create["default_selected"] is True
    assert "requirement" not in called_kinds  # requirement 不走 task/risk/agenda 记录预检


def test_v4_requirement_requester_and_proposed_at_rules():
    from app.modules.ai.prompts import material_extract

    props = material_extract.V4_ITEM_SCHEMA["properties"]
    assert "requester" in props and "proposed_at" in props
    src = "提出人王五要求系统支持批量导出，须在10秒内完成。"

    missing = adjudicate_item(
        {"title": "批量导出需求", "kind": "requirement", "operation": "create", "statement": "支持批量导出", "evidence_quote": "系统支持批量导出"},
        source_text=src,
    )
    assert missing["status"] == "needs_review" and missing["default_selected"] is False
    assert "missing_requester" in missing["reason_codes"]

    ok = adjudicate_item(
        {
            "title": "批量导出需求", "kind": "requirement", "operation": "create",
            "requester": "王五", "proposed_at": "2026-12-24T09:30:00", "statement": "支持批量导出",
            "evidence_quote": "王五要求系统支持批量导出",
        },
        source_text=src,
    )
    assert ok["data"]["requester"] == "王五" and ok["data"]["proposed_at"] == "2026-12-24"
    assert "missing_requester" not in ok["reason_codes"] and ok["status"] == "accepted"

    bad_day = adjudicate_item(
        {
            "title": "批量导出需求", "kind": "requirement", "requester": "王五",
            "proposed_at": "2026-02-30", "evidence_quote": "王五要求系统支持批量导出",
        },
        source_text=src,
    )
    assert bad_day["data"]["proposed_at"] is None and "invalid_date" in bad_day["reason_codes"]
    assert bad_day["status"] == "needs_review" and bad_day["default_selected"] is False

    for op in ("update", "link"):
        c = adjudicate_item(
            {
                "title": "更新或关联需求", "kind": "requirement", "operation": op,
                "target_requirement_id": "Q1", "evidence_quote": "王五要求系统支持批量导出",
            },
            source_text=src,
        )
        assert "missing_requester" not in c["reason_codes"] and c["default_selected"] is False

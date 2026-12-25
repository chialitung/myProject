from __future__ import annotations

import inspect

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_v5 import apply_chunk_relevance
from app.modules.ai.pipeline.material import chunk_material, run_material_pipeline
from app.modules.ai.providers import RawProviderResponse
from app.platform.config import paths_for_db
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def ctx(db_path):
    with UnitOfWork(db_path) as uow:
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute(
            "INSERT INTO stages (id, module_id, seq, stage_key, name, order_no) "
            "VALUES (1, 1, 1, 'dev', '开发实施', 1)"
        )
    app_ctx = AppContext(db_path)
    yield app_ctx
    app_ctx.close_services()


def _gw(ctx, fp: FakeProvider) -> AiGateway:
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)


def _lines(n: int) -> list[str]:
    return [f"材料片段{i}用于验证相关性分类与缺失恢复处理逻辑" for i in range(n)]


def test_relevance_length_empty_retry_and_default_batch_size(ctx):
    sig = inspect.signature(run_material_pipeline)
    assert sig.parameters["relevance_batch_size"].default == 8
    assert sig.parameters["relevance_policy"].default == "advisory"
    lines = _lines(10)
    text = "\n\n".join(lines)
    chunks = chunk_material(text, max_chars=18)
    assert len(chunks) == 10
    batch_sizes: list[int] = []
    initial_batch_sizes: list[int] = []
    extract_bodies: list[str] = []

    def relevance(req):
        items = req.user_payload["items"]
        batch_sizes.append(len(items))
        if not req.user_payload.get("format_retry"):
            initial_batch_sizes.append(len(items))
        assert req.max_tokens >= 2048
        assert req.timeout_s >= 30.0
        if not req.user_payload.get("format_retry") and len(items) == 8:
            return RawProviderResponse(text='{"items":[{"chunk_index":', finish_reason="length")
        cat = "action" if items[0]["chunk_index"] == 0 else "general_information"
        pip = cat == "action"
        return {
            "items": [
                {"chunk_index": x["chunk_index"], "categories": [cat], "project_item_present": pip, "confidence": 0.95}
                for x in items
            ]
        }

    def extract(req):
        body = req.user_payload["text"]
        extract_bodies.append(body)
        return {"items": [{"kind": "task", "title": body[:12], "quotes": [body[:16]]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=18, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert initial_batch_sizes == [8, 2]
    assert sorted(batch_sizes) == [2, 8, 8]
    rel = res["relevance"]
    assert rel["retries"] == 1 and rel["incomplete"] == 0 and rel["unclassified_kept"] == 0
    assert rel["kept"] == 8 and rel["filtered_out"] == 2 and len(extract_bodies) == 8
    assert rel["llm_calls"] == 3
    assert {b[:10] for b in extract_bodies} == {c.text[:10] for c in chunks[:8]}


def test_partial_labels_retry_only_missing_and_unclassified_kept(ctx):
    lines = _lines(5)
    text = "\n\n".join(lines)
    extract_bodies: list[str] = []
    retry_payload_sizes: list[int] = []

    def relevance(req):
        items = req.user_payload["items"]
        if req.user_payload.get("format_retry"):
            retry_payload_sizes.append(len(items))
            assert [x["chunk_index"] for x in items] == [3, 4]
            return {"items": [{
                "chunk_index": 3, "categories": ["new_requirement"], "project_item_present": True, "confidence": 0.9,
            }]}
        assert [x["chunk_index"] for x in items] == [0, 1, 2, 3, 4]
        return {"items": [
            {"chunk_index": 0, "categories": ["action"], "project_item_present": True, "confidence": 0.9},
            {"chunk_index": 1, "categories": ["general_information"], "project_item_present": False, "confidence": 0.9},
            {"chunk_index": 2, "categories": ["completed_progress"], "project_item_present": False, "confidence": 0.9},
        ]}

    def extract(req):
        body = req.user_payload["text"]
        extract_bodies.append(body)
        return {"items": [{"kind": "task", "title": body[:12], "quotes": [body[:16]]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=18, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert retry_payload_sizes == [2]
    rel = res["relevance"]
    assert rel["retries"] == 1 and rel["incomplete"] == 1 and rel["unclassified_kept"] == 1
    assert rel["filtered_out"] == 2 and rel["kept"] == 3
    unclassified = [c for c in rel["chunks"] if c["category"] == "unclassified"]
    assert len(unclassified) == 1 and unclassified[0]["chunk_index"] == 4 and unclassified[0]["keep"] is True
    assert {b[:10] for b in extract_bodies} == {lines[i][:10] for i in (0, 3, 4)}


def test_retry_still_length_keeps_all_unclassified_for_extraction(ctx):
    lines = _lines(3)
    text = "\n\n".join(lines)
    extract_bodies: list[str] = []

    def relevance(_req):
        return RawProviderResponse(text="", finish_reason="length")

    def extract(req):
        body = req.user_payload["text"]
        extract_bodies.append(body)
        return {"items": [{"kind": "task", "title": body[:12], "quotes": [body[:16]]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=18, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    rel = res["relevance"]
    assert rel["retries"] == 1 and rel["incomplete"] == 3 and rel["unclassified_kept"] == 3
    assert rel["kept"] == 3 and rel["filtered_out"] == 0 and len(extract_bodies) == 3
    assert len(res["candidates"]) == 3


@pytest.mark.parametrize("root_key", ["chunks", "results"])
def test_chunks_and_results_root_keys_parsed(ctx, root_key):
    lines = ["背景闲聊内容仅供热身阅读没有行动指向。", "张三需在5天内完成接口联调并提交报告。"]
    text = "\n\n".join(lines)
    extract_bodies: list[str] = []

    def relevance(req):
        return {root_key: [
            {"chunk_index": 0, "category": "general_information", "project_item_present": False, "confidence": 0.9},
            {"chunk_index": 1, "category": "action"},
        ]}

    def extract(req):
        extract_bodies.append(req.user_payload["text"])
        return {"items": [{"kind": "task", "title": "接口联调", "quotes": [lines[1][:16]]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=200, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert res["relevance"]["retries"] == 0 and res["relevance"]["incomplete"] == 0
    assert res["relevance"]["kept"] == 1 and len(extract_bodies) == 1


def test_pure_missing_labels_are_unclassified_not_rule_filtered():
    chunks = [{"index": 0, "text": "张三需在5天内完成接口联调"}, {"index": 1, "text": "普通闲聊背景介绍"}]
    kept, info = apply_chunk_relevance(chunks, {}, relevance_policy="strict")
    assert len(kept) == 2 and info["unclassified_kept"] == 2 and info["rule_fallback"] == 0


def test_multilabel_mixed_keep_pure_capability_filter_and_fail_open():
    chunks = [
        {"index": 0, "text": "平台已支持单点登录，客户同时要求新增审计导出功能"},
        {"index": 1, "text": "行业趋势介绍后，团队需安排权限核对行动"},
        {"index": 2, "text": "我方平台已具备成熟报表能力，开箱即用"},
        {"index": 3, "text": "缺置信度的非项目标签文本"},
        {"index": 4, "text": "低置信度一般背景说明"},
        {"index": 5, "text": "缺项目布尔字段的一般标签"},
    ]
    labels = {
        0: {"categories": ["existing_capability", "new_requirement"], "project_item_present": True, "confidence": 0.92},
        1: {"categories": ["general_information", "action"], "project_item_present": True, "confidence": 0.88},
        2: {"categories": ["existing_capability"], "project_item_present": False, "confidence": 0.97},
        3: {"categories": ["existing_capability"], "project_item_present": False},
        4: {"categories": ["general_information"], "project_item_present": False, "confidence": 0.3},
        5: {"categories": ["general_information"], "confidence": 0.99},
    }
    kept, info = apply_chunk_relevance(chunks, labels, relevance_policy="strict")
    assert [c["index"] for c in kept] == [0, 1, 3, 4, 5]
    assert info["mixed_chunks"] == 2 and info["soft_kept"] == 3
    by_idx = {c["chunk_index"]: c for c in info["chunks"]}
    assert by_idx[0]["keep"] and by_idx[0]["mixed"] and len(by_idx[0]["categories"]) == 2
    assert not by_idx[2]["keep"] and by_idx[2]["project_item_present"] is False


def test_legacy_category_schema_compatible_and_missing_confidence_fail_open():
    chunks = [{"index": 0, "text": "普通文本"}, {"index": 1, "text": "普通背景"}, {"index": 2, "text": "纯能力描述"}]
    kept, info = apply_chunk_relevance(chunks, {
        0: {"category": "action"},
        1: "new_requirement",
        2: {"category": "general_information"},
    }, relevance_policy="strict")
    assert len(kept) == 3 and info["filtered_out"] == 0 and info["soft_kept"] == 1
    kept2, _ = apply_chunk_relevance(
        [{"index": 0, "text": "无置信度但模型判非项目"}],
        {0: {"categories": ["existing_capability"], "project_item_present": False}},
        relevance_policy="strict",
    )
    assert len(kept2) == 1


def test_relevance_labels_injected_into_extract_document_context(ctx):
    lines = [
        "平台已支持单点登录且客户要求增加批量审计导出能力。",
        "我方平台已具备成熟权限管理产品能力，开箱即用。",
        "李四需在本周五前完成权限矩阵核对并提交结果。",
    ]
    text = "\n\n".join(lines)
    doc_contexts = []

    def relevance(_req):
        return {"items": [
            {
                "chunk_index": 0,
                "categories": ["existing_capability", "new_requirement"],
                "project_item_present": True,
                "confidence": 0.93,
            },
            {
                "chunk_index": 1,
                "categories": ["existing_capability"],
                "project_item_present": False,
                "confidence": 0.98,
            },
            {"chunk_index": 2, "category": "action"},
        ]}

    def extract(req):
        ctx_data = req.user_payload["document_context"]
        doc_contexts.append(ctx_data)
        body = req.user_payload["text"]
        quote = lines[2][:16] if "权限矩阵" in body else "客户要求增加批量审计导出能力"
        return {"items": [{
            "kind": "requirement" if "审计导出" in quote else "task",
            "title": "审计导出" if "审计导出" in quote else "权限矩阵核对",
            "quotes": [quote], "fact_role": "new_requirement",
        }]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=18, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert len(doc_contexts) == 2 and res["relevance"]["mixed_chunks"] == 1
    rel0 = next(dc["relevance"] for dc in doc_contexts if dc["relevance"].get("project_item_present") is True)
    rel_legacy = next(dc["relevance"] for dc in doc_contexts if "relevance" in dc and dc["relevance"].get("project_item_present") is None)
    assert set(rel0["categories"]) == {"existing_capability", "new_requirement"}
    assert rel0["project_item_present"] is True and rel0["confidence"] == 0.93
    assert rel_legacy["categories"] == ["action"]
    assert all("relevance" in c.user_payload["document_context"] and "仅供参考" in c.system_prompt for c in fp.calls if c.purpose == "material_extract")


def test_default_advisory_keeps_all_zero_relevance_calls_and_strict_filters(ctx):
    lines = [
        "平台已支持单点登录，客户同时要求新增审计导出约束。",
        "我方平台已具备成熟权限管理产品能力，开箱即用。",
        "一般行业背景闲聊介绍，没有当前项目事项。",
        "王五需在下周三前完成权限核对并提交记录。",
    ]
    text = "\n\n".join(lines)
    extract_bodies: list[str] = []

    def relevance_must_not_run(_req):
        raise AssertionError("advisory default must not call relevance LLM")

    def extract(req):
        body = req.user_payload["text"]
        extract_bodies.append(body)
        return {"items": [{"kind": "task", "title": body[:10], "quotes": [body[:16]]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance_must_not_run, "material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), chunk_chars=18,
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    rel = res["relevance"]
    assert res["relevance_policy"] == "advisory" and rel["policy"] == "advisory" and rel["advisory"] is True
    assert rel["kept"] == rel["total"] == rel["advisory_kept"] == 4
    assert rel["filtered_out"] == 0 and rel["llm_calls"] == 0 and rel["batches"] == 0
    assert not [c for c in fp.calls if c.purpose == "material_relevance"]
    assert len(extract_bodies) == 4 and len(res["candidates"]) == 4
    extract_ctxs = [c.user_payload["document_context"] for c in fp.calls if c.purpose == "material_extract"]
    assert all(dc["relevance_policy"] == "advisory" and dc["relevance"]["categories"] for dc in extract_ctxs)

    strict_fp = FakeProvider(by_purpose={
        "material_relevance": {
            "items": [
                {"chunk_index": 0, "categories": ["existing_capability", "new_requirement"], "project_item_present": True, "confidence": 0.95},
                {"chunk_index": 1, "categories": ["existing_capability"], "project_item_present": False, "confidence": 0.98},
                {"chunk_index": 2, "categories": ["general_information"], "project_item_present": False, "confidence": 0.98},
                {"chunk_index": 3, "categories": ["action"], "project_item_present": True, "confidence": 0.95},
            ]
        },
        "material_extract": extract,
    })
    extract_bodies.clear()
    s_res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, strict_fp), chunk_chars=18, relevance_policy="strict",
        do_enrich=False, do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert s_res["relevance"]["policy"] == "strict" and s_res["relevance"]["llm_calls"] == 1
    assert s_res["relevance"]["kept"] == 2 and s_res["relevance"]["filtered_out"] == 2
    assert {b[:10] for b in extract_bodies} == {lines[0][:10], lines[3][:10]}


def test_existing_policy_constraint_extracted_as_requirement(ctx):
    quote = "根据现行OPR数据分级政策，本项目所有导出报表必须加密存储并通过权限复核"
    text = f"{quote}。"

    def extract(req):
        assert "现有政策/流程" in req.system_prompt and "仅供参考" in req.system_prompt
        assert req.user_payload["document_context"]["relevance_policy"] == "advisory"
        return {"items": [{
            "kind": "requirement", "title": "导出报表加密与权限复核约束", "quotes": [quote],
            "temporal": "present", "certainty": "confirmed", "fact_role": "new_requirement",
            "requester": "数据治理部",
        }]}

    fp = FakeProvider(by_purpose={"material_extract": extract})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), do_enrich=False,
        do_gap_fill=False, do_merge_review=False, do_link_extract=False, do_cluster_naming=False,
    )
    assert res["counts"]["total"] == 1 and res["counts"]["accepted"] == 1
    c = res["candidates"][0]
    assert c["kind"] == "requirement" and c["origin"] == "explicit" and c["status"] == "accepted"
    assert res["text"][c["evidence_start"]:c["evidence_end"]] == quote

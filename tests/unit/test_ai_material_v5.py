from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.adjudicator import adjudicate_item
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_v5 import (
    apply_chunk_relevance,
    apply_material_enrich,
    deterministic_dedup,
    triage_document,
)
from app.modules.ai.pipeline.material import assign_clusters, run_material_pipeline
from app.modules.ai.prompts import material_extract
from app.modules.ai.prompts.material_extract import SCHEMA as V5_SCHEMA
from app.platform.config import paths_for_db
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def material_ctx(db_path):
    with UnitOfWork(db_path) as uow:
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute(
            "INSERT INTO stages (id, module_id, seq, stage_key, name, order_no) "
            "VALUES (1, 1, 1, 'dev', '开发实施', 1)"
        )
    ctx = AppContext(db_path)
    yield ctx
    ctx.close_services()


def _gw(db_path, fp: FakeProvider) -> AiGateway:
    return AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)


def _run(ctx, text: str, fp: FakeProvider, **kwargs: Any) -> dict:
    options = {"do_cluster_naming": False, "do_link_extract": False}
    options.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx.db_path, fp), **options)


def test_knowledge_sharing_balanced_summary_only_and_overrides(material_ctx):
    text = (
        "各位 HR 朋友，欢迎参加今天的知识分享。掌声有请专家带来培训方法论与最佳实践分享，"
        "本课程包含大量案例和经验分享，讲师会介绍课程框架。"
    )
    calls: list[str] = []

    def extract(req):
        calls.append(req.purpose)
        return {"items": [{"kind": "task", "title": "误抽任务", "quotes": ["专家带来培训方法论"]}]}

    fp = FakeProvider(by_purpose={"material_extract": extract})
    res = _run(material_ctx, text, fp)
    assert res["triage"]["document_type"] == "knowledge_sharing"
    assert res["triage"]["extract_enabled"] is False
    assert res["candidates"] == [] and res["counts"]["total"] == 0
    assert res["document_summary"] and res["triage"]["document_summary"] == res["document_summary"]
    assert res["enrich"]["attempted"] is False
    assert calls == [] and fp.call_count == 0

    forced = _run(material_ctx, text, fp, force_extract=True, do_enrich=False)
    assert len(forced["candidates"]) == 1 and forced["triage"]["force_extract"] is True
    assert any(c.purpose == "material_extract" for c in fp.calls)

    fp2 = FakeProvider(by_purpose={"material_extract": extract})
    explicit_type = _run(material_ctx, text, fp2, document_type="通用", do_enrich=False)
    assert explicit_type["triage"]["document_type"] == "general"
    assert len(explicit_type["candidates"]) == 1
    assert triage_document(text, "知识分享")["extract_enabled"] is False


def test_bid_distinguishes_client_new_requirement_and_vendor_capability(material_ctx):
    text = (
        "德勤项目述标材料。客户要求支持多因素认证。"
        "我方平台已支持单点登录。现有产品已支持报表导出。"
        "团队已完成历史数据迁移。行业观点认为未来管理很重要。接口可能超时影响验收。"
    )
    extract_calls = []

    def extract(req):
        extract_calls.append(req)
        return {"items": [
            {
                "kind": "requirement", "title": "支持多因素认证", "quotes": ["客户要求支持多因素认证"],
                "temporal": "future", "certainty": "confirmed", "fact_role": "new_requirement",
                "origin": "inferred",
            },
            {
                "kind": "requirement", "title": "单点登录", "quotes": ["我方平台已支持单点登录"],
                "temporal": "present", "certainty": "confirmed", "fact_role": "existing_capability",
            },
            {
                "kind": "requirement", "title": "报表导出", "quotes": ["现有产品已支持报表导出"],
                "temporal": "present", "certainty": "confirmed",
            },
            {
                "kind": "task", "title": "完成历史数据迁移", "quotes": ["团队已完成历史数据迁移"],
                "temporal": "past", "certainty": "confirmed", "fact_role": "completed_progress",
            },
            {
                "kind": "risk", "title": "未来管理观点风险", "quotes": ["行业观点认为未来管理很重要"],
                "temporal": "present", "certainty": "confirmed", "fact_role": "general_information",
            },
            {
                "kind": "risk", "title": "接口超时风险", "quotes": ["接口可能超时影响验收"],
                "temporal": "future", "certainty": "suspected", "fact_role": "explicit_risk",
            },
        ]}

    def enrich(req):
        assert len(req.user_payload["candidates"]) <= 10
        out = []
        for item in req.user_payload["candidates"]:
            if item["kind"] == "requirement":
                out.append({"candidate_id": item["candidate_id"], "requester": "客户张三", "statement": item["title"]})
        return {"items": out}

    fp = FakeProvider(by_purpose={"material_extract": extract, "material_enrich": enrich})
    res = _run(material_ctx, text, fp, document_type="述标", force_extract=True)
    titles = {c["title"] for c in res["candidates"]}
    assert "单点登录" not in titles and "报表导出" not in titles
    assert "完成历史数据迁移" not in titles and "未来管理观点风险" not in titles
    assert {"支持多因素认证", "接口超时风险"} <= titles
    req_cand = next(c for c in res["candidates"] if c["title"] == "支持多因素认证")
    assert req_cand["origin"] == "explicit" and req_cand["status"] == "accepted"
    assert req_cand["data"]["requester"] == "客户张三"
    assert extract_calls and all("客户" in c.system_prompt and "既有能力" in c.system_prompt for c in extract_calls)
    assert all(c.user_payload["document_context"]["document_type"] == "bid" for c in extract_calls)


def test_chunk_relevance_categories_and_high_signal_fallback():
    chunks = [
        {"index": 0, "text": "张三需在5天内完成支付接口联调"},
        {"index": 1, "text": "今天天气晴朗，大家交流很轻松。"},
        {"index": 2, "text": "模块A已完成上线并交付客户使用"},
        {"index": 3, "text": "客户明确要求必须支持审计导出功能"},
        {"index": 4, "text": "平台已支持多租户隔离能力"},
    ]
    labels = {
        0: {"categories": ["action"], "project_item_present": True, "confidence": 0.95},
        1: {"categories": ["general_information"], "project_item_present": False, "confidence": 0.95},
        2: {"categories": ["completed_progress"], "project_item_present": False, "confidence": 0.95},
        3: {"categories": ["general_information"], "project_item_present": False, "confidence": 0.95},
        4: {"categories": ["existing_capability"], "project_item_present": False, "confidence": 0.95},
    }
    kept, info = apply_chunk_relevance(chunks, labels, relevance_policy="strict")
    assert [c["index"] for c in kept] == [0, 3]
    assert info["high_signal_kept"] == 1 and info["filtered_out"] == 3
    high = next(c for c in info["chunks"] if c["chunk_index"] == 3)
    assert high["high_signal_fallback"] is True and high["keep"] is True

    high_recall_kept, hr_info = apply_chunk_relevance(chunks, labels, extraction_mode="high_recall")
    assert len(high_recall_kept) == len(chunks) and hr_info["skipped"] is True


def test_balanced_relevance_batches_reduce_extraction_calls(material_ctx):
    sentences = [
        "背景介绍第一部分主要回顾行业历史和一般概念说明。",
        "张三需在5天内完成支付网关接口联调并提交记录。",
        "第二部分继续介绍行业术语和基础培训概念知识。",
        "客户明确要求必须支持批量导出权限控制功能。",
        "平台已支持单点登录和基础权限配置能力。",
        "模块B已完成部署上线并通过客户验收确认。",
    ]
    text = "\n\n".join(sentences)
    seen_indices: list[int] = []

    def relevance(req):
        items = req.user_payload["items"]
        assert len(items) <= 2
        for item in items:
            seen_indices.append(item["chunk_index"])
        out = []
        for item in items:
            idx = item["chunk_index"]
            cat = "action" if idx in (1, 3) else ("new_requirement" if idx == 4 else "general_information")
            out.append({
                "chunk_index": idx, "categories": [cat], "category": cat,
                "project_item_present": cat != "general_information", "confidence": 0.9,
            })
        return {"items": out}

    def extract(req):
        body = req.user_payload["text"]
        quote = next((s for s in sentences if s[:8] in body), body[:16])
        return {"items": [{"kind": "task", "title": quote[:10], "quotes": [quote]}]}

    fp = FakeProvider(by_purpose={"material_relevance": relevance, "material_extract": extract})
    res = _run(material_ctx, text, fp, chunk_chars=28, relevance_batch_size=2, relevance_policy="strict", do_enrich=False, do_merge_review=False)
    assert len(seen_indices) == res["relevance"]["total"]
    assert res["relevance"]["batches"] == res["relevance"]["llm_calls"]
    extract_reqs = [c for c in fp.calls if c.purpose == "material_extract"]
    assert 0 < len(extract_reqs) < res["relevance"]["total"]
    assert len(extract_reqs) == res["relevance"]["kept"] == 3


def test_minimal_schema_offsets_and_v4_input_compatibility(material_ctx):
    assert material_extract.PROMPT_VERSION == "material_extract.v5"
    assert set(material_extract.ITEM_SCHEMA["properties"]) == {
        "kind", "title", "quotes", "temporal", "certainty", "fact_role",
    }
    assert set(V5_SCHEMA["properties"]) == {"items"}
    for key in ("evidence_quote", "evidences", "owner", "requester"):
        assert key in material_extract.V4_ITEM_SCHEMA["properties"]

    body = "张三需在5天内完成支付接口联调并提交报告。"
    prefix = "前置背景说明段落，仅用于偏移定位。"
    c = adjudicate_item(
        {
            "kind": "task", "title": "支付接口联调", "quotes": [body],
            "temporal": "future", "certainty": "confirmed", "fact_role": "action", "origin": "inferred",
        },
        source_text=body,
        abs_offset=len(prefix),
        force_explicit_origin=True,
    )
    assert c["origin"] == "explicit" and c["status"] == "accepted"
    assert set(c["data"]) == {"kind", "title"}
    assert c["evidence_start"] == len(prefix) and c["evidence_end"] == len(prefix) + len(body)

    legacy = adjudicate_item(
        {
            "title": "完成支付接口联调", "kind": "task", "owner": "张三",
            "evidences": [{"quote": body[:12]}, body[12:]],
            "evidence_quote": body,
        },
        source_text=body,
    )
    assert legacy["status"] == "accepted" and len(legacy["evidences"]) == 3

    text = "接口在高并发下可能超时影响客户验收，请团队提前评估并确认。"
    fp = FakeProvider(by_purpose={"material_extract": {
        "items": [{
            "kind": "risk", "title": "接口超时风险", "quotes": ["接口在高并发下可能超时影响客户验收"],
            "temporal": "future", "certainty": "suspected", "fact_role": "explicit_risk", "origin": "inferred",
        }]
    }})
    res = _run(material_ctx, text, fp, force_extract=True, do_enrich=False)
    assert res["candidates"][0]["origin"] == "explicit"
    assert "manual_confirmation_required" not in res["candidates"][0]["reason_codes"]


def test_deterministic_offset_dedup_and_field_conflict():
    base = {
        "status": "accepted", "default_selected": True, "kind": "task",
        "data": {"kind": "task", "title": "支付接口联调"},
        "reasons": [], "reason_codes": [],
    }
    c1 = {
        **base, "candidate_id": "c1", "title": "支付接口联调",
        "evidences": [{"quote": "张三需在5天内完成支付接口联调", "start": 10, "end": 26}],
        "evidence_quote": "张三需在5天内完成支付接口联调", "evidence_start": 10, "evidence_end": 26,
    }
    c2 = {
        **base, "candidate_id": "c2", "title": "接口联调任务",
        "evidences": [{"quote": "需在5天内完成支付接口联调", "start": 14, "end": 28}],
        "evidence_quote": "需在5天内完成支付接口联调", "evidence_start": 14, "evidence_end": 28,
    }
    merged = deterministic_dedup([c1, c2])
    assert len(merged) == 1 and len(merged[0]["evidences"]) == 2
    assert merged[0]["status"] == "accepted"

    conflict = {
        **c2, "candidate_id": "c3",
        "data": {"kind": "task", "title": "另一标题", "owner": "李四"},
    }
    c1_owner = {**c1, "data": {"kind": "task", "title": "支付接口联调", "owner": "张三"}}
    out, stats = deterministic_dedup([c1_owner, conflict], return_stats=True)
    assert len(out) == 1 and stats["merged"] == 1 and stats["reduction"] == 0.5
    assert out[0]["status"] == "needs_review" and out[0]["default_selected"] is False
    assert "owner" in out[0]["conflict_fields"] and len(out[0]["evidences"]) == 2

    other_kind = {**c2, "kind": "risk", "data": {"kind": "risk", "title": "联调风险"}}
    assert len(deterministic_dedup([c1, other_kind])) == 2


def test_semantic_merge_evidence_pregroup_actually_collapses(material_ctx):
    q1 = "支付导出权限配置由王五在5天内完成核对并提交记录。"
    q2 = "导出权限开通方案由李四在6天内完成复核并归档结果。"
    text = f"{q1}\n\n{q2}"

    def extract(_req):
        return {"items": [
            {"kind": "task", "title": "支付导出权限配置", "quotes": [q1]},
            {"kind": "task", "title": "导出权限开通方案", "quotes": [q2]},
        ]}

    seen_payloads = []

    def merge_review(req):
        seen_payloads.append(req.user_payload)
        groups = req.user_payload["groups"]
        assert groups and groups[0]["candidates"][0]["evidences"]
        return {"decisions": [
            {"cluster_id": g["cluster_id"], "verdict": "duplicate"} for g in groups
        ]}

    fp = FakeProvider(by_purpose={"material_extract": extract, "material_merge_review": merge_review})
    res = _run(material_ctx, text, fp, do_merge_review=True, do_enrich=False)
    assert seen_payloads
    assert len(res["candidates"]) == 1
    assert len(res["candidates"][0]["evidences"]) == 2
    mr = res["merge_review"]
    assert mr["attempted"] is True and mr["triggered_groups"] >= 1
    assert mr["merged"] == 1 and mr["reduction"] > 0
    assert res["dedup"]["triggered_groups"] >= 1 and res["dedup"]["semantic"]["merged"] == 1
    assert len(assign_clusters(res["candidates"])) == 0


def test_enrich_preserves_evidence_and_marks_invalid_fields_needs_review():
    quote = "张三需在7天内完成接口联调"
    cand = {
        "candidate_id": "cand_enrich_1", "status": "accepted", "default_selected": True,
        "kind": "task", "title": "接口联调", "data": {"kind": "task", "title": "接口联调"},
        "evidences": [{"quote": quote, "start": 0, "end": len(quote), "verified": True}],
        "evidence_quote": quote, "evidence_start": 0, "evidence_end": len(quote),
        "reasons": [], "reason_codes": [],
    }
    payload = {"items": [{
        "candidate_id": "cand_enrich_1",
        "detail": "7天内完成接口联调", "owner": "张三",
        "due_date": "2099-12-31", "evidence_quote": "编造的引语",
    }]}
    out, stats = apply_material_enrich([cand], payload, source_text=quote)
    c = out[0]
    assert c["data"]["detail"] == "7天内完成接口联调" and c["data"]["owner"] == "张三"
    assert "due_date" not in c["data"]
    assert c["evidence_quote"] == quote and c["evidences"][0]["start"] == 0
    assert c["evidence_end"] == len(quote) and c["evidence_start"] == 0
    assert c["status"] == "needs_review" and c["default_selected"] is False
    assert "enrich_invalid_field" in c["reason_codes"]
    assert stats["fields_rejected"] >= 2 and stats["needs_review"] == 1


def test_high_recall_skips_relevance_and_keeps_inferred_out_of_main(material_ctx):
    text = "接口在高并发下可能超时影响客户验收，团队需评估整改方案并确认负责人。"
    fp = FakeProvider(by_purpose={
        "material_relevance": AssertionError("high_recall must not call relevance"),
        "material_extract": {
            "items": [{
                "kind": "risk", "title": "接口超时风险", "quotes": ["接口在高并发下可能超时影响客户验收"],
                "temporal": "future", "certainty": "suspected", "fact_role": "explicit_risk", "origin": "inferred",
            }]
        },
    })
    res = _run(material_ctx, text, fp, extraction_mode="high_recall", do_enrich=False)
    assert res["relevance"]["llm_calls"] == 0 and res["relevance"]["skipped"] is True
    assert res["gap_fill"]["attempted"] is False or res["gap_fill"]["added"] >= 0
    assert res["candidates"] and all(c["origin"] == "explicit" for c in res["candidates"])

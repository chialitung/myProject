from __future__ import annotations

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_v5 import select_compact_recall_chunks
from app.modules.ai.pipeline.material import Chunk, run_material_pipeline
from app.platform.config import paths_for_db
from app.platform.db import engine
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


def _chunk(idx: int, start: int, size: int = 100) -> Chunk:
    return Chunk(idx, "段" * size, "", "", start, start + size)


def _cand(cid: str, kind: str, title: str, quote: str, s: int, e: int, chunk_index: int = 0) -> dict:
    return {
        "candidate_id": cid, "kind": kind, "status": "accepted", "origin": "explicit",
        "chunk_index": chunk_index, "title": title, "data": {"kind": kind, "title": title},
        "evidences": [{"evidence_id": f"ev_{cid}", "quote": quote, "start": s, "end": e, "verified": True}],
        "evidence_quote": quote, "evidence_start": s, "evidence_end": e,
    }


def test_pure_recall_selection_low_coverage_and_high_coverage_skip():
    chunks = [_chunk(0, 0), _chunk(1, 200), _chunk(2, 400)]
    cands = [
        _cand("c0a", "task", "A1", "x" * 10, 0, 10, 0),
        _cand("c0b", "task", "A2", "y" * 10, 20, 30, 0),
        _cand("c1a", "task", "B1", "z" * 70, 200, 270, 1),
        _cand("c2a", "task", "C1", "m" * 30, 400, 430, 2),
        _cand("c2b", "task", "C2", "n" * 40, 430, 470, 2),
    ]
    selected, info = select_compact_recall_chunks(chunks, cands, coverage_threshold=0.35)
    assert [c.index for c in selected] == [0, 1]
    assert info["selected"] == 2 and info["skipped"] == 1 and info["coverage_threshold"] == 0.35
    details = {d["chunk_index"]: d for d in info["chunks"]}
    assert details[0]["coverage"] == pytest.approx(0.2) and "low_coverage" in details[0]["reasons"]
    assert details[1]["coverage"] >= 0.35 and details[1]["candidates"] == 1 and "few_candidates" in details[1]["reasons"]
    assert details[2]["coverage"] >= 0.35 and not details[2]["selected"]


def test_balanced_recall_adds_only_new_rejects_bad_evidence_and_enriches_after_dedup(ctx):
    q_a = "客户要求系统支持导出权限审计留痕功能"
    q_b = "李四需在下周三前完成审计报表权限矩阵核对并提交复核记录"
    text = f"{q_a}，{q_b}。同时补充说明具体执行口径与留存周期安排。"
    assert len(text) < 500
    enrich_seen: list[list[str]] = []

    def extract(_req):
        return {"items": [{"kind": "requirement", "title": "已有审计留痕", "quotes": [q_a]}]}

    def recall(req):
        assert req.purpose == "material_recall" and req.max_tokens >= 2048
        assert set(req.response_schema["properties"]["items"]["items"]["properties"]) == {
            "kind", "title", "quotes", "temporal", "certainty", "fact_role",
        }
        assert req.user_payload["existing_candidates"][0]["quotes"]
        return {"items": [
            {"kind": "requirement", "title": "已有审计留痕", "quotes": [q_a], "fact_role": "new_requirement"},
            {"kind": "task", "title": "补漏权限矩阵核对", "quotes": [q_b], "fact_role": "action"},
            {"kind": "task", "title": "伪造引语任务", "quotes": ["这句话完全不在原文证据里面"], "fact_role": "action"},
        ]}

    def enrich(req):
        titles = sorted(x["title"] for x in req.user_payload["candidates"])
        enrich_seen.append(titles)
        return {"items": [
            {"candidate_id": x["candidate_id"], "detail": x["evidence_quotes"][0]}
            for x in req.user_payload["candidates"]
        ]}

    fp = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall, "material_enrich": enrich})
    res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), do_link_extract=False, do_cluster_naming=False)
    rp = res["recall_pass"]
    assert rp["enabled"] is True and rp["selected"] == 1 and rp["llm_calls"] == 1 and rp["truncations"] == 0
    assert rp["added"] == 1 and rp["after_dedup"] == 1 and rp["invalid_evidence"] >= 1
    titles = [c["title"] for c in res["candidates"]]
    assert titles.count("已有审计留痕") == 1 and titles.count("补漏权限矩阵核对") == 1
    assert "伪造引语任务" not in titles
    assert enrich_seen and enrich_seen[0] == ["已有审计留痕", "补漏权限矩阵核对"]
    assert all(c["origin"] == "explicit" for c in res["candidates"])


def test_high_coverage_skips_and_switch_off_and_high_recall_default(ctx):
    q1 = "甲方部门负责每月审核数据质量并留存审核记录"
    q2 = "乙方部门负责每月核对审批台账并归档台账明细"
    text = f"{q1}{q2}"

    def extract(_req):
        return {"items": [
            {"kind": "task", "title": "审核数据质量", "quotes": [q1]},
            {"kind": "task", "title": "核对审批台账", "quotes": [q2]},
        ]}

    recall_calls = []

    def recall(req):
        recall_calls.append(req)
        return {"items": []}

    fp = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), do_enrich=False, do_link_extract=False)
    assert res["recall_pass"]["selected"] == 0 and res["recall_pass"]["llm_calls"] == 0 and recall_calls == []

    off_fp = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    off = run_material_pipeline(
        ctx, text="另一段未覆盖项目材料需要执行核对任务。", gateway=_gw(ctx, off_fp),
        do_compact_recall=False, do_enrich=False, do_link_extract=False,
    )
    assert off["recall_pass"]["enabled"] is False and off["recall_pass"]["llm_calls"] == 0
    assert not [c for c in off_fp.calls if c.purpose == "material_recall"]

    hr_fp = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    hr = run_material_pipeline(
        ctx, text="高召回模式不默认补漏。", gateway=_gw(ctx, hr_fp),
        extraction_mode="high_recall", do_enrich=False, do_link_extract=False,
    )
    assert hr["recall_pass"]["enabled"] is False
    assert not [c for c in hr_fp.calls if c.purpose == "material_recall"]


def test_knowledge_sharing_recall_zero_calls(ctx):
    text = (
        "各位 HR 朋友欢迎参加知识分享，掌声有请专家讲师带来培训方法论与最佳实践经验分享课程。"
    )
    fp = FakeProvider(by_purpose={
        "material_extract": AssertionError("must not extract"),
        "material_recall": AssertionError("must not recall"),
    })
    res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), do_enrich=False, do_link_extract=False)
    assert res["candidates"] == [] and res["recall_pass"]["llm_calls"] == 0
    assert res["recall_pass"]["selected"] == 0 and not res["recall_pass"]["enabled"]
    assert fp.call_count == 0


def test_recall_budget_pause_and_checkpoint_resume(ctx):
    q_a = "现有数据分级政策要求项目报表导出必须审批"
    q_b = "管理员需在月底前完成权限台账清理并提交记录"
    text = f"{q_a}，另有后续执行安排。"
    text = text + q_b

    def extract(_req):
        return {"items": [{"kind": "requirement", "title": "报表导出审批约束", "quotes": [q_a], "requester": "安全部"}]}

    recall_calls = []

    def recall(_req):
        recall_calls.append(1)
        return {"items": [{"kind": "task", "title": "权限台账清理", "quotes": [q_b]}]}

    jid = ctx.job_queue.enqueue("ai.material", {"text": text, "max_cost_yuan": 0.012, "chunk_chars": 500})
    fp1 = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    r1 = run_material_pipeline(
        ctx, text=text, job_id=jid, max_tokens=128, gateway=_gw(ctx, fp1),
        do_enrich=False, do_link_extract=False, do_merge_review=False, do_cluster_naming=False,
    )
    assert r1["status"] == "paused_budget" and "budget_details" in r1
    assert r1["recall_pass"]["llm_calls"] == 0 and recall_calls == []
    assert any(c["title"] == "报表导出审批约束" for c in r1["candidates"])

    with engine.connect(ctx.db_path) as conn:
        conn.execute("UPDATE ai_job_budgets SET max_cost_yuan = ? WHERE job_id = ?", (10.0, jid))
        conn.commit()
    fp2 = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    r2 = run_material_pipeline(
        ctx, text=text, job_id=jid, max_tokens=128, gateway=_gw(ctx, fp2),
        do_enrich=False, do_link_extract=False, do_merge_review=False, do_cluster_naming=False,
    )
    assert r2["status"] == "succeeded" and r2["recall_pass"]["added"] >= 1
    assert len(recall_calls) == 1

    fp3 = FakeProvider(by_purpose={"material_extract": extract, "material_recall": recall})
    r3 = run_material_pipeline(
        ctx, text=text, job_id=jid, max_tokens=128, gateway=_gw(ctx, fp3),
        do_enrich=False, do_link_extract=False, do_merge_review=False, do_cluster_naming=False,
    )
    assert r3["status"] == "succeeded" and len(recall_calls) == 1
    assert r3["recall_pass"]["cache_hits"] >= 1
    assert not [c for c in fp3.calls if c.purpose == "material_recall"]

from __future__ import annotations

from itertools import combinations
from typing import Any

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_links import (
    extract_material_links_with_llm,
    select_relation_candidate_pairs,
)
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.requirements.application.service import save_requirement
from app.modules.requirements.queries import list_requirement_links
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


def _run(ctx, text: str, fp: FakeProvider, **kwargs: Any) -> dict:
    opts: dict[str, Any] = {
        "do_cluster_naming": False, "do_link_extract": False, "do_enrich": False,
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def _risk_item(title: str, quote: str) -> dict:
    return {
        "title": title, "quotes": [quote],
        "reasoning": f"由显式证据推断：{title}可能影响交付窗口",
        "open_questions": [f"需确认{title}的责任人与触发条件？"],
    }


def test_default_no_inference_and_gap_fill_excludes_inferred(ctx):
    s1 = "张三需在5天内完成支付接口联调并提交报告。"
    s2 = "财务部门务必在本周内完成外部审计签字确认并归档。"
    text = f"{s1}\n\n{s2}"
    fp = FakeProvider(by_purpose={
        "material_extract": {"items": [{"kind": "task", "title": "接口联调", "quotes": [s1]}]},
        "material_gap_fill": {
            "items": [{
                "title": "gap推断风险", "kind": "risk", "origin": "inferred",
                "reasoning": "补抽推断", "open_questions": ["待确认？"], "quotes": [s2],
            }]
        },
        "material_infer_risk": {"items": [_risk_item("不应出现的风险", s2)]},
    })
    res = _run(ctx, text, fp, extraction_mode="high_recall", do_gap_fill=True)
    assert all(c["origin"] == "explicit" for c in res["candidates"])
    assert not any(c["origin"] == "inferred" for c in res["candidates"])
    assert not [c for c in fp.calls if c.purpose == "material_infer_risk"]
    ir = res["infer_risk"]
    assert ir["enabled"] is False and ir["attempted"] is False and ir["llm_calls"] == 0 and ir["added"] == 0
    assert res["stats"]["infer_risk"]["added"] == 0


def test_independent_infer_risk_after_enrich_max_five_and_required_fields(ctx):
    sentences = [f"第{i + 1}项项目条件要求团队协调外部资源并在窗口内完成交付确认。" for i in range(8)]
    text = "\n\n".join(sentences)
    order: list[str] = []

    def extract(_req):
        return {"items": [
            {"kind": "task", "title": f"项目协调任务{i + 1}", "quotes": [s]}
            for i, s in enumerate(sentences)
        ]}

    def enrich(req):
        order.append("enrich")
        return {"items": [
            {"candidate_id": c["candidate_id"], "detail": c["evidence_quotes"][0][:20]}
            for c in req.user_payload["candidates"]
        ]}

    titles = [
        "验收窗口压缩风险", "供应商排期冲突风险", "数据迁移回滚风险", "接口联调阻塞风险",
        "跨境合规审查风险", "灰度切换故障风险", "权限配置遗漏风险", "外部依赖中断风险",
    ]

    def infer(req):
        order.append("infer")
        assert req.purpose == "material_infer_risk"
        assert len(req.user_payload["explicit_candidates"]) >= 5
        return {"items": [_risk_item(title, sentences[i]) for i, title in enumerate(titles)]}

    fp = FakeProvider(by_purpose={
        "material_extract": extract, "material_enrich": enrich, "material_infer_risk": infer,
    })
    res = _run(ctx, text, fp, do_enrich=True, force_extract=True, do_infer_risk=True)
    assert order[0] == "enrich" and order[-1] == "infer" and order.count("infer") == 1
    inferred = [c for c in res["candidates"] if c["origin"] == "inferred"]
    assert len(inferred) == 5 and len({c["title"] for c in inferred}) == 5
    for c in inferred:
        assert c["kind"] == "risk" and c["status"] == "needs_review" and c["default_selected"] is False
        assert c["data"]["reasoning"] and c["data"]["open_questions"]
        assert c["evidences"] and all(ev["verified"] for ev in c["evidences"])
        for ev in c["evidences"]:
            assert res["text"][ev["start"]:ev["end"]] == ev["quote"]
    ir = res["infer_risk"]
    assert ir["enabled"] is True and ir["attempted"] is True and ir["llm_calls"] == 1
    assert ir["proposed"] == 8 and ir["added"] == 5 and ir["over_limit"] >= 3 and ir["max_risks"] == 5


def test_infer_risk_dedup_invalid_evidence_and_shape_rejected(ctx):
    q_exp = "显式风险：接口在高并发下可能超时影响客户验收。"
    q1 = "外部依赖尚未确认交付时间，团队需要提前协调资源。"
    q2 = "权限配置方案尚未经过安全团队评审确认。"
    text = f"{q_exp}\n\n{q1}\n\n{q2}"

    def extract(_req):
        return {"items": [
            {
                "kind": "risk", "title": "接口超时风险", "quotes": [q_exp],
                "temporal": "future", "certainty": "suspected", "fact_role": "explicit_risk",
            },
            {"kind": "task", "title": "协调外部资源", "quotes": [q1]},
            {"kind": "task", "title": "权限安全评审", "quotes": [q2]},
        ]}

    fp = FakeProvider(by_purpose={
        "material_extract": extract,
        "material_infer_risk": {
            "items": [
                _risk_item("接口超时风险", q_exp),
                _risk_item("高并发稳定性隐患", q_exp),
                _risk_item("依赖确认滞后风险", q1),
                _risk_item("依赖确认滞后", q2),
                _risk_item("伪证据风险", "原文中完全不存在的一句话证据"),
                {"title": "缺字段风险", "quotes": [q2], "reasoning": "缺少问题数组"},
                _risk_item("权限评审遗漏风险", q2),
            ]
        },
    })
    res = _run(ctx, text, fp, force_extract=True, do_infer_risk=True)
    inferred = [c for c in res["candidates"] if c["origin"] == "inferred"]
    assert {c["title"] for c in inferred} == {"依赖确认滞后风险", "权限评审遗漏风险"}
    explicit_risks = [c for c in res["candidates"] if c["kind"] == "risk" and c["origin"] == "explicit"]
    assert len(explicit_risks) == 1 and explicit_risks[0]["title"] == "接口超时风险"
    ir = res["infer_risk"]
    assert ir["duplicates_removed"] >= 2 and ir["invalid_evidence"] >= 1 and ir["invalid_shape"] >= 1
    assert all(c["status"] == "needs_review" and not c["default_selected"] for c in inferred)


def _seed_requirement(ctx, req_id: str = "Q1") -> None:
    with ctx.uow() as uow:
        save_requirement(uow, {
            "id": req_id, "module_id": 1, "title": f"需求{req_id}", "requester": "客户",
            "proposed_at": "2026-12-01", "description": "需求描述", "status": "review",
            "version": "", "reason": "",
        }, list_requirement_links(uow.conn), create=True)


def test_direct_relations_from_explicit_requirement_id(ctx):
    _seed_requirement(ctx, "Q1")
    tq = "张三需在5天内完成支付接口联调"
    rq = "接口联调可能受外部依赖影响而延期"
    text = f"{tq}。\n\n{rq}。"

    def extract(_req):
        return {"items": [
            {"kind": "task", "title": "支付接口联调任务", "quotes": [tq], "requirement_id": "Q1"},
            {"kind": "risk", "title": "外部依赖延期风险", "quotes": [rq], "requirement_id": "Q1"},
        ]}

    link_reqs = []

    def links(req):
        link_reqs.append(req)
        return {"relations": []}

    fp = FakeProvider(by_purpose={"material_extract": extract, "material_link_extract": links})
    res = _run(ctx, text, fp, force_extract=True, do_link_extract=True)
    by_kind = {c["kind"]: c for c in res["candidates"]}
    rels = {(r["type"], r["dst"]): r for r in res["relations"]}
    assert ("realizes", "requirement:Q1") in rels and ("affects", "requirement:Q1") in rels
    assert rels[("realizes", "requirement:Q1")]["src"] == by_kind["task"]["candidate_id"]
    assert rels[("affects", "requirement:Q1")]["src"] == by_kind["risk"]["candidate_id"]
    task_ev_ids = {ev["evidence_id"] for ev in by_kind["task"]["evidences"]}
    assert rels[("realizes", "requirement:Q1")]["evidence_id"] in task_ev_ids
    li = res["link_extract"]
    assert li["direct"] == 2 and li["count"] == 2 and li["rejected"] == 0


def _synthetic_candidate(idx: int, *, kind: str, chunk_index: int, span_base: int) -> dict:
    q = f"候选{idx}的独立证据原文句子{idx}"
    return {
        "candidate_id": f"c_{idx:03d}", "kind": kind, "status": "accepted",
        "default_selected": True, "title": f"候选{idx}", "chunk_index": chunk_index,
        "data": {"kind": kind, "title": f"候选{idx}"},
        "evidences": [{"evidence_id": f"ev_{idx:03d}", "quote": q, "start": span_base, "end": span_base + len(q)}],
        "evidence_quote": q, "evidence_start": span_base, "evidence_end": span_base + len(q),
    }


def test_relation_pair_limit_for_distant_150_candidates(db_path):
    far = [
        _synthetic_candidate(i, kind="task" if i % 2 == 0 else "requirement", chunk_index=i, span_base=i * 5000)
        for i in range(150)
    ]
    pairs_far = select_relation_candidate_pairs(far)
    assert pairs_far == []
    fp_far = FakeProvider(by_purpose={"material_link_extract": {"relations": []}})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp_far)
    out = extract_material_links_with_llm(gw, far, {"requirement_ids": set(), "record_ids": set()})
    assert out["relations"] == [] and out["stats"]["pair_candidates"] == 0
    assert fp_far.call_count == 0

    near = [
        _synthetic_candidate(i, kind="task" if i % 2 == 0 else "requirement", chunk_index=0, span_base=i * 200)
        for i in range(120)
    ]
    pairs_near = select_relation_candidate_pairs(near)
    assert 0 < len(pairs_near) <= 40
    involved = {x for p in pairs_near for x in p["candidate_ids"]}
    assert len(involved) <= 32


def test_llm_link_payload_restricted_and_bad_evidence_rejected(db_path):
    cands = [
        _synthetic_candidate(i, kind="task" if i % 2 == 0 else "requirement", chunk_index=0, span_base=i * 200)
        for i in range(150)
    ]
    captured = {}

    def link_llm(req):
        captured.update(req.user_payload)
        candidates = req.user_payload["candidates"]
        pairs = req.user_payload["pairs"]
        first = pairs[0]
        src_cand = next(c for c in candidates if c["candidate_id"] == first["src"])
        valid_ev = src_cand["evidences"][0]["evidence_id"]
        pair_sets = {frozenset((p["src"], p["dst"])) for p in pairs}
        kinds = {c["candidate_id"]: c["kind"] for c in candidates}
        outside = next(
            ((a, b) if (kinds[a], kinds[b]) == ("task", "requirement") else (b, a))
            for a, b in combinations(list(kinds), 2)
            if frozenset((a, b)) not in pair_sets and {kinds[a], kinds[b]} == {"task", "requirement"}
        )
        out_ev = next(c for c in candidates if c["candidate_id"] == outside[0])["evidences"][0]["evidence_id"]
        return {"relations": [
            {"src": first["src"], "dst": first["dst"], "type": first["type"], "evidence_id": valid_ev},
            {"src": first["src"], "dst": first["dst"], "type": first["type"], "evidence_id": "ev_fabricated"},
            {"src": outside[0], "dst": outside[1], "type": "realizes", "evidence_id": out_ev},
        ]}

    fp = FakeProvider(by_purpose={"material_link_extract": link_llm})
    gw = AiGateway(db_path, paths_for_db(db_path).config_dir, provider=fp)
    out = extract_material_links_with_llm(gw, cands, {"requirement_ids": set(), "record_ids": set()})
    assert captured and len(captured["candidates"]) <= 32 and len(captured["pairs"]) <= 40
    assert len(captured["candidates"]) < 150
    assert all(p["reason"] in ("same_chunk", "shared_evidence", "adjacent") for p in captured["pairs"])
    st = out["stats"]
    assert st["pair_candidates"] == len(captured["pairs"]) and st["pair_candidates"] <= 40
    assert st["llm"] >= 1 and st["rejected"] >= 2
    codes = {r["code"] for r in out["rejected"]}
    assert "invalid_evidence_id" in codes and "pair_not_requested" in codes
    assert all(r["type"] in ("depends_on", "realizes", "affects") for r in out["relations"])

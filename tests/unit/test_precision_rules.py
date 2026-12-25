from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.ai.precision_rules import apply_precision_rules, match_precision_rule
from app.platform.config import paths_for_db

OPR_15_OR_14_FP = [
    ("task", "询问对方是否在忙", "问问他他们是不是在忙"),
    ("agenda", "会议改用英语进行演示", "then we will present in english"),
    ("agenda", "快速过 playbook 并征询建议或担忧", "quickly go through the playbook"),
    ("agenda", "介绍 Playbook 概览，今天主要讲解 OPR 流程", "overview of our playbook today"),
    ("agenda", "介绍 playbook 的目标与整体设计", "the objective and the whole design"),
    ("requirement", "完善日常运营手册", "enhance our daily operation manual"),
    ("requirement", "基于数据和证据更科学地评估人员", "evaluate people more scientifically"),
    ("requirement", "完善人才发展计划与IDP", "enhance talent development plan and IDP"),
    ("requirement", "确保关键岗位任职者为合适人选", "the right person in position"),
    ("agenda", "接下来按五个步骤介绍细节", "next introduce five steps details"),
    ("agenda", "讲解五步流程及每一步的关键步骤与交付物", "walk through five steps"),
    ("requirement", "人才理念嵌入商业机会与EVP，最终目标是推动业务与人员发展", "embed talent philosophy evp"),
    ("requirement", "部门定位是驱动业务价值创造并提升管理效能", "department positioning drive value"),
    ("task", "寻找合适时机将那几个人踢掉", "我说找一个合适的时机把那几个人都"),
]
PEL_1_FP = [("task", "先投屏并展示PEL/IDP填写相关流程指引页面", "你先投屏把pel填写的那块")]


def _synth(kind: str, title: str, quote: str, pos: int = 0) -> dict:
    return {
        "candidate_id": f"c_{pos}", "kind": kind, "status": "accepted", "default_selected": True,
        "title": title, "data": {"kind": kind, "title": title},
        "evidences": [{"evidence_id": f"ev_{pos}", "quote": quote, "start": pos * 30, "end": pos * 30 + len(quote), "verified": True}],
        "evidence_quote": quote, "evidence_start": pos * 30, "evidence_end": pos * 30 + len(quote),
        "reasons": [], "reason_codes": [],
    }


def test_15_real_titles_all_hit_and_evidence_preserved():
    opr = [_synth(k, t, q, i) for i, (k, t, q) in enumerate(OPR_15_OR_14_FP)]
    pel = [_synth(k, t, q, 50 + i) for i, (k, t, q) in enumerate(PEL_1_FP)]
    opr_kept, opr_dropped, opr_stats = apply_precision_rules(opr)
    pel_kept, pel_dropped, pel_stats = apply_precision_rules(pel)
    assert opr_kept == [] and len(opr_dropped) == 14 and opr_stats["dropped"] == 14
    assert pel_kept == [] and len(pel_dropped) == 1 and pel_stats["dropped"] == 1
    assert sum(opr_stats["by_reason"].values()) == 14 and sum(pel_stats["by_reason"].values()) == 1
    by_id = {c["candidate_id"]: c for c in opr + pel}
    for d in opr_dropped + pel_dropped:
        orig = by_id[d["candidate_id"]]
        assert d["status"] == "rejected" and d["filtered_out"] is True and d["default_selected"] is False
        assert "precision_rule_drop" in d["reason_codes"] and d["precision_rule"]
        assert d["evidences"] == orig["evidences"] and d["evidence_quote"] == orig["evidence_quote"]


def test_protected_direction_next_meeting_and_concrete_policy_tool_keep():
    protected = [
        _synth("agenda", "本次沟通目的：展示大流程与主要功能，确保方向不偏", "展示大流程与主要功能，确保方向不偏", 1),
        _synth("agenda", "下次另开会议查看系统本身", "下次另开会议查看系统本身", 2),
        _synth("requirement", "项目导出必须经角色权限审批链审核", "项目导出必须经角色权限审批链审核", 3),
        _synth("requirement", "dashboard工具数据必须按角色权限隔离", "dashboard工具数据必须按角色权限隔离", 4),
        _synth("agenda", "本次沟通确认需求并明确验收口径", "确认需求并明确验收口径", 5),
    ]
    for c in protected:
        assert match_precision_rule(c) is None
    kept, dropped, stats = apply_precision_rules(protected)
    assert len(kept) == 5 and dropped == [] and stats["dropped"] == 0


@pytest.fixture
def ctx(db_path):
    app_ctx = AppContext(db_path)
    yield app_ctx
    app_ctx.close_services()


def _gw(ctx, fp):
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)


def test_pipeline_default_false_high_recall_legacy_and_downstream_exclusion(ctx):
    q_fp = "问问他他们是不是在忙，会议投屏先准备"
    q_ok = "项目导出数据必须遵循角色权限审批链审核"
    items = [
        {"kind": "task", "title": "询问对方是否在忙", "quotes": [q_fp]},
        {"kind": "requirement", "title": "角色权限审批约束", "quotes": [q_ok], "requester": "数据部"},
    ]
    text = f"{q_fp}。{q_ok}。"
    llm_precision_seen = []
    enrich_seen = []

    def llm_precision(req):
        titles = [c["title"] for c in req.user_payload["candidates"]]
        llm_precision_seen.append(titles)
        assert "询问对方是否在忙" not in titles
        return {"decisions": [{"candidate_id": c["candidate_id"], "decision": "keep", "confidence": 0.99, "reason_code": "keep"} for c in req.user_payload["candidates"]]}

    def enrich(req):
        enrich_seen.extend(x["title"] for x in req.user_payload["candidates"])
        return {"items": []}

    fp = FakeProvider(by_purpose={
        "material_extract": {"items": items}, "material_recall": {"items": []},
        "material_precision_review": llm_precision, "material_enrich": enrich,
    })
    base = dict(do_atomic_split=False, do_link_extract=False, do_merge_review=False, do_cluster_naming=False)
    res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **base)
    assert res["do_precision_rules"] is True and res["precision_rules"]["enabled"] is True
    assert res["precision_rules"]["reviewed"] == 2 and res["precision_rules"]["dropped"] == 1
    titles = [c["title"] for c in res["candidates"]]
    assert "询问对方是否在忙" not in titles and "角色权限审批约束" in titles
    assert llm_precision_seen and all("询问对方是否在忙" not in t for t in llm_precision_seen)
    assert "询问对方是否在忙" not in enrich_seen
    dropped = next(c for c in res["rejected_candidates"] if c["title"] == "询问对方是否在忙")
    assert dropped["status"] == "rejected" and "precision_rule_drop" in dropped["reason_codes"]
    assert dropped["evidences"] and res["text"][dropped["evidence_start"]:dropped["evidence_end"]] == dropped["evidence_quote"]

    off_fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_precision_review": {"decisions": []}})
    off = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, off_fp), do_precision_rules=False, do_enrich=False, **base)
    assert off["do_precision_rules"] is False and off["precision_rules"]["dropped"] == 0
    assert "询问对方是否在忙" in [c["title"] for c in off["candidates"]]

    hr = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, FakeProvider(by_purpose={"material_extract": {"items": items}})), extraction_mode="high_recall", do_enrich=False, **base)
    assert hr["do_precision_rules"] is False and "询问对方是否在忙" in [c["title"] for c in hr["candidates"]]

    legacy = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, FakeProvider(by_purpose={"material_extract": {"items": items}})),
        prompt_version="material_extract.v4", do_gap_fill=False, do_enrich=False, **base,
    )
    assert legacy["do_precision_rules"] is False and legacy["precision_rules"]["enabled"] is False


def test_offline_v9_real_annotations_simulation():
    root = Path(".artifacts/live-material")
    adj_dir = root / "adjudications-v9"
    doc_dir = root / "v9-selective/documents"
    if not adj_dir.is_dir() or not doc_dir.is_dir():
        pytest.skip("本地 v9 离线复核产物不存在时跳过（硬编码真实标题回归始终运行）")
    cases = [
        ("AI China OPR Playbook与集团对齐沟通-transcript.json", 14),
        ("PEL与IDP填写工具及测评中心需求讨论-transcript.json", 1),
    ]
    total_tp_hit = 0
    for fname, expected_na in cases:
        adj = json.loads((adj_dir / fname).read_text(encoding="utf-8"))["v9"]
        na_ids = {x["prediction_id"] for x in adj["prediction_assessments"] if x["category"] == "non_actionable"}
        tp_ids = {x["prediction_id"] for x in adj["matches"]}
        raw = json.loads((doc_dir / fname).read_text(encoding="utf-8"))
        candidates = raw.get("candidates") or (raw.get("result") or {}).get("candidates") or []
        _kept, dropped, _stats = apply_precision_rules([c for c in candidates if c.get("status") != "rejected"])
        drop_ids = {c["candidate_id"] for c in dropped}
        assert len(drop_ids & na_ids) == expected_na
        total_tp_hit += len(drop_ids & tp_ids)
    assert total_tp_hit == 0

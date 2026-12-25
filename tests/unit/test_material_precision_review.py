from __future__ import annotations

import inspect

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.material import run_material_pipeline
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


def _run(ctx, text: str, fp: FakeProvider, **kwargs) -> dict:
    opts = {
        "do_link_extract": False, "do_cluster_naming": False,
        "do_gap_fill": False, "do_merge_review": False,
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def test_logistics_drop_policy_keep_and_downstream_exclusion(ctx):
    assert inspect.signature(run_material_pipeline).parameters["do_precision_review"].default is None
    q_log = "会议开始前调试音响设备并安排现场签到提醒"
    q_pol = "根据现行OPR审批政策，本项目数据导出必须经权限审批链审核"
    q_act = "张三需在5天内完成权限配置核对并提交记录"
    text = f"{q_log}。{q_pol}。{q_act}。"
    items = [
        {"kind": "task", "title": "音响签到安排", "quotes": [q_log], "fact_role": "action"},
        {"kind": "requirement", "title": "导出权限审批政策约束", "quotes": [q_pol], "fact_role": "new_requirement", "requester": "数据部"},
        {"kind": "task", "title": "权限配置核对", "quotes": [q_act], "fact_role": "action"},
    ]
    enriched_titles: list[str] = []

    def precision(req):
        summaries = req.user_payload["candidates"]
        assert len(summaries) <= 8 and req.max_tokens >= 2048 and req.timeout_s >= 60
        assert all("title" in s and "fact_role" in s and "quote" in s for s in summaries)
        assert req.user_payload["document_type"] in ("general", "requirement", "advance")
        out = []
        for s in summaries:
            if s["title"] == "音响签到安排":
                out.append({"candidate_id": s["candidate_id"], "decision": "drop", "reason_code": "meeting_logistics", "confidence": 0.97})
            else:
                out.append({"candidate_id": s["candidate_id"], "decision": "keep", "reason_code": "policy_or_action", "confidence": 0.99})
        return {"decisions": out}

    def enrich(req):
        enriched_titles.extend(x["title"] for x in req.user_payload["candidates"])
        return {"items": [
            {"candidate_id": x["candidate_id"], "detail": x["evidence_quotes"][0]}
            for x in req.user_payload["candidates"]
        ]}

    fp = FakeProvider(by_purpose={
        "material_extract": {"items": items}, "material_recall": {"items": []},
        "material_precision_review": precision, "material_enrich": enrich,
    })
    res = _run(ctx, text, fp, do_enrich=True)
    pr = res["precision_review"]
    assert pr["reviewed"] == 3 and pr["dropped"] == 1 and pr["merged"] == 0 and pr["kept"] == 2
    assert pr["errors"] == 0 and pr["by_reason"]["meeting_logistics"] == 1
    titles = [c["title"] for c in res["candidates"]]
    assert "音响签到安排" not in titles and "导出权限审批政策约束" in titles and "权限配置核对" in titles
    assert "音响签到安排" not in enriched_titles
    rejected = [c for c in res["rejected_candidates"] if c["title"] == "音响签到安排"]
    assert len(rejected) == 1 and rejected[0]["status"] == "rejected" and "precision_drop" in rejected[0]["reason_codes"]


def test_low_confidence_keep_and_invalid_or_self_target_keep(ctx):
    q1, q2, q3 = "客户需求甲支持批量审计导出能力", "客户需求乙支持角色分级权限管理", "客户要求丙完成月度报表核对规则"
    text = f"{q1}。{q2}。{q3}。"
    items = [
        {"kind": "requirement", "title": "需求甲", "quotes": [q1], "requester": "甲"},
        {"kind": "requirement", "title": "需求乙", "quotes": [q2], "requester": "乙"},
        {"kind": "requirement", "title": "需求丙", "quotes": [q3], "requester": "丙"},
    ]

    def precision(req):
        cands = req.user_payload["candidates"]
        by_title = {c["title"]: c["candidate_id"] for c in cands}
        return {"decisions": [
            {"candidate_id": by_title["需求甲"], "decision": "drop", "reason_code": "unsure_fp", "confidence": 0.4},
            {"candidate_id": by_title["需求乙"], "decision": "duplicate_of", "duplicate_of": "missing_candidate", "reason_code": "bad_target", "confidence": 0.99},
            {"candidate_id": by_title["需求丙"], "decision": "duplicate_of", "duplicate_of": by_title["需求丙"], "reason_code": "self_ref", "confidence": 0.99},
        ]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_recall": {"items": []}, "material_precision_review": precision})
    res = _run(ctx, text, fp, do_enrich=False)
    assert len(res["candidates"]) == 3 and res["precision_review"]["dropped"] == 0 and res["precision_review"]["merged"] == 0
    by_title = {c["title"]: c for c in res["candidates"]}
    assert by_title["需求甲"]["status"] == "needs_review" and by_title["需求甲"]["default_selected"] is False
    assert by_title["需求乙"]["status"] != "rejected" and by_title["需求丙"]["status"] != "rejected"
    assert res["precision_review"]["errors"] >= 1 and res["precision_review"]["low_confidence_kept"] == 1


def test_duplicate_of_merges_all_evidence_then_dedups(ctx):
    q1 = "客户要求导出模块支持字段级权限隔离"
    q2 = "导出数据必须按照数据分级政策进行脱敏处理"
    text = f"{q1}。{q2}。"
    items = [
        {"kind": "requirement", "title": "字段权限隔离需求", "quotes": [q1], "requester": "客户"},
        {"kind": "requirement", "title": "数据分级脱敏规则", "quotes": [q2], "requester": "客户"},
    ]

    def precision(req):
        ids = [c["candidate_id"] for c in req.user_payload["candidates"]]
        return {"decisions": [
            {"candidate_id": ids[0], "decision": "duplicate_of", "duplicate_of": ids[1], "reason_code": "same_constraint", "confidence": 0.96},
            {"candidate_id": ids[1], "decision": "keep", "reason_code": "keep", "confidence": 0.95},
        ]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_recall": {"items": []}, "material_precision_review": precision})
    res = _run(ctx, text, fp, do_enrich=False)
    assert len(res["candidates"]) == 1 and res["precision_review"]["merged"] == 1
    evs = res["candidates"][0]["evidences"]
    quotes = {e["quote"] for e in evs}
    assert q1 in quotes and q2 in quotes and len({e["evidence_id"] for e in evs}) >= 2


def test_missing_response_retries_once_and_fail_open_keeps_all(ctx):
    q1, q2 = "客户提出导出报表审批规则约束", "客户要求角色权限分离配置"
    text = f"{q1}。{q2}。"
    items = [
        {"kind": "requirement", "title": "导出审批规则", "quotes": [q1], "requester": "客户"},
        {"kind": "requirement", "title": "角色权限分离", "quotes": [q2], "requester": "客户"},
    ]
    calls = []

    def missing(_req):
        calls.append(1)
        return {}

    fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_recall": {"items": []}, "material_precision_review": missing})
    res = _run(ctx, text, fp, job_id="job_precision_missing", do_enrich=False)
    assert len(calls) == 2 and len(res["candidates"]) == 2
    pr = res["precision_review"]
    assert pr["dropped"] == 0 and pr["retries"] == 1 and pr["errors"] >= 2 and pr["incomplete"] == 2
    assert all("precision_drop" not in c["reason_codes"] for c in res["candidates"])
    with engine.connection(ctx.db_path, readonly=True) as conn:
        statuses = [r[0] for r in conn.execute("SELECT status FROM ai_job_steps WHERE job_id = ? AND status = 'failed'", ("job_precision_missing",)).fetchall()]
    assert statuses


def test_knowledge_sharing_zero_review_and_switch_off(ctx):
    ks = "各位 HR 朋友欢迎参加知识分享，掌声有请专家讲师带来培训方法论与最佳实践经验分享课程。"
    fp = FakeProvider(by_purpose={"material_precision_review": AssertionError("must not review")})
    res = _run(ctx, ks, fp)
    assert res["candidates"] == [] and res["precision_review"]["reviewed"] == 0
    assert not [c for c in fp.calls if c.purpose == "material_precision_review"]

    off_fp = FakeProvider(by_purpose={"material_precision_review": AssertionError("disabled")})
    off = _run(ctx, "项目数据导出必须遵循现行权限审批约束。", off_fp, do_precision_review=False, do_enrich=False)
    assert off["precision_review"]["enabled"] is False and off["precision_review"]["reviewed"] == 0
    assert not [c for c in off_fp.calls if c.purpose == "material_precision_review"]


def test_cycle_duplicate_kept_and_batch_cap_and_budget_fail_open(ctx):
    from app.modules.ai.material_precision import apply_precision_review

    base = {
        "status": "accepted", "default_selected": True, "reasons": [], "reason_codes": [],
        "kind": "task",
    }
    cands = [
        {**base, "candidate_id": "A", "title": "A", "data": {"kind": "task", "title": "A"}, "evidences": [{"evidence_id": "evA", "quote": "甲"}]},
        {**base, "candidate_id": "B", "title": "B", "data": {"kind": "task", "title": "B"}, "evidences": [{"evidence_id": "evB", "quote": "乙"}]},
    ]
    kept, info = apply_precision_review(cands, {"decisions": [
        {"candidate_id": "A", "decision": "duplicate_of", "duplicate_of": "B", "confidence": 0.99, "reason_code": "dup"},
        {"candidate_id": "B", "decision": "duplicate_of", "duplicate_of": "A", "confidence": 0.99, "reason_code": "dup"},
    ]})
    assert len(kept) == 2 and info["merged"] == 0 and info["errors"] >= 1

    items = [{"kind": "task", "title": f"独立任务{i}", "quotes": [f"任务{i}需在5天内完成独立核对工作并输出报告"]} for i in range(17)]
    text = "\n".join(x["quotes"][0] for x in items)
    sizes = []

    def review_keep_all(req):
        sizes.append(len(req.user_payload["candidates"]))
        assert req.max_tokens >= 2048
        return {"decisions": [
            {"candidate_id": x["candidate_id"], "decision": "keep", "reason_code": "ok", "confidence": 0.9}
            for x in req.user_payload["candidates"]
        ]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_precision_review": review_keep_all})
    res = _run(ctx, text, fp, do_precision_review=True, do_compact_recall=False, do_enrich=False)
    assert sizes == [8, 8, 1] and res["precision_review"]["reviewed"] == 17 and res["precision_review"]["errors"] == 0

    def budget_fail(_req):
        from app.modules.ai.errors import BudgetExceededError

        raise BudgetExceededError()

    fp_b = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_precision_review": budget_fail})
    r_b = _run(ctx, text, fp_b, do_precision_review=True, do_compact_recall=False, precision_batch_size=4)
    assert r_b["status"] == "paused_budget" and r_b["precision_review"]["budget_paused"] is True
    assert r_b["precision_review"]["retries"] == 0 and len(r_b["candidates"]) == len(res["candidates"])


def test_v7_false_drop_regressions_and_pure_logistics_still_drop(ctx):
    rows = [
        ("流程功能方向议程", "agenda", "展示大流程和主要功能以确保方向不偏", "meeting_agenda", True),
        ("English占位需求", "requirement", "English模块应去掉或缩小占位", "non_project", True),
        ("查看系统议程", "agenda", "下次另开会议查看系统本身", "meeting_logistics", True),
        ("本地有证据任务", "task", "模块权限联调安排", "no_basis", True),
        ("纯改约拉群", "agenda", "改约会议到周五下午并拉群通知", "meeting_logistics", False),
        ("纯串场翻页", "agenda", "翻页回到流程图继续演示串场", "meeting_agenda", False),
    ]
    text = "。".join(r[2] for r in rows) + "。"
    items = [
        {"kind": kind, "title": title, "quotes": [quote], "fact_role": "new_requirement" if kind == "requirement" else "action", "requester": "客户"}
        for title, kind, quote, _reason, _keep in rows
    ]

    def review(req):
        by_title = {c["title"]: c for c in req.user_payload["candidates"]}
        assert "项目议程" in req.system_prompt and "requirement 一律 keep" in req.system_prompt
        return {"decisions": [
            {
                "candidate_id": by_title[title]["candidate_id"], "decision": "drop",
                "reason_code": reason, "confidence": 0.99,
            }
            for title, _kind, _quote, reason, _keep in rows
        ]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": items}, "material_recall": {"items": []}, "material_precision_review": review})
    res = _run(ctx, text, fp, do_enrich=False, do_precision_review=True)
    by_title = {c["title"]: c for c in res["candidates"]}
    for title, _kind, _quote, _reason, keep in rows:
        assert (title in by_title) is keep, title
        if keep:
            assert by_title[title]["status"] == "needs_review" and by_title[title]["default_selected"] is False
    pr = res["precision_review"]
    assert pr["dropped"] == 2 and pr["protected_kept"] == 4

from __future__ import annotations

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.material_v5 import deterministic_dedup
from app.modules.ai.pipeline.material import run_material_pipeline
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


def _run(ctx, text: str, fp: FakeProvider, **kwargs) -> dict:
    opts = {
        "do_enrich": False, "do_link_extract": False, "do_merge_review": False,
        "do_precision_review": False, "do_gap_fill": False, "do_cluster_naming": False,
        "do_atomic_split": True, "atomic_split_policy": "all",
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def _atomic_item(kind: str, title: str, quotes: list[str], fact_role: str = "new_requirement") -> dict:
    return {"kind": kind, "title": title, "quotes": quotes, "temporal": "future", "certainty": "confirmed", "fact_role": fact_role}


def _multi_parent(q1: str, q2: str, title: str = "复合需求父项") -> dict:
    return {"kind": "requirement", "title": title, "evidences": [{"quote": q1}, {"quote": q2}], "fact_role": "new_requirement", "requester": "客户"}


def test_double_requirement_split_metadata_trace_and_minimal_schema(ctx):
    q1 = "客户要求系统支持批量导出权限审批功能"
    q2 = "项目导出报表必须遵循现行数据分级政策约束"
    text = f"{q1}。{q2}。"
    parent = _multi_parent(q1, q2, "导出权限与分级政策复合需求")
    captured = {}

    def split(req):
        summaries = req.user_payload["candidates"]
        assert len(summaries) <= 4 and req.max_tokens >= 2048 and req.timeout_s >= 60
        pid = summaries[0]["candidate_id"]
        captured["pid"] = pid
        assert set(req.response_schema["properties"]["results"]["items"]["properties"]) >= {"candidate_id", "confidence", "items"}
        return {"results": [{
            "candidate_id": pid, "confidence": 0.96,
            "items": [
                _atomic_item("requirement", "批量导出权限审批", [q1]),
                _atomic_item("requirement", "导出分级政策约束", [q2]),
            ],
        }]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp)
    st = res["atomic_split"]
    assert st["enabled"] is True and st["reviewed"] == 1 and st["split_candidates"] == 1 and st["atomic_children"] == 2
    assert st["skipped"] == 0 and st["errors"] == 0
    kids = res["candidates"]
    assert len(kids) == 2 and {c["title"] for c in kids} == {"批量导出权限审批", "导出分级政策约束"}
    assert all(c["atomic_parent_id"] == captured["pid"] for c in kids)
    assert len({c["candidate_id"] for c in kids}) == 2 and all(c["candidate_id"] != captured["pid"] for c in kids)
    assert len({c["atomic_group_id"] for c in kids}) == 1 and {c["atomic_index"] for c in kids} == {0, 1}
    assert set(st["groups"][0]["atomic_child_ids"]) == {c["candidate_id"] for c in kids}
    for c in kids:
        for ev in c["evidences"]:
            assert res["text"][ev["start"]:ev["end"]] == ev["quote"]


def test_double_action_shared_quote_siblings_not_remmerged(ctx):
    q = "张三需在5天内完成权限开发，李四需在7天内完成数据核对"
    text = f"{q}。"
    parent = {"kind": "task", "title": "完成权限开发与数据核对复合任务", "quotes": [q], "fact_role": "action"}

    def split(req):
        pid = req.user_payload["candidates"][0]["candidate_id"]
        return {"results": [{"candidate_id": pid, "confidence": 0.95, "items": [
            _atomic_item("task", "完成权限开发子任务", [q], "action"),
            _atomic_item("task", "完成数据核对子任务", [q], "action"),
        ]}]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp)
    kids = res["candidates"]
    assert len(kids) == 2 and res["atomic_split"]["atomic_children"] == 2
    assert kids[0]["atomic_group_id"] == kids[1]["atomic_group_id"]
    assert kids[0]["evidences"][0]["evidence_id"] == kids[1]["evidences"][0]["evidence_id"]
    assert len(deterministic_dedup(kids)) == 2


def test_single_fact_not_sent_to_llm_stays_parent(ctx):
    q = "张三需在3天内完成单点登录核对"
    parent = {"kind": "task", "title": "单点登录核对", "quotes": [q]}
    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": AssertionError("not compound"), "material_recall": {"items": []}})
    res = _run(ctx, q + "。", fp)
    assert len(res["candidates"]) == 1 and res["candidates"][0]["data"]["title"] == "单点登录核对"
    assert "atomic_parent_id" not in res["candidates"][0]
    assert res["atomic_split"]["split_candidates"] == 0 and res["atomic_split"]["by_reason"]["not_compound"] == 1
    assert res["atomic_split"]["reviewed"] == 0
    assert not [c for c in fp.calls if c.purpose == "material_atomic_split"]


@pytest.mark.parametrize("mode", ["fake_evidence", "unknown_kind", "low_confidence"])
def test_invalid_child_or_low_confidence_keeps_whole_parent(ctx, mode):
    q1, q2 = "客户要求支持批量导入模板校验", "项目导入文件必须遵循数据分级规范"
    parent = _multi_parent(q1, q2, "批量导入与分级规范复合项")

    def split(req):
        pid = req.user_payload["candidates"][0]["candidate_id"]
        bad2 = _atomic_item("requirement", "第二原子需求", [q2])
        conf = 0.95
        if mode == "fake_evidence":
            bad2["quotes"] = ["原文里根本不存在的伪证据引语"]
        elif mode == "unknown_kind":
            bad2["kind"] = "沟通/决策"
        else:
            conf = 0.7
        return {"results": [{"candidate_id": pid, "confidence": conf, "items": [
            _atomic_item("requirement", "第一原子需求", [q1]), bad2,
        ]}]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, f"{q1}。{q2}。", fp)
    assert res["atomic_split"]["split_candidates"] == 0 and len(res["candidates"]) == 1
    assert "atomic_parent_id" not in res["candidates"][0] and len(res["candidates"][0]["evidences"]) == 2


def test_over_five_items_rejected_keeps_parent(ctx):
    q1, q2 = "客户要求系统支持导出权限控制", "项目导出必须遵循审批链规定"
    parent = _multi_parent(q1, q2)
    source_bits = [q1, q2, "批量", "权限", "审批", "导出"]

    def split(req):
        pid = req.user_payload["candidates"][0]["candidate_id"]
        return {"results": [{"candidate_id": pid, "confidence": 0.99, "items": [
            _atomic_item("requirement", f"子项{i}", [source_bits[i]]) for i in range(6)
        ]}]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, f"{q1}。{q2}。", fp)
    assert res["atomic_split"]["split_candidates"] == 0 and res["atomic_split"]["by_reason"]["count_out_of_range"] == 1
    assert len(res["candidates"]) == 1 and "atomic_parent_id" not in res["candidates"][0]


def test_cross_group_duplicates_still_merge(ctx):
    q1, q2, q3, q4 = "客户要求功能甲支持批量导出", "客户要求流程乙支持审批留痕", "项目规则丙要求权限隔离", "项目规则丁要求日志归档"
    text = f"{q1}。{q2}。{q3}。{q4}。"
    p1 = {"kind": "requirement", "title": "父需求甲组", "evidences": [{"quote": q1}, {"quote": q2}]}
    p2 = {"kind": "requirement", "title": "父需求丙组", "evidences": [{"quote": q3}, {"quote": q4}]}

    def split(req):
        out = []
        for s in req.user_payload["candidates"]:
            if s["title"] == "父需求甲组":
                items = [_atomic_item("requirement", "通用权限复核需求", [q1]), _atomic_item("requirement", "批量导出子项甲", [q2])]
            else:
                items = [_atomic_item("requirement", "通用权限复核需求", [q3]), _atomic_item("requirement", "日志留痕子项乙", [q4])]
            out.append({"candidate_id": s["candidate_id"], "confidence": 0.96, "items": items})
        return {"results": out}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [p1, p2]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp)
    assert res["atomic_split"]["split_candidates"] == 2 and res["atomic_split"]["atomic_children"] == 4
    kids = res["candidates"]
    assert len(kids) == 3
    cross = next(c for c in kids if c["data"]["title"] == "通用权限复核需求")
    assert {e["quote"] for e in cross["evidences"]} >= {q1, q3}


def test_atomic_then_precision_then_enrich_order(ctx):
    q1, q2 = "张三需在5天内完成权限开发并提交记录", "李四需在7天内完成报表核对并归档"
    text = f"{q1}。{q2}。"
    parent = {"kind": "task", "title": "完成权限开发与报表核对", "quotes": [q1, q2], "fact_role": "action"}
    order: list[str] = []

    def split(req):
        pid = req.user_payload["candidates"][0]["candidate_id"]
        return {"results": [{"candidate_id": pid, "confidence": 0.95, "items": [
            _atomic_item("task", "权限开发子任务", [q1], "action"),
            _atomic_item("task", "报表核对子任务", [q2], "action"),
        ]}]}

    def precision(req):
        order.append("precision")
        cands = req.user_payload["candidates"]
        assert len(cands) == 2
        return {"decisions": [
            {"candidate_id": cands[0]["candidate_id"], "decision": "drop", "reason_code": "non_project", "confidence": 0.97},
            {"candidate_id": cands[1]["candidate_id"], "decision": "keep", "reason_code": "keep", "confidence": 0.95},
        ]}

    def enrich(req):
        order.append("enrich")
        titles = [x["title"] for x in req.user_payload["candidates"]]
        assert len(titles) == 1
        return {"items": [{"candidate_id": x["candidate_id"], "detail": x["evidence_quotes"][0]} for x in req.user_payload["candidates"]]}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}, "material_precision_review": precision, "material_enrich": enrich})
    res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, fp), do_enrich=True, do_link_extract=False, do_atomic_split=True, atomic_split_policy="all",
        do_merge_review=False, do_gap_fill=False, do_cluster_naming=False,
    )
    assert order and order[0] == "precision" and order[-1] == "enrich"
    assert res["atomic_split"]["split_candidates"] == 1 and res["precision_review"]["dropped"] == 1
    assert len(res["candidates"]) == 1 and res["candidates"][0].get("atomic_parent_id")


def test_missing_response_and_budget_fail_open(ctx):
    q1, q2 = "客户要求支持权限矩阵配置", "项目权限规则必须遵循分级政策"
    parent = _multi_parent(q1, q2)
    text = f"{q1}。{q2}。"

    def missing(_req):
        return {}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": missing, "material_recall": {"items": []}})
    res = _run(ctx, text, fp, job_id="job_atomic_missing")
    assert res["atomic_split"]["retries"] == 1 and res["atomic_split"]["errors"] >= 1
    assert res["atomic_split"]["split_candidates"] == 0 and len(res["candidates"]) == 1
    assert "atomic_parent_id" not in res["candidates"][0]

    fp_b = FakeProvider(by_purpose={
        "material_extract": {"items": [_multi_parent(q1, q2, "另一预算父项")]},
        "material_atomic_split": lambda _req: (_ for _ in ()).throw(BudgetExceededError()),
        "material_recall": {"items": []},
    })
    r_b = _run(ctx, "前缀预算。" + text, fp_b, job_id="job_atomic_budget", do_atomic_split=True)
    assert r_b["status"] == "paused_budget" and r_b["atomic_split"]["budget_paused"] is True
    assert r_b["atomic_split"]["retries"] == 0 and len(r_b["candidates"]) == 1


def test_balanced_default_selective_and_explicit_off_high_recall_legacy_all(ctx):
    q1, q2 = "客户要求系统支持权限审计导出", "项目导出报表必须遵循分级政策"
    parent = _multi_parent(q1, q2, "权限审计复合需求")
    text = f"{q1}。{q2}。"

    def split(req):
        pid = req.user_payload["candidates"][0]["candidate_id"]
        return {"results": [{"candidate_id": pid, "confidence": 0.96, "items": [
            _atomic_item("requirement", "权限审计导出", [q1]), _atomic_item("requirement", "分级政策约束", [q2]),
        ]}]}

    def make_fp():
        return FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_atomic_split": split, "material_recall": {"items": []}})

    base_kw = dict(do_enrich=False, do_link_extract=False, do_precision_review=False, do_merge_review=False, do_cluster_naming=False)
    default_res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, make_fp()), **base_kw)
    assert default_res["do_atomic_split"] is True and default_res["atomic_split_policy"] == "selective"
    assert default_res["atomic_max_parents"] == 8 and default_res["atomic_split"]["enabled"] is True
    assert default_res["atomic_split"]["policy"] == "selective"

    off_fp = make_fp()
    off_res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, off_fp), do_atomic_split=False, **base_kw)
    assert off_res["do_atomic_split"] is False and off_res["atomic_split"]["enabled"] is False
    assert not [c for c in off_fp.calls if c.purpose == "material_atomic_split"]

    hr_fp = make_fp()
    hr_default = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, hr_fp), extraction_mode="high_recall", **base_kw)
    assert hr_default["do_atomic_split"] is False and hr_default["atomic_split"]["enabled"] is False
    assert not [c for c in hr_fp.calls if c.purpose == "material_atomic_split"]

    legacy_fp = make_fp()
    legacy_res = run_material_pipeline(
        ctx, text=text, gateway=_gw(ctx, legacy_fp), prompt_version="material_extract.v4",
        do_gap_fill=False, **base_kw,
    )
    assert legacy_res["do_atomic_split"] is False and legacy_res["atomic_split"]["enabled"] is False
    assert not [c for c in legacy_fp.calls if c.purpose == "material_atomic_split"]

    all_fp = make_fp()
    all_res = run_material_pipeline(ctx, text=text, gateway=_gw(ctx, all_fp), do_atomic_split=True, atomic_split_policy="all", **base_kw)
    assert all_res["atomic_split_policy"] == "all" and all_res["atomic_split"]["policy"] == "all"
    assert all_res["atomic_split"]["split_candidates"] == 1


def test_job_handler_balanced_default_selective_and_explicit_off(ctx):
    import json

    from app.modules.ai.integration import register_ai_jobs

    q1, q2 = "客户要求系统支持权限审计导出", "项目导出报表必须遵循分级政策"
    text = f"{q1}。{q2}。"
    parent = _multi_parent(q1, q2, "任务默认父项")
    fp = FakeProvider(by_purpose={"material_extract": {"items": [parent]}, "material_recall": {"items": []}, "material_precision_review": {"decisions": []}})
    ctx._ai_gateway = _gw(ctx, fp)
    register_ai_jobs(ctx)
    jid = ctx.job_queue.enqueue("ai.material", {"text": text, "do_atomic_split": False})
    ctx.job_runner.start()
    try:
        assert ctx.job_runner.run_until_idle(timeout=20.0)
    finally:
        ctx.job_runner.stop(timeout=5.0)
    job = ctx.job_queue.get(jid)
    result = json.loads(job["result_json"])
    assert result["do_atomic_split"] is False and result["atomic_split"]["enabled"] is False

    jid2 = ctx.job_queue.enqueue("ai.material", {"text": text})
    ctx.job_runner.start()
    try:
        assert ctx.job_runner.run_until_idle(timeout=20.0)
    finally:
        ctx.job_runner.stop(timeout=5.0)
    job2 = ctx.job_queue.get(jid2)
    result2 = json.loads(job2["result_json"])
    assert result2["do_atomic_split"] is True and result2["atomic_split_policy"] == "selective"
    assert result2["atomic_split"]["enabled"] is True

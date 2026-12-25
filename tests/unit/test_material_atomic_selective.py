from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap.context import AppContext
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.material import run_material_pipeline
from app.platform.config import paths_for_db


@pytest.fixture
def ctx(db_path):
    app_ctx = AppContext(db_path)
    yield app_ctx
    app_ctx.close_services()


def _gw(ctx, fp: FakeProvider) -> AiGateway:
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)


def _run(ctx, text: str, fp: FakeProvider, **kwargs: Any) -> dict:
    opts: dict[str, Any] = {
        "do_atomic_split": True, "atomic_split_policy": "selective", "atomic_max_parents": 8,
        "do_enrich": False, "do_link_extract": False, "do_merge_review": False,
        "do_precision_review": False, "do_gap_fill": False, "do_cluster_naming": False,
    }
    opts.update(kwargs)
    return run_material_pipeline(ctx, text=text, gateway=_gw(ctx, fp), **opts)


def _ai(kind: str, title: str, quote: str, *, rel: Any = True, c_conf: Any = 0.95) -> dict:
    return {
        "kind": kind, "title": title, "quotes": [quote], "temporal": "future",
        "certainty": "confirmed", "fact_role": "new_requirement" if kind == "requirement" else "action",
        "project_relevant": rel, "child_confidence": c_conf,
    }


def test_high_value_req_and_dashboard_task_split_noise_and_agenda_skipped(ctx):
    q1, q2 = "客户要求导出模块支持字段级权限审批", "项目导出数据必须遵循分级加密政策"
    d1, d2 = "dashboard工具需支持九宫格视图配置", "dashboard工具必须按角色权限隔离数据"
    noise_items = [
        {"kind": "task", "title": "会议投屏调试", "quotes": ["会议开始前投屏调试并拉群签到"]},
        {"kind": "task", "title": "方案已批准", "quotes": ["方案已批准无需再讨论"]},
        {"kind": "task", "title": "保密提醒串场", "quotes": ["请注意保密提醒并做好会议串场"]},
        {"kind": "agenda", "title": "系统功能讨论议程", "quotes": ["下一步查看系统流程功能并讨论方案"]},
    ]
    texts = [q1, q2, d1, d2] + [n["quotes"][0] for n in noise_items]
    text = "。".join(texts) + "。"
    req_parent = {"kind": "requirement", "title": "导出权限与加密政策复合项", "evidences": [{"quote": q1}, {"quote": q2}]}
    dash_parent = {"kind": "task", "title": "dashboard九宫格与权限复合任务", "evidences": [{"quote": d1}, {"quote": d2}]}
    extract_items = [req_parent, dash_parent] + noise_items
    sent_titles: list[str] = []

    def split(req):
        assert req.user_payload["split_policy"] == "selective"
        props = req.response_schema["properties"]["results"]["items"]["properties"]["items"]["items"]["properties"]
        assert "project_relevant" in props and "child_confidence" in props
        out = []
        for s in req.user_payload["candidates"]:
            sent_titles.append(s["title"])
            if s["title"].startswith("导出"):
                items = [_ai("requirement", "字段权限审批需求", q1), _ai("requirement", "分级加密政策约束", q2)]
            else:
                items = [_ai("task", "九宫格配置任务", d1), _ai("task", "dashboard权限隔离任务", d2)]
            out.append({"candidate_id": s["candidate_id"], "confidence": 0.96, "items": items})
        return {"results": out}

    fp = FakeProvider(by_purpose={"material_extract": {"items": extract_items}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp)
    st = res["atomic_split"]
    assert st["split_candidates"] == 2 and st["atomic_children"] == 4 and st["skipped_by_policy"] == 4
    assert set(sent_titles) == {"导出权限与加密政策复合项", "dashboard九宫格与权限复合任务"}
    assert all(n["title"] not in sent_titles for n in noise_items)
    final_titles = {c["title"] for c in res["candidates"]}
    assert {"字段权限审批需求", "分级加密政策约束", "九宫格配置任务", "dashboard权限隔离任务"} <= final_titles
    for n in noise_items:
        assert n["title"] in final_titles and not any(c["title"] == n["title"] and c.get("atomic_parent_id") for c in res["candidates"])


def test_child_noise_filter_uncertain_keep_and_single_remaining_keeps_parent(ctx):
    q1, q2, q3 = "客户要求权限流程审批留痕", "一般方法论经验介绍内容", "系统工具数据约束规范"
    q4, q5 = "客户另需报表模板审批规则", "另一套文件存储周期政策"
    text = f"{q1}。{q2}。{q3}。{q4}。{q5}。"
    p1 = {"kind": "requirement", "title": "权限流程与约束复合需求", "evidences": [{"quote": q1}, {"quote": q2}, {"quote": q3}]}
    p2 = {"kind": "requirement", "title": "只余一项的复合需求", "evidences": [{"quote": q4}, {"quote": q5}]}

    def split(req):
        out = []
        for s in req.user_payload["candidates"]:
            if s["title"].startswith("权限流程"):
                items = [
                    _ai("requirement", "权限流程留痕事实", q1, rel=True, c_conf=0.95),
                    _ai("requirement", "纯噪声方法论子项", q2, rel=False, c_conf=0.95),
                    _ai("requirement", "低置信待定子项", q3, rel=False, c_conf=0.5),
                ]
            else:
                items = [
                    _ai("requirement", "保留的高价值事实", q5, rel=True, c_conf=0.96),
                    _ai("requirement", "被剔除的低价值噪声", q4, rel=False, c_conf=0.99),
                ]
            out.append({"candidate_id": s["candidate_id"], "confidence": 0.96, "items": items})
        return {"results": out}

    fp = FakeProvider(by_purpose={"material_extract": {"items": [p1, p2]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp)
    st = res["atomic_split"]
    assert st["split_candidates"] == 1 and st["atomic_children"] == 2 and st["children_filtered"] == 2
    kids = [c for c in res["candidates"] if c.get("atomic_parent_id")]
    assert {c["title"] for c in kids} == {"权限流程留痕事实", "低置信待定子项"}
    assert "只余一项的复合需求" in {c["title"] for c in res["candidates"]}
    assert st["by_reason"]["only_one_high_value_child"] == 1


def test_cap_keeps_unselected_parents_and_ranks_value(ctx):
    parents = []
    sentences = []
    for i in range(5):
        qa = f"客户第{i}组需求要求系统支持导出约束甲{i}"
        qb = f"项目第{i}组规则必须遵循权限审批政策乙{i}"
        sentences.extend([qa, qb])
        parents.append({"kind": "requirement", "title": f"高价值父需求{i}", "evidences": [{"quote": qa}, {"quote": qb}]})
    text = "。".join(sentences) + "。"

    def split(req):
        out = []
        for s in req.user_payload["candidates"]:
            idx = int(s["title"][-1])
            qa, qb = s["evidence_quotes"][0], s["evidence_quotes"][1]
            base_conf = 0.80 + idx * 0.03
            out.append({"candidate_id": s["candidate_id"], "confidence": 0.97, "items": [
                _ai("requirement", f"父{idx}子项一", qa, c_conf=base_conf),
                _ai("requirement", f"父{idx}子项二", qb, c_conf=base_conf),
            ]})
        return {"results": out}

    noise = {"kind": "task", "title": "保密提醒串场", "quotes": ["保密提醒会议串场安排"]}
    fp = FakeProvider(by_purpose={"material_extract": {"items": parents + [noise]}, "material_atomic_split": split, "material_recall": {"items": []}})
    res = _run(ctx, text, fp, atomic_max_parents=2)
    st = res["atomic_split"]
    assert st["atomic_max_parents"] == 2 and st["split_candidates"] == 2 and st["skipped_by_cap"] == 3
    assert st["skipped_by_policy"] == 1 and st["reviewed"] == 5
    kept_parent_titles = {c["title"] for c in res["candidates"] if not c.get("atomic_parent_id")}
    assert {"高价值父需求0", "高价值父需求1", "高价值父需求2"} <= kept_parent_titles
    # idx=4 and idx=3 have the highest child_confidence/value and win the two cap slots.
    child_parents = {c.get("atomic_parent_id") for c in res["candidates"] if c.get("atomic_parent_id")}
    assert len(child_parents) == 2
    assert kept_parent_titles & {"高价值父需求0", "高价值父需求1", "高价值父需求2"}
    assert len(st["value_groups"]) == 5
    scores = [g["value_score"] for g in st["value_groups"]]
    assert scores == sorted(scores, reverse=True)
    assert sum(1 for g in st["value_groups"] if g["selected"]) == 2

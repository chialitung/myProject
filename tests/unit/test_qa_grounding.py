"""Local QA must not convert unrelated files or unsupported claims into approvals."""
from __future__ import annotations

from collections import Counter

import pytest

from app.modules.knowledge.qa_grounding import (
    classify_answer, comparison_note, decision_conflict, focus_sources, unsupported_reason,
)
from evals.qa_cases import cases
from evals.qa_quality import assess


def test_focus_uses_only_unique_named_group_preserving_versions_and_raw_results():
    result = {
        "groups": [{"group_key": "x", "title": "北区云盘"}, {"group_key": "y", "title": "南区云盘"}],
        "items": [{"group_key": k} for k in "xyx"],
    }
    focused = focus_sources("北区云盘的容量是多少？", result)
    assert [it["group_key"] for it in focused["items"]] == ["x", "x"]
    assert len(result["items"]) == 3
    for q in ["云盘", "南区云盘与北区云盘", "比较北区云盘和其他区"]:
        assert focus_sources(q, result) is result
    result["groups"][1]["title"] = "北区云盘"
    assert focus_sources("北区云盘能否开通", result) is result


@pytest.mark.parametrize(("text", "met"), [
    ("金额超过8万元才升级。本次金额为8万元。", False),
    ("金额达到或超过8万元才升级。本次金额为8万元。", True),
    ("延期大于2天必须升级。实际延期3天。", True),
    ("数量不超过8件。实际数量9件。", False),
    ("耗时小于1.5小时。实际耗时1.4小时。", True),
])
def test_comparison_boundaries(text, met):
    note = comparison_note([{"is_latest": True, "text": text}])
    assert note.endswith("”成立。" if met else "”不成立。")


@pytest.mark.parametrize("text", [
    "超过2万元。本次金额3元。", "金额未超过2万元。此次金额3万元。",
    "金额超过2万元或大于5万元。本次金额3万元。", "超过2万元。实际3万元，本次4万元。", "无数值标准",
])
def test_no_guess_for_ambiguous_or_incompatible_amounts(text):
    assert comparison_note([{"is_latest": True, "text": text}]) == ""
    assert comparison_note([{"is_latest": False, "text": text}]) == ""


def test_version_claim_needs_evidence_and_assertion_needs_inline_citation():
    proof = "版本 V1.1 [ref:file_version:19]"
    assert unsupported_reason("情况说明", "旧版 V1 [ref:file_version:19]", "", proof)
    assert unsupported_reason("可以", "无依据", "", proof)
    assert unsupported_reason("情况说明", proof, "另有 V2", proof)
    assert not unsupported_reason("情况说明", proof, "", proof)


def test_fact_labels_and_negative_conditions():
    assert classify_answer("由谁带教？", "可以", "由周老师负责。") == "情况说明"
    assert classify_answer("何时启动？", "情况说明", "目前尚未确定。") == "未找到明确依据"
    assert classify_answer("谁可以发布？", "未找到明确依据", "无依据") == "未找到明确依据"
    q = "目前能否投产？"
    items = [{"text": "必须通过验收才能投产。验收尚未通过。", "is_latest": True}]
    assert decision_conflict(q, "有条件可以", "目前可投产，但验收未通过", items)
    assert decision_conflict(q, "可以", "允许。", items)
    assert decision_conflict(q, "可以", "不可以。", [])
    assert not decision_conflict(q, "不可以", "不可以。", items)
    assert not decision_conflict("可以取消投产吗？", "可以", "可以。", items)
    items[0]["is_latest"] = False
    assert not decision_conflict(q, "可以", "可以。", items)


def test_qa_evaluation_shape_and_wrong_version_even_with_right_fact():
    batch = cases()
    assert Counter(x.split for x in batch) == {"dev": 100, "validation": 40, "holdout": 60}
    assert len({x.title for x in batch}) == 200
    case = batch[0]
    answer = {"ok": True, "conclusion": case.label, "text": "周平 [ref:x]。另有 V2.0。"}
    assert assess(case, answer, ["x"]) == ["版本越界"]
    answer["text"] = "周平 [ref:y]"
    assert "混引" in assess(case, answer, ["x"])


def _calculate(query, text, **overrides):
    from app.modules.knowledge.qa_calculation import calculate
    item = {"title": "东区项目", "text": text, "origin_kind": "file", "ref": "file_version:34",
            "single_chunk": True, "is_latest": True}
    return calculate("东区项目，" + query, [{**item, **overrides}])


def test_explicit_two_way_rule_only():
    body = "金额超过7.5万元须额外审批，否则无需审批。本次金额7.5万元。"
    q = "本次能免除审批吗？"
    assert _calculate(q, body)["conclusion"] == "可以"
    assert _calculate(q, body.replace("超过", "达到或超过"))["conclusion"] == "不可以"
    assert _calculate(q, body.replace("否则无需审批", "请就近办理")) is None
    assert _calculate(q, body + "特例必须先由主管审批。") is None
    assert _calculate(q, body, single_chunk=False) is None
    assert _calculate(q, body, is_latest=False) is None
    assert _calculate("假设改成9万元，本次能免除审批吗？", body) is None


def test_parallel_and_delay_calculation_requires_clear_assumptions():
    parallel = "两个任务并行启动，分别用时4天和6天，全部完成后还需3天验收。"
    q = "总共几天？"
    assert "9 天" in _calculate(q, parallel)["answer"]
    assert _calculate(q, parallel.replace("并行启动", "串行启动")) is None
    delay = "唯一串行前置任务延后3天，已有5天的缓冲，其他条件不变。"
    assert "0 天" in _calculate("交付会推迟几天？", delay)["answer"]
    assert _calculate("交付会推迟几天？", delay.replace("唯一", "")) is None


def test_same_title_duplicates_and_numeric_exceptions():
    assert _calculate("本次能免于会签吗？", "超过8万元须额外会签，未超过该金额无需会签。本次恰好8万元。")["conclusion"] == "可以"
    assert _calculate("本次能免于会签吗？", "达到或超过8万元须会签，未超过该金额无需会签。本次恰好8万元。") is None
    assert _calculate("本次能免于会签吗？", "超过8万元须会签，未超过该金额无需会签。本次恰好8元。") is None


def test_generation_is_scoped_and_release_error_withheld(monkeypatch):
    from types import SimpleNamespace
    from app.modules.knowledge import qa_service as qa

    groups = [{"group_key": name, "title": title, "origin_kind": "file"}
              for name, title in [("x", "西侧管线"), ("y", "北侧管线")]]
    items = [dict(g, ref=f"file_version:{i}", is_latest=True, text=text, version_label="V1")
             for i, (g, text) in enumerate(zip(groups, ["必须验收通过才能投产。验收未通过。", "已通过。"]), 1)]
    monkeypatch.setattr(qa, "search_scoped", lambda *a, **kw: {"groups": groups, "items": items})
    monkeypatch.setattr(qa, "build_evolution_groups", lambda *a: {"groups": []})
    result = {"conclusion": "可以", "answer": "目前可投产 [ref:file_version:1]。", "current_basis_ref": "file_version:1"}

    def respond(req):
        assert req.user_payload["allowed_refs"] == ["file_version:1"]
        assert "北侧管线" not in req.user_payload["evidence"]
        return SimpleNamespace(data=result, cache_hit=False, latency_ms=0)

    monkeypatch.setattr(qa, "get_qa_gateway", lambda *a: SimpleNamespace(complete_structured=respond))
    events = list(qa.ask_qa_events(None, "西侧管线能否投产？"))
    assert events[0]["data"]["items"] == items
    done = events[-1]["data"]
    assert done["answer_mode"] == "withheld" and done["current_basis_ref"] == "" and not done["refs"]
    assert "目前可投产" not in done["text"]
    result.update(conclusion="不可以", answer="不可以，验收未通过（ref:file_version:1）。")
    done = list(qa.ask_qa_events(None, "西侧管线能否投产？"))[-1]["data"]
    assert done["refs"] == ["file_version:1"] and done["conclusion"] == "不可以"
    result.update(answer="不可以 [ref:file_version:2]。")
    done = list(qa.ask_qa_events(None, "西侧管线能否投产？"))[-1]["data"]
    assert done["answer_mode"] == "withheld" and done["hallucinated_refs"] == ["file_version:2"]


def test_no_hits_is_not_a_request_to_guess(monkeypatch):
    from app.modules.knowledge import qa_service as qa
    monkeypatch.setattr(qa, "search_scoped", lambda *a, **kw: {"groups": [], "items": []})
    monkeypatch.setattr(qa, "get_qa_gateway", lambda *a: pytest.fail("empty evidence"))
    events = list(qa.ask_qa_events(None, "问题"))
    assert [e["event"] for e in events] == ["sources", "evolution", "done"]
    assert events[-1]["data"]["conclusion"] == "未找到明确依据"


def test_conflict_does_not_become_a_definite_status():
    assert classify_answer("已经送达了吗？", "可以", "已送达") == "情况说明"
    assert classify_answer("需要送审吗？", "可以", "不需要。") == "情况说明"
    assert classify_answer("能上线了吗？", "不可以", "不可以。") == "不可以"
    assert unsupported_reason("情况说明", "完成了，两边尚未对齐 [ref:a]。", "", "双方未对齐")


def test_draft_cannot_supply_a_signed_amount_without_the_signed_clause():
    from app.modules.knowledge.qa_grounding import effective_version_evidence
    items = [
        {"text": "已批准并生效的上限为120元。", "group_key": "a", "is_final": True,
         "origin_kind": "file", "is_latest": False, "ref": "file_version:91"},
        {"text": "草案拟改为180元，尚未批准，现行规定不变。", "is_latest": True, "group_key": "a"},
    ]
    q = "现行报销上限是多少？"
    answer = "当前上限为 120 元。"
    assert effective_version_evidence(q, items, answer)[0] == "file_version:91"
    assert effective_version_evidence(q, items, "当前上限为180元。") == ("", "")
    assert effective_version_evidence("草案是多少？", items, answer) == ("", "")
    items[1]["group_key"] = "b"
    assert effective_version_evidence(q, items, answer) == ("", "")


def test_final_marker_does_not_grant_business_permission():
    answer = "可以。当前版本标记为定稿，具备提交效力 [ref:x]。"
    assert "定稿" in unsupported_reason("可以", answer, "", "已备案且复核通过。")
    assert not unsupported_reason("可以", answer, "", "本证明具备提交效力。")
    assert not unsupported_reason("情况说明", "标记为定稿 [ref:x]。", "", "已定稿。")


@pytest.mark.parametrize("source, expected", [
    ("到期前14天内可续期（含第14天）。本卡还剩14天到期。", True),
    ("到期前7天内可延期，含第7天。本合同还有7天到期。", True),
    ("到期前14天内可续期（不含第14天）。本卡还剩14天到期。", False),
    ("到期前14天内可续期（含第14天）。本卡还剩15天到期。", False),
    ("到期前14天内可续期（含第14天）。本卡还剩14天到期。另一张还有5天到期。", False),
    ("到期前14天内可续期（含第14天）。本卡并非还有14天到期。", False),
])
def test_explicit_window_note(source, expected):
    item = {"is_latest": True, "single_chunk": True, "text": source}
    assert bool(comparison_note([item])) == expected
    assert not comparison_note([item, item])
    assert not comparison_note([{**item, "single_chunk": False}])


def test_named_citations_require_one_to_one_visible_latest_documents():
    from app.modules.knowledge.qa_grounding import restore_named_refs

    a, b = "file_version:123", "file_version:456"
    docs = [dict(title=name, ref=ref, origin_kind="file", is_latest=True)
            for name, ref in [("会议决议", a), ("签收记录", b)]]
    text = "《签收记录》确认《会议决议》的要求。"
    basis = f"[ref:{a}] [ref:{b}]"
    assert restore_named_refs(text, basis, docs, {a, b}) == f"《签收记录》[ref:{b}]确认《会议决议》[ref:{a}]的要求。"
    assert restore_named_refs(text, f"{a}, {b}", docs, {a, b}) == restore_named_refs(text, basis, docs, {a, b})
    for field, items, valid in [(basis, docs, {a}), (basis, docs * 2, {a, b}),
                                (basis, [docs[0], {**docs[1], "is_latest": False}], {a, b}),
                                (basis.replace(b, a), docs, {a, b}), (basis + "未知", docs, {a, b})]:
        assert restore_named_refs(text, field, items, valid) == text
    for bad in (text.replace("会议决议", "其他材料"), text + f"[ref:{a}]", "没有文件名"):
        assert restore_named_refs(bad, basis, docs, {a, b}) == bad


def test_pending_decisions_keep_source_and_do_not_promote_unknowns():
    from app.modules.knowledge.qa_grounding import decision_excerpt

    def check(body, label="不可以", q="落日放行可以办吗？两边记录如何？", **extra):
        item = dict(title="落日放行", origin_kind="file", single_chunk=True, is_latest=True,
                    ref="file_version:3", text=body)
        return decision_excerpt(q, label, f"{label}。信息未知 [ref:file_version:3]", [{**item, **extra}])

    conflict = "仅签字后可通行。前台称签过，后台称未签，最终意见未核实。"
    for label in ["可以", "不可以", "未找到明确依据"]:
        classification, text = check(conflict, label)
        assert classification == "未找到明确依据" and conflict in text and "[ref:file_version:3]" in text
    assert check(conflict, "情况说明") is None
    assert check(conflict, single_chunk=False) is None
    assert check(conflict, is_latest=False) is None
    assert check(conflict + "[ref:file_version:9]") is None
    assert check(conflict, q="别的项目能办吗？") is None
    q = "落日放行可以吗？还缺什么？"
    assert check("放行须用印。用印状态未知。", q=q)[0] == "未找到明确依据"
    clear = "禁止无票入场。本次无票，是否预约未知。"
    assert check(clear, q=q)[0] == "不可以"
    assert check("持证即可放行。已经持证，是否预约未知。", "可以", q=q) is None


def test_colloquial_permission_does_not_drop_explicit_answer():
    assert classify_answer("今天能提交了么？", "可以", "可以，检查项已完成。") == "可以"
    assert classify_answer("合同已经寄出了么？", "可以", "已寄出。") == "情况说明"
    assert classify_answer("现在能发版了么？", "不可以", "不可以，尚未验收。") == "不可以"


def _direction(query, text, **extra):
    from app.modules.knowledge.qa_grounding import directional_answer
    item = dict(title="春湖试行", text=text, origin_kind="file", single_chunk=True,
                is_latest=True, ref="file_version:6")
    return directional_answer("春湖试行" + query, [{**item, **extra}])


def test_only_if_and_if_are_not_equivalent():
    q = "本次可以进场吗？"
    assert _direction(q, "只有登记成功才能进场。本次已登记成功。")["conclusion"] == "未找到明确依据"
    assert _direction(q, "只有登记成功才能进场。本次未登记成功。")["conclusion"] == "不可以"
    assert _direction(q, "登记成功即可进场。本次未登记成功。")["conclusion"] == "未找到明确依据"
    assert _direction(q, "登记成功即可进场。本次已登记成功。") is None
    assert _direction("没有证件就一定不能进场吗？", "凭证件即可进场。")["conclusion"] == "未找到明确依据"
    assert _direction("只要核验通过就能进场吗？", "只有通过核验才能进场。")["conclusion"] == "未找到明确依据"


@pytest.mark.parametrize("source", [
    "登记成功即可进场。本次未登记成功。但领取通行证也可以进场。",
    "只有登记成功或持证才能进场。本次未登记成功。",
    "只有登记成功才能进场。他人未登记成功。",
    "只有登记成功才能进场。本次未登记成功，已获豁免。",
    "未登记即可进场。本次未登记。",
])
def test_do_not_collapse_exceptions_alternatives_or_subjects(source):
    assert _direction("本次能进场吗？", source) is None


def test_direction_respects_scope_and_matching_actions():
    rule = "只有报备才能进场。本次已报备。"
    for kwargs in ({"single_chunk": False}, {"is_latest": False}, {"origin_kind": "task"}):
        assert _direction("本次能进场吗？", rule, **kwargs) is None
    assert _direction("本次可以退场吗？", rule) is None


def test_passage_selection_prefers_exceptions_and_uncovered_details():
    from app.modules.knowledge.qa_service import _complementary_chunks
    rows = [dict(chunk_id=str(i), seq=i, text=s) for i, s in enumerate([
        "地址是北门", "地址是北门", "装订要求", "截止到17点", "例外：临时卡不得进入",
    ])]
    chosen = _complementary_chunks(rows, rows[:1], "地址在哪、最晚几点？", "办事处", {"2": 1})
    assert [x["seq"] for x in chosen] == [4, 3]


def test_long_source_does_not_evict_the_next_source():
    from app.modules.knowledge.qa_service import build_qa_context_text
    groups = [dict(group_key=k, title=k, origin_kind="file") for k in ("fileA", "fileB")]
    items = [dict(group_key=g["group_key"], chunk_id=i, is_latest=True,
                  ref=f"file_version:{i}", text=("字" * 600 if i == 0 else "完结")) for i, g in enumerate(groups)]
    text = build_qa_context_text(dict(groups=groups, items=items), [], max_chars=250)
    assert len(text) <= 250 and "完结" in text and "[ref:file_version:0]" in text


def test_provisional_numbers_require_same_units_distinct_files_and_explicit_question():
    from app.modules.knowledge.qa_grounding import pending_counts

    group = [dict(group_key=t, title=t, ref=f"file_version:{i}", text=s, origin_kind="file",
                  single_chunk=True, is_latest=True)
             for i, (t, s) in enumerate([("统计甲表", "有9箱，待核实。"), ("统计乙表", "有7箱，等待确认。")])]
    q = "统计甲表和统计乙表能确定总数吗？"
    out = pending_counts(q, group)
    assert out["conclusion"] == "未找到明确依据"
    assert all(f"[ref:{x['ref']}]" in out["answer"] and x["text"] in out["answer"] for x in group)
    for edit in ({"text": "有7人，待核实。"}, {"text": "有9箱，待核实。"}, {"is_latest": False},
                 {"text": "有7箱，已确定。"}, {"group_key": group[0]["group_key"]}):
        assert pending_counts(q, [group[0], {**group[1], **edit}]) is None
    assert pending_counts(q + "分别列出", group) is None


def test_literal_explanation_retains_decision_and_does_not_drop_qualifications():
    from app.modules.knowledge.qa_grounding import conditional_excerpt

    it = dict(title="南苑入学", origin_kind="file", is_latest=True, single_chunk=True,
              ref="file_version:1", text="提交申请即可报名。本次已提交申请。")
    q = "南苑入学本次可以报名吗？"
    a = "可以，用户已确认提交申请 [ref:file_version:1]"
    out = conditional_excerpt(q, "可以", a, [it])
    assert "用户" not in out and it["text"] in out and "[ref:file_version:1]" in out
    assert not conditional_excerpt(q, "不可以", a, [it])
    assert not conditional_excerpt(q, "可以", a + "但仍需审批", [it])
    assert not conditional_excerpt(q, "可以", a, [{**it, "text": it["text"] + "另有条件。"}])


def test_query_word_order_and_subject_safety():
    assert classify_answer("去哪个窗口，最晚几点？", "可以", "17点") == "情况说明"
    assert _direction("没有凭证就一定不能办理吗？", "凭凭证即可办理。本次没有凭证，另一凭证可用。") is None
    assert _direction("只要登记就能办理吗？", "只有登记才能办理。")["conclusion"] == "未找到明确依据"


def test_bare_title_citations_only_for_joint_facts_without_ambiguity():
    from app.modules.knowledge.qa_grounding import restore_named_refs

    docs = [dict(title=t, ref=f"file_version:{i}", origin_kind="file", is_latest=True)
            for i, t in enumerate(["春园值班", "秋园值班"])]
    valid = {x["ref"] for x in docs}
    basis = "file_version:0,file_version:1"
    answer = "秋园值班是王林，春园值班是黄宁。"
    assert restore_named_refs(answer, basis, docs, valid) == answer
    assert restore_named_refs(answer, basis, docs, valid, joint_fact=True) == (
        "秋园值班[ref:file_version:1]是王林，春园值班[ref:file_version:0]是黄宁。")
    for text in (answer + "春园值班", "春园值班是黄宁。", "《秋园值班》是王林，春园值班是黄宁。"):
        assert restore_named_refs(text, basis, docs, valid, joint_fact=True) == text


def test_unconfirmed_necessary_condition_uses_original_evidence_only():
    from app.modules.knowledge.qa_grounding import conditional_excerpt

    it = dict(title="青浦进站", origin_kind="file", is_latest=True, single_chunk=True,
              ref="file_version:1", text="只有持票才能进站。其他条件未记录。")
    result = conditional_excerpt("青浦进站单凭持票能确定可以进站吗？", "未找到明确依据",
                                 "无法确定，还缺年龄和身份信息。", [it])
    assert "年龄" not in result and it["text"] in result and "[ref:file_version:1]" in result


def test_ui_scope_disambiguates_only_implicit_objects():
    from app.modules.knowledge.qa_grounding import contextual_sources

    groups = [{"group_key": t, "title": t} for t in ("东站", "南站")]
    items = [dict(g, text="票务截止时间", module_id=i, stage_id=i + 7, module_name=g["title"])
             for i, g in enumerate(groups, 1)]
    search = dict(groups=groups, items=items)
    for ctx in ({"module_id": 2}, {"stage_id": 9}, {"module_id": 2, "stage_id": 9}):
        picked, prompt = contextual_sources("这个票务什么时候停？", search, ctx)
        assert not prompt and picked["items"] == items[1:] and picked["groups"] == groups[1:]
    assert contextual_sources("这个票务什么时候停？", search, {})[1]
    assert contextual_sources("这个票务什么时候停？", search, {"module_id": 1, "stage_id": 9})[1]
    assert contextual_sources("这个票务什么时候停？", search, {"module_id": True})[1]
    assert contextual_sources("比较这两个模块的票务", search, {}) == (search, "")
    items[0]["title_exact"] = True
    assert contextual_sources("东站票务", search, {"module_id": 2}) == (search, "")


def test_scoped_version_evidence_is_chronological_and_avoids_out_of_scope_previews():
    from app.modules.knowledge.qa_service import build_qa_context_text

    nodes = [dict(ref=f"file_version:{i}", date=f"2026-01-0{i}", version_label=f"V{i}",
                  preview_text=f"第{i}期", is_latest=i == 3) for i in (1, 2, 3)]
    group = dict(group_key="m", origin_kind="file", title="制度", scope_refs=["file_version:1", "file_version:3"])
    search = dict(groups=[group], items=[dict(group_key="m", text="第3期", ref="file_version:3",
                                               is_latest=True, single_chunk=True, chunk_id=3)])
    history = [dict(group_key="m", axis_type="version", nodes=nodes)]
    text = build_qa_context_text(search, history)
    assert text.index("第1期") < text.index("第3期")
    assert "第2期" not in text and "file_version:2" not in text


def test_version_quote_does_not_guess_shared_or_unseen_values():
    from app.modules.knowledge.qa_grounding import version_quotes

    nodes = [dict(ref="a", preview_text="租金每月300元。"), dict(ref="b", preview_text="提案每月460元。")]
    history = [dict(axis_type="version", nodes=nodes)]
    answer = "现行300元，拟议460元 [ref:b]"
    assert version_quotes(answer, history, {"a", "b"}) == [("a", "租金每月300元")]
    assert not version_quotes(answer, history, {"b"})
    nodes[1]["preview_text"] += "目前300元。"
    assert not version_quotes(answer, history, {"a", "b"})


def test_unresolved_branch_never_overrides_a_known_prohibition():
    from app.modules.knowledge.qa_grounding import branch_gap

    item = dict(title="松台凭证", origin_kind="file", single_chunk=True, is_latest=True,
                text="正式用户可领取，临时用户须先验证。记录未说明是哪类用户。")
    q = "松台凭证能领吗？"
    assert branch_gap(q, [item]) == item["text"]
    assert not branch_gap(q, [item, item])
    assert not branch_gap(q, [{**item, "text": item["text"] + "本次核验已明确拒绝。"}])
    assert not branch_gap(q, [{**item, "text": "登记后可领，需出示原件。联系电话未记录。"}])
    assert not branch_gap("松台凭证原文怎么说？", [item])


def test_missing_sources_are_quoted_only_when_complete_and_visible():
    from app.modules.knowledge.qa_grounding import supporting_quotes

    docs = [dict(title=t, ref=str(i), group_key=t, text=t+"：信息"+str(i), is_latest=True,
                 single_chunk=True, origin_kind="file") for i, t in enumerate(["甲班组", "乙班组", "丙班组"])]
    assert supporting_quotes(docs, "信息0[ref:0]，信息1[ref:1]", {"0", "1", "2"}) == [
        ("2", "《丙班组》：“信息2”")]
    assert not supporting_quotes(docs, "信息0", {"0", "1"})
    docs[1]["single_chunk"] = False
    assert not supporting_quotes(docs, "信息0", {"0", "1", "2"})


def test_colloquial_feasibility_is_not_an_already_completed_action():
    assert classify_answer("今晚这张票还买得了吗？", "不可以", "不可以，已售罄。") == "不可以"
    assert classify_answer("申请人取得了吗？", "可以", "已取得。") == "情况说明"


def test_explicit_primary_citation_requires_exact_quoted_clause_and_other_references():
    from app.modules.knowledge.qa_grounding import cited_primary_title

    clause = "两个签章齐备方可调拨"
    docs = [dict(ref="a", single_chunk=True, is_latest=True, origin_kind="file",
                 title="调拨细则", text=clause + "。"), dict(ref="b"), dict(ref="c")]
    answer = f"《调拨细则》规定{clause}。甲已签[ref:b]，乙已签[ref:c]。"
    assert "《调拨细则》[ref:a]" in cited_primary_title(answer, "a", docs)
    for bad in (answer.replace("两个", "一个"), answer.replace("[ref:c]", ""), answer.replace("细则", "规则")):
        assert cited_primary_title(bad, "a", docs) == bad
    assert cited_primary_title(answer, "d", docs) == answer
    assert cited_primary_title(answer, "a", docs + docs[:1]) == answer


def test_version_reference_requires_explicit_primary_and_unique_verbatim_quote():
    from app.modules.knowledge.qa_grounding import recover_version_quote
    nodes = [dict(ref="x", preview_text="原文：标准为二十箱。"), dict(ref="y", preview_text="新规：提案改为三十箱，待核实。")]
    proof = nodes[1]["preview_text"]
    text = "提案改为三十箱，待核实。"
    assert recover_version_quote(text, "y", nodes, proof).endswith("[ref:y]")
    assert not recover_version_quote(text, "x", nodes, proof)
    assert not recover_version_quote(text, "", nodes, proof)
    assert not recover_version_quote(text, "y", nodes, "未提供")
    assert not recover_version_quote("提案改为三十一箱。", "y", nodes, proof)
    nodes[0]["preview_text"] = proof
    assert not recover_version_quote(text, "y", nodes, proof)

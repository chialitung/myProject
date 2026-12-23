from __future__ import annotations

import inspect

from app.modules.ai.pipeline.narrative import build_narrative_with_llm


def test_narrative_signature_and_grounded_pass():
    sig = inspect.signature(build_narrative_with_llm)
    assert list(sig.parameters.keys()) == ["facts", "slots", "llm_call"]

    facts = {
        "F-DONE": {"fact_id": "F-DONE", "value": 12, "label": "完成任务"},
        "F-RISK": {"fact_id": "F-RISK", "value": 3, "label": "未结风险"},
        "report_date": "2026-12-20",
    }
    slots = [
        {"slot_key": "overview", "title": "总体进展", "skeleton": "本周完成任务 12 项，未结风险 3 项。", "cited_fact_ids": ["F-DONE", "F-RISK"]},
        {"slot_key": "manual", "title": "手工栏", "skeleton": "手工原文 999 不可动", "edited_by_user": 1},
    ]
    calls = []

    def llm_call(system_prompt, user_payload, response_schema):
        calls.append((system_prompt, user_payload, response_schema))
        assert all(s["slot_key"] != "manual" for s in user_payload["slots"])
        return {
            "slots": [
                {"slot_key": "overview", "narrative_md": "本周共完成 12 项任务（12月20日统计），当前未结风险为 3 项，整体稳步推进。", "cited_fact_ids": ["F-DONE", "F-RISK", "F-INVENTED"]},
                {"slot_key": "manual", "narrative_md": "模型试图覆盖手工内容"},
            ]
        }

    out = build_narrative_with_llm(facts, slots, llm_call)
    assert out["quality_review"] == "passed"
    by_key = {s["slot_key"]: s for s in out["slots"]}
    assert by_key["overview"]["quality_review"] == "passed"
    assert "F-INVENTED" not in by_key["overview"]["cited_fact_ids"]
    assert by_key["manual"]["narrative_md"] == "手工原文 999 不可动"  # edited_by_user preserved
    assert len(calls) == 1


def test_ungrounded_number_local_fix_retry_once():
    facts = {"F-CNT": {"fact_id": "F-CNT", "value": 8}}
    slots = [{"slot_key": "s1", "skeleton": "完成 8 项工作。"}]
    calls = []

    def llm_call(sys_p, payload, schema):
        calls.append(payload)
        if len(calls) == 1:
            return {"slots": [{"slot_key": "s1", "narrative_md": "本周完成 8 项工作，效率提升 47%。", "cited_fact_ids": ["F-CNT"]}]}
        assert payload["slots"][0]["forbidden_ungrounded_numbers"] == ["47"]
        return {"slots": [{"slot_key": "s1", "narrative_md": "本周顺利完成 8 项重点工作，推进有序。", "cited_fact_ids": ["F-CNT"]}]}

    out = build_narrative_with_llm(facts, slots, llm_call)
    assert len(calls) == 2
    assert out["quality_review"] == "passed"
    assert "47" not in out["slots"][0]["narrative_md"]


def test_ungrounded_number_fallback_to_skeleton_review_required():
    facts = {"F-CNT": {"fact_id": "F-CNT", "value": 5}}
    sk = "事实骨架：完成 5 项里程碑。"
    slots = [{"slot_key": "s1", "skeleton": sk}]
    calls = []

    def llm_call(sys_p, payload, schema):
        calls.append(1)
        return {"slots": [{"slot_key": "s1", "narrative_md": "完成 5 项里程碑，超额达成 99 项目标。"}]}

    out = build_narrative_with_llm(facts, slots, llm_call)
    assert len(calls) == 2  # initial + exactly 1 correction retry
    s = out["slots"][0]
    assert s["narrative_md"] == sk
    assert s["quality_review"] == "review_required"
    assert "99" in s["ungrounded_numbers"]
    assert out["quality_review"] == "review_required"


def test_llm_exception_safe_fallback():
    def failing(sys_p, payload, schema):
        raise RuntimeError("provider down")

    out = build_narrative_with_llm({"v": 4}, [{"slot_key": "a", "skeleton": "共 4 项"}], failing)
    assert out["slots"][0]["narrative_md"] == "共 4 项"

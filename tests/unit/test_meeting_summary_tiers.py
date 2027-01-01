import json
from types import SimpleNamespace

import httpx

from app.modules.ai.gateway import LlmRequest
from app.modules.ai.providers import DeepSeekProvider
from app.modules.meetings import insights, minute_evidence, minute_review


def claim(category, refs, text, kind="明确表达", reason=""):
    return dict(category=category, speaker=0, kind=kind, text=text, refs=refs, reason=reason)


def test_flash_prompt_is_separate_and_teaches_tone_and_condition_boundaries():
    assert insights.FLASH_VERSION != insights.VERSION
    p = insights.FLASH_MINUTE_PROMPT
    assert p != insights.MINUTE_PROMPT and len(p) <= 3200
    for keyword in ("提议", "倾向", "条件", "例外", "说话人", "refs", "json"):
        assert keyword.lower() in p.lower()
    # Prompt text must not be stitched from benchmark case phrases.
    assert "山地步道" not in p and "展柜温度" not in p
    rows = [{"id": 11, "speaker": 1, "text": "定在某天"}]
    assert insights.flash_minute_prompt(rows).startswith(p)


def test_flash_review_light_pipeline_preserves_semantic_pending_and_tone():
    rows = [
        {"id": 11, "speaker": 1, "text": "茶水还要不要换桶装水？"},
        {"id": 12, "speaker": 3, "text": "押金退到哪个账户财务还没核对清楚"},
        {"id": 13, "speaker": 1, "text": "讲解改由说话人3负责，名单周三给我"},
    ]
    initial = [
        claim("待确认", [11], "桶装水方案待确认"),
        claim("待确认", [12], "押金退还账户待确认"),
        claim("行动项", [13], "说话人3核对押金账目"),
    ]
    review = [claim("待确认", [12], "押金退还账户尚未明确")]
    merged = minute_review.reconcile_light(rows, initial, review)
    texts = [(x["category"], x["text"]) for x in merged]
    # Cross-section review refines wording for the same fact; semantic pending survives.
    assert ("待确认", "押金退还账户尚未明确") in texts
    assert ("待确认", "押金退还账户待确认") not in texts
    assert ("行动项", "说话人3核对押金账目") in texts
    # Light mode must not fabricate regex supplements or rewrite items on its own.
    assert not any(x["category"] == "议题" and "茶水" in x["text"] for x in merged)
    checked = minute_evidence.check_light(rows, merged)
    assert checked == merged


def test_analyze_advanced_uses_flash_prompt_and_light_postprocess():
    # Long enough to force multiple minute batches and one cross-section review.
    rows = [{"id": i, "speaker": 1, "text": "核对资料进展说明" * 40} for i in range(1, 30)]
    rows[0]["text"] = "提议用蓝色封面。"
    rows[-1]["text"] = "押金账户还没核对清楚"
    seen_prompts = []

    def complete(prompt, payload, schema):
        seen_prompts.append(prompt)
        turns = payload["turns"]
        if "仅整理逐人分析" in prompt:
            items = [dict(category="观点", speaker=1, kind="明确表达", text="发言", refs=[turns[0]["id"]], reason="")]
        elif "跨段原文" in prompt:
            items = [claim("待确认", [turns[-1]["id"]], "押金退还账户尚未明确")]
        else:
            ref = turns[-1]["id"]
            items = [claim("待确认", [ref], "押金退还账户还没核对清楚")]
        return SimpleNamespace(data={"items": items}, model="deepseek-flash", finish_reason="stop")

    result = insights.analyze(rows, complete, lambda *a: None, tier="advanced")
    assert result["version"] == insights.FLASH_VERSION
    assert result["tier"] == "advanced"
    assert any(insights.FLASH_MINUTE_PROMPT in p for p in seen_prompts)
    assert any(minute_review.FLASH_REVIEW in p for p in seen_prompts)
    # Original 1-based turn ids must be restored, not offset batch ids.
    assert all(max(c["refs"]) <= len(rows) for c in result["items"])


def test_reconcile_light_cross_category_resolution_removes_resolved_pendings():
    # Cross-category fix belongs to the meeting-flash-2 post-processing iteration.
    assert insights.FLASH_VERSION == "meeting-flash-5"
    rows = [
        {"id": 2, "speaker": 4, "text": "义卖收款码用学校的还是个人的，还没问财务呢。"},
        {"id": 5, "speaker": 1, "text": "卡纸用厚的还是薄的还没选。"},
        {"id": 9, "speaker": 4, "text": "刚问过财务了，统一用学校的收款码，个人码不用，这条定了。"},
    ]
    initial = [
        claim("待确认", [2], "收款码使用学校的还是个人的尚未确定"),
        claim("待确认", [5], "卡纸用纸厚度方案待定"),
    ]
    # Review cites the old turn (2) plus the later answer turn (9) as a final decision.
    review = [claim("决议", [2, 9], "收款统一使用学校的收款码，不用个人码")]
    out = minute_review.reconcile_light(rows, initial, review)
    texts = [x["text"] for x in out if x["category"] == "待确认"]
    # Old answered pending removed cross-category; unrelated pending on another topic kept.
    assert texts == ["卡纸用纸厚度方案待定"]


def test_reconcile_light_cross_category_resolution_for_actions_and_query():
    rows = [
        {"id": 3, "speaker": 2, "text": "通风橱的年检校准我来做，这周五前做完。"},
        {"id": 8, "speaker": 2, "text": "我把外箱标签打印好，周六前打完。"},
        {"id": 10, "speaker": 4, "text": "通风橱校准这事定了，改由第三方计量所承担。"},
        {"id": 20, "speaker": 4, "text": "去查一下这批滤芯还剩多少库存。"},
        {"id": 30, "speaker": 1, "text": "查到了，这批滤芯库存还剩八十只。"},
        {"id": 40, "speaker": 1, "text": "签到台改放北门内侧，这个定了。"},
    ]
    initial = [
        claim("行动项", [3], "说话人2这周五前完成通风橱年检校准"),
        claim("决议", [10], "通风橱校准改由第三方计量所承担"),
        claim("行动项", [8], "说话人2周六前打印外箱标签"),
        claim("行动项", [20], "说话人4去查询这批滤芯的库存数量"),
        claim("议题", [30], "这批滤芯库存已查明，还剩八十只"),
        claim("待确认", [8], "包装标签字体还没有确认"),
        claim("决议", [40], "签到台改放北门内侧"),
    ]
    out = minute_review.reconcile_light(rows, initial, [])
    texts = [x["text"] for x in out]
    assert "说话人2这周五前完成通风橱年检校准" not in texts
    assert "说话人4去查询这批滤芯的库存数量" not in texts
    # Unrelated action and pending stay intact.
    assert "说话人2周六前打印外箱标签" in texts
    assert "包装标签字体还没有确认" in texts
    # Unrelated location decision does not delete tasks and is itself preserved.
    assert any("签到台改放北门内侧" in t for t in texts)


def test_reconcile_light_cross_category_keeps_later_task_after_reassignment():
    rows = [
        {"id": 1, "speaker": 2, "text": "包装礼盒我来做，周五前包好。"},
        {"id": 2, "speaker": 1, "text": "包装礼盒改由说话人3负责，说话人2不用包了。"},
        {"id": 6, "speaker": 2, "text": "包装不用我了，我改去核对四十根缆绳，后天上午前核对完。"},
    ]
    initial = [
        claim("行动项", [1], "说话人2周五前包装礼盒"),
        claim("行动项", [6], "说话人2后天上午前核对四十根缆绳"),
    ]
    review = [claim("决议", [2], "包装礼盒改由说话人3负责")]
    out = minute_review.reconcile_light(rows, initial, review)
    texts = [x["text"] for x in out]
    # Only the task on an earlier turn than the reassignment is superseded.
    assert "说话人2周五前包装礼盒" not in texts
    assert "说话人2后天上午前核对四十根缆绳" in texts


def test_deepseek_provider_disable_thinking_flag():
    seen_bodies = []

    def respond(request):
        body = json.loads(request.content)
        seen_bodies.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"items":[]}'}, "finish_reason": "stop"}],
                "model": "deepseek-flash",
                "usage": {},
            },
        )

    provider = DeepSeekProvider(
        api_key="unused",
        model="deepseek-flash",
        temperature=0,
        disable_thinking=True,
        transport=httpx.MockTransport(respond),
    )
    out = provider.complete(
        LlmRequest("meeting_insights_advanced", "meeting-flash-1", "sys", {"turns": []}, {})
    )
    assert out.finish_reason == "stop"
    assert seen_bodies[0]["thinking"] == {"type": "disabled"}
    assert seen_bodies[0]["temperature"] == 0.0

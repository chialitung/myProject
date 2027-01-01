"""Tests for tier-specific speaker-analysis prompts and shared personal postprocess (P0+P1)."""

from types import SimpleNamespace

from app.modules.meetings import insights


def claim(category, speaker, refs, text, kind="明确表达", reason=""):
    return dict(category=category, speaker=speaker, kind=kind, text=text, refs=list(refs), reason=reason)


def test_versions_and_minutes_prompts_unchanged():
    assert insights.VERSION == "meeting-15"
    assert insights.FLASH_VERSION == "meeting-flash-5"


def test_plan_personal_prompts_differ_by_tier_and_keep_marker():
    rows = [dict(id=1, speaker=1, text="我主张方案A"), dict(id=2, speaker=2, text="我反对")]
    pn = [p for _, kinds, p in insights.plan(rows, "normal") if kinds == insights.PERSONAL]
    pa = [p for _, kinds, p in insights.plan(rows, "advanced") if kinds == insights.PERSONAL]
    assert pn and pa
    assert all("仅整理逐人分析" in p for p in pn + pa)
    assert all("宁缺毋滥" in p for p in pn)
    assert all("不可只写要求" not in p for p in pn), pn[0]
    assert all("宁缺毋滥" not in p or "已拍板" in p for p in pa)
    assert pn[0] != pa[0]

    # Minutes prompts must stay identical to the shipped minute prompt builders.
    mn = [p for _, kinds, p in insights.plan(rows, "normal") if kinds == insights.MINUTES]
    ma = [p for _, kinds, p in insights.plan(rows, "advanced") if kinds == insights.MINUTES]
    encoded = [dict(r, id=r["id"] + 10) for r in rows]
    assert mn == [insights.minute_prompt(encoded)]
    assert ma == [insights.flash_minute_prompt(encoded)]


def test_validate_multi_ref_request_keeps_model_text_and_single_ref_fallback():
    rows = [
        dict(id=1, speaker=1, text="我希望下周二前给报价，别拖。"),
        dict(id=2, speaker=1, text="预算也得卡在五千以内。"),
    ]
    multi = [claim("要求", 1, [1, 2], "预算五千以内且下周二前给报价")]
    out, bad = insights.validate({"items": multi}, rows, insights.PERSONAL)
    assert bad == 0 and out[0]["text"] == "预算五千以内且下周二前给报价"

    # Single-ref fallback with shifted time word still restores source wording.
    single = [claim("要求", 1, [1], "周三前给报价")]
    out2, bad2 = insights.validate({"items": single}, rows, insights.PERSONAL)
    assert bad2 == 0 and out2[0]["text"] == rows[0]["text"]


def test_merge_personal_across_batches_and_kind_reason_consistency():
    items = [
        claim("观点", 1, [1], "我倾向暖色方案", "明确表达", ""),
        claim("观点", 1, [10], "整体倾向用暖色调，觉得比较稳", "AI推断", "从两次提到暖色判断"),
        claim("观点", 1, [2], "签到地点定在二楼报告厅"),
        claim("观点", 2, [3], "我倾向暖色方案"),
        claim("要求", 1, [4], "音响必须提前两小时调试"),
    ]
    merged = insights._merge_personal(items)
    # First two same-speaker same-category overlap merge with union refs and non-empty reason for AI推断.
    m = [x for x in merged if x["category"] == "观点" and x["speaker"] == 1 and set(x["refs"]) & {1, 10}]
    assert len(m) == 1 and set(m[0]["refs"]) == {1, 10}
    if m[0]["kind"] == "AI推断":
        assert m[0]["reason"]
    # Unrelated item stays; other speaker's identical text stays separate.
    assert any(x["speaker"] == 1 and "签到地点" in x["text"] for x in merged)
    assert any(x["speaker"] == 2 and "暖色" in x["text"] for x in merged)
    assert any(x["category"] == "要求" for x in merged)


def test_analyze_merges_personal_across_speaker_batches_without_touching_minutes():
    # One speaker with enough text to exceed one 2100-char batch -> multiple PERSONAL calls for speaker 1.
    rows = []
    for i in range(1, 50):
        rows.append(dict(id=i, speaker=1, text=f"第{i}段补充材料细节说明，我们整体还是倾向用纸质登记方案比较稳妥可靠，反复说明。"))
    calls = []

    def complete(prompt, payload, schema):
        calls.append(prompt)
        if "仅整理逐人分析" in prompt:
            tids = [t["id"] for t in payload["turns"]]
            return SimpleNamespace(
                data={"items": [claim("观点", 1, [tids[0]], "倾向用纸质登记方案，觉得稳妥")]}, model="m", finish_reason="stop"
            )
        t0 = payload["turns"][0]["id"]
        return SimpleNamespace(
            data={"items": [claim("决议", 0, [t0], "纸质登记方案定了")]}, model="m", finish_reason="stop"
        )

    res = insights.analyze(rows, complete, lambda *a: None, tier="normal")
    personal = [x for x in res["items"] if x["speaker"] == 1 and x["category"] == "观点"]
    # Multiple personal batches produced repeated claims; P0 must merge them into far fewer consolidated items.
    personal_calls = sum(1 for p in calls if "仅整理逐人分析" in p)
    assert personal_calls >= 2
    assert len(personal) <= 2, (personal_calls, personal)
    # All refs of merged personal items belong to speaker 1 and cover union of batches.
    assert all(r in range(1, 50) for x in personal for r in x["refs"])
    assert len({r for x in personal for r in x["refs"]}) >= personal_calls

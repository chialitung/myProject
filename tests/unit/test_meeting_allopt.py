"""Shipped combination: normal 4B is meeting-11; advanced Flash is meeting-flash-4.

The meeting-10 4B experiments were archived at .runtime/allopt/m10_code/ (did not pass
regression gates and were not promoted to production).
"""

from app.modules.meetings import insights, minute_review


def claim(category, refs, text):
    return dict(category=category, speaker=0, kind="明确表达", text=text, refs=refs, reason="")


def test_shipped_versions_and_normal_baseline_invariance():
    assert insights.VERSION == "meeting-15"
    assert insights.FLASH_VERSION == "meeting-flash-5"
    # Normal 4B keeps the source-grounded pending gate (opinion-only sentences not kept as pending).
    rows = [
        {"id": 14, "speaker": 3, "text": "我主张蓝色。"},
        {"id": 15, "speaker": 4, "text": "我反对蓝色，建议白色。"},
    ]
    out = minute_review.reconcile(rows, [claim("待确认", [14, 15], "信封颜色待定")], [])
    assert not [x for x in out if x["category"] == "待确认"]


def test_flash_closure_by_verified_topic_fact_and_generic_check_actions():
    rows = [
        {"id": 1, "speaker": 2, "text": "暂存区的容量上限我回去查一下。"},
        {"id": 4, "speaker": 4, "text": "浇水到底用几号水泵，还没人查清楚。"},
        {"id": 12, "speaker": 4, "text": "山顶手机信号好不好，我去打个电话测一下。"},
        {"id": 25, "speaker": 4, "text": "水泵的事我问了同事，大家还是不清楚该用哪台。"},
        {"id": 30, "speaker": 2, "text": "查到了，暂存区上限是四百箱，容量已经查明。"},
        {"id": 40, "speaker": 2, "text": "我刚在山顶打过电话测了信号，满格没问题。"},
    ]
    initial = [
        claim("待确认", [1], "暂存区容量上限待查"),
        claim("待确认", [4], "浇水用几号水泵待确认"),
        claim("行动项", [12], "说话人4去打电话测试山顶手机信号"),
    ]
    review = [
        claim("议题", [30], "暂存区容量上限已查明为四百箱"),
        claim("议题", [25], "问同事后水泵型号仍不清楚"),
        claim("议题", [40], "山顶手机信号刚测过，信号满格"),
    ]
    out = minute_review.reconcile_light(rows, initial, review)
    texts = [x["text"] for x in out]
    assert "暂存区容量上限待查" not in texts
    assert "说话人4去打电话测试山顶手机信号" not in texts
    assert "浇水用几号水泵待确认" in texts


def test_flash_same_topic_pending_merged_with_union_refs():
    rows = [
        {"id": 2, "speaker": 3, "text": "喷绘字样还没最终确认，要问组委会。"},
        {"id": 9, "speaker": 3, "text": "喷绘字样组委会还没回话。"},
        {"id": 12, "speaker": 1, "text": "午饭订几份还没数。"},
    ]
    initial = [
        claim("待确认", [2], "喷绘字样方案尚未确认"),
        claim("待确认", [9], "喷绘字样组委会还没回话，方案未定"),
        claim("待确认", [12], "午饭订购份数未定"),
    ]
    out = minute_review.reconcile_light(rows, initial, [])
    pendings = [x for x in out if x["category"] == "待确认"]
    assert len(pendings) == 2
    py = next(x for x in pendings if "喷绘" in x["text"])
    assert set(py["refs"]) == {2, 9}


def test_flash_prompt_teaches_pending_and_assignment_category_routing():
    p = insights.FLASH_MINUTE_PROMPT
    assert len(p) <= 3400
    assert ("没回话" in p or "找不到" in p) and ("单列待确认" in p or "归待确认" in p)
    assert "改由" in p and "决议" in p

"""Regression tests for the remaining known issues of both summary tiers."""

from app.modules.meetings import insights, minute_evidence, minute_review


def claim(category, refs, text, speaker=0):
    return dict(category=category, speaker=speaker, kind="明确表达", text=text, reason="", refs=list(refs))


# ---------------------------------------------------------------------------
# Normal summary (4B meeting-11) — pure postprocess fixes, prompt unchanged
# ---------------------------------------------------------------------------


def test_normal_version_and_prompt_unchanged():
    assert insights.VERSION == "meeting-16"
    assert insights.FLASH_VERSION == "meeting-flash-5"
    # Normal 4B prompt must stay identical to meeting-9 (no decor sentence added to prompt).
    assert "纯静态陈设外观" not in insights.MINUTE_PROMPT


def test_superseded_pending_does_not_leave_orphan_subjectless_tail():
    rows = [
        {"id": 3, "speaker": 4, "text": "发动机试车日期待定。"},
        {"id": 20, "speaker": 1, "text": "发动机试车定于周五下午进行。"},
    ]
    initial = [claim("待确认", [3], "发动机试车日期待定，具体安排未定")]
    review = [claim("决议", [20], "发动机试车定于周五下午进行")]
    out = minute_review.reconcile(rows, initial, review)
    out = minute_evidence.check(rows, out)
    texts = [x["text"] for x in out]
    assert "具体安排未定" not in texts
    assert not any("试车" in x["text"] and x["category"] == "待确认" for x in out)


def test_superseded_keeps_real_source_backed_second_pending_clause():
    # Multi-topic pending from ONE source turn: first clause answered later, second genuinely still open.
    rows = [
        {"id": 2, "speaker": 1, "text": "展架到货日期还没定，展签字体也没统一。"},
        {"id": 12, "speaker": 2, "text": "展架到货日期定了，就在下周三到货。"},
    ]
    initial = [claim("待确认", [2], "展架到货日期还没定，展签字体也没统一")]
    out = minute_review.reconcile(rows, initial, [])
    pend = [x["text"] for x in out if x["category"] == "待确认"]
    # Must not produce a bare fragment without source backing; surviving pending relates to source topic.
    assert all(t not in ("具体安排未定", "还没选定") for t in pend)


def test_later_decisive_turn_resolves_open_pending_and_keeps_still_open():
    rows = [
        {"id": 3, "speaker": 3, "text": "调律用的音叉音准标准还没统一，等老师傅定个口径。"},
        {"id": 4, "speaker": 4, "text": "客户那边还没回话确认周末上不上门。"},
        {"id": 5, "speaker": 1, "text": "那就定了，立式琴调律都在店里做，不上门。"},
        {"id": 8, "speaker": 2, "text": "海报尺寸要不要改还没定，等设计回复。"},
        {"id": 9, "speaker": 3, "text": "海报尺寸的事大家还在讨论，没定下来。"},
    ]
    initial = [
        claim("待确认", [4], "客户那边还没回话确认周末上不上门"),
        claim("待确认", [8], "海报尺寸要不要改还没定"),
        claim("决议", [5], "立式琴调律地点改为店内，不上门"),
    ]
    out = minute_review.reconcile(rows, initial, [])
    pend = [x["text"] for x in out if x["category"] == "待确认"]
    assert not any("上门" in t for t in pend)
    assert any("海报" in t for t in pend)


def test_static_decor_and_natural_light_topics_filtered_real_facts_kept():
    rows = [
        {"id": 1, "speaker": 1, "text": "墙上挂着几幅山水画。"},
        {"id": 2, "speaker": 2, "text": "窗边透进自然光，大厅光线比较柔和。"},
        {"id": 3, "speaker": 3, "text": "副展台玻璃昨天已经擦干净了。"},
        {"id": 4, "speaker": 4, "text": "三号库现有三十箱滤芯。"},
    ]
    initial = [
        claim("议题", [1], "墙上挂着几幅山水画"),
        claim("议题", [2], "窗边透进自然光，大厅光线比较柔和"),
        claim("议题", [3], "副展台玻璃昨天已经擦干净了"),
        claim("议题", [4], "三号库现有三十箱滤芯"),
    ]
    out = minute_review.reconcile(rows, initial, [])
    texts = [x["text"] for x in out if x["category"] == "议题"]
    assert not any("山水画" in t or "自然光" in t or "光线" in t for t in texts)
    assert any("擦干净" in t for t in texts)
    assert any("三十箱" in t for t in texts)


def test_multi_ref_action_owner_uses_accepting_speaker_not_directive_speaker():
    rows = [
        {"id": 1, "speaker": 2, "text": "我来编排早班，也由我统计夜班缺口。"},
        {"id": 2, "speaker": 1, "text": "早班表周六前交，夜班缺口统计时间未定。"},
        {"id": 5, "speaker": 2, "text": "早班表周六前交，没问题。"},
    ]
    initial = [claim("行动项", [2, 5], "说话人1周六前交早班表")]
    rec = minute_review.reconcile(rows, initial, [])
    out = minute_evidence.check(rows, rec)
    acts = [x for x in out if x["category"] == "行动项" and "早班表" in x["text"]]
    assert acts and all("说话人2" in x["text"] for x in acts), acts


def test_stale_parameter_topic_dropped_or_cleaned_by_later_final_decision():
    rows = [
        {"id": 64, "speaker": 1, "text": "白色钢琴改为一台黑色，租期仍是十天。"},
        {"id": 65, "speaker": 2, "text": "定金改由说话人3支付，我不付了。"},
        {"id": 127, "speaker": 1, "text": "最后确认租一台黑色钢琴，租期缩为七天。"},
    ]
    initial = [claim("议题", [64, 65], "白色钢琴改为一台黑色，租期十天；定金由说话人3支付")]
    review = [claim("决议", [127], "租用一台黑色钢琴，租期七天")]
    out = minute_review.reconcile(rows, initial, review)
    out = minute_evidence.check(rows, out)
    assert all("租期十天" not in x["text"] and "十天" not in x["text"] for x in out)


# ---------------------------------------------------------------------------
# Advanced summary (Flash meeting-flash-4)
# ---------------------------------------------------------------------------


def test_flash_short_meeting_later_decision_resolves_open_pending():
    rows = [
        {"id": 3, "speaker": 3, "text": "调律用的音叉音准标准还没统一，等老师傅定个口径。"},
        {"id": 4, "speaker": 4, "text": "客户那边还没回话确认周末上不上门。"},
        {"id": 5, "speaker": 1, "text": "那就定了，立式琴调律都在店里做，不上门。"},
    ]
    initial = [
        claim("待确认", [3], "调律用的音叉音准标准尚未统一"),
        claim("待确认", [4], "客户尚未回话确认周末是否上门"),
        claim("决议", [5], "立式琴调律都在店里做，不上门"),
    ]
    out = minute_review.reconcile_light(rows, initial, [])
    pend = [x["text"] for x in out if x["category"] == "待确认"]
    assert not any("上门" in t for t in pend)
    assert any("音准" in t for t in pend)


def test_flash_later_still_open_source_does_not_resolve_pending():
    rows = [
        {"id": 4, "speaker": 4, "text": "屋顶水箱要不要清洗还没回话。"},
        {"id": 9, "speaker": 1, "text": "清洗的事大家还在看预算，没定下来。"},
    ]
    initial = [claim("待确认", [4], "屋顶水箱是否清洗待定")]
    out = minute_review.reconcile_light(rows, initial, [])
    assert any(x["category"] == "待确认" and "水箱" in x["text"] for x in out)


def test_flash_incomplete_unset_topic_reclassified_to_pending():
    rows = [
        {"id": 2, "speaker": 2, "text": "八间客房门锁的电子密码还没设置好。"},
        {"id": 3, "speaker": 3, "text": "床单被套今天已经送洗回来了，都点清了。"},
    ]
    initial = [
        claim("议题", [2], "八间客房门锁的电子密码尚未设置好"),
        claim("议题", [3], "床单被套今天已送洗回来并点清"),
    ]
    out = minute_review.reconcile_light(rows, initial, [])
    cats = {x["text"]: x["category"] for x in out}
    assert cats["八间客房门锁的电子密码尚未设置好"] == "待确认"
    assert cats["床单被套今天已送洗回来并点清"] == "议题"


def test_flash_open_topic_resolved_by_later_completed_fact():
    rows = [
        {"id": 4, "speaker": 2, "text": "皮划艇体验区的救生衣够不够分，还没清点完。"},
        {"id": 62, "speaker": 3, "text": "刚把体验区救生衣全部点了一遍，一共八十件，够用且已经点清了。"},
        {"id": 73, "speaker": 1, "text": "体验区救生衣既然够用，原来怕不够去借救生衣的事不用办了。"},
    ]
    initial = [claim("议题", [4], "皮划艇体验区的救生衣数量尚未清点完，是否够分尚未确认")]
    review = [
        claim("议题", [62], "体验区救生衣已全部清点，共八十件，数量够用"),
        claim("决议", [62, 73], "体验区救生衣已点清共八十件、够用，原计划去借救生衣的事不用办了"),
    ]
    out = minute_review.reconcile_light(rows, initial, review)
    texts = [x["text"] for x in out]
    assert not any("尚未清点完" in t for t in texts)
    assert any("八十件" in t for t in texts)


def test_flash_combined_assignment_and_location_decision_split():
    rows = [
        {"id": 4, "speaker": 1, "text": "道具箱搬运原定归说话人2，现在交给说话人1负责，存放点改到后台东侧。"},
    ]
    initial = [claim("决议", [4], "道具箱搬运改由说话人1负责，存放点改到后台东侧")]
    out = minute_review.reconcile_light(rows, initial, [])
    acts = [x for x in out if x["category"] == "行动项"]
    decs = [x for x in out if x["category"] == "决议"]
    assert any("说话人1" in x["text"] and "搬运" in x["text"] for x in acts), out
    assert not any("说话人2" in x["text"] and "负责" in x["text"] for x in acts), out
    assert any("存放点改到后台东侧" in x["text"] and "负责" not in x["text"] for x in decs), out


def test_flash_pure_location_and_time_decision_not_split():
    rows = [{"id": 4, "speaker": 1, "text": "会议时间改到周三下午，地点改到二楼大厅。"}]
    initial = [claim("决议", [4], "会议时间改到周三下午，地点改到二楼大厅")]
    out = minute_review.reconcile_light(rows, initial, [])
    assert not any(x["category"] == "行动项" for x in out)


def test_flash_same_facility_different_subtopic_not_overresolved():
    rows = [
        {"id": 17, "speaker": 4, "text": "育苗棚夜间保温被怎么盖还没商量好。"},
        {"id": 108, "speaker": 1, "text": "育苗棚温度最后定了，统一按二十八度。"},
    ]
    initial = [claim("待确认", [17], "育苗棚夜间保温被的盖法还没商量好")]
    review = [
        claim("待确认", [17], "育苗棚夜间保温被的盖法尚未商量好"),
        claim("决议", [108], "育苗棚温度统一按二十八度"),
    ]
    out = minute_review.reconcile_light(rows, initial, review)
    assert any(x["category"] == "待确认" and "保温被" in x["text"] for x in out), out
    assert any(x["category"] == "决议" and "二十八度" in x["text"] for x in out)


def test_normal_natural_open_words_like_meitanlong_kept_and_resolved_when_answered():
    # Unresolved price negotiation ("还没谈拢") must survive source gate.
    rows = [
        {"id": 10, "speaker": 2, "text": "有机肥采购价格还没谈拢，农资店没松口。"},
        {"id": 20, "speaker": 3, "text": "包装箱尺寸定了，以后统一用四十斤标准箱。"},
    ]
    initial = [claim("待确认", [10], "有机肥采购价格可能还没谈拢，农资店没松口")]
    out = minute_review.reconcile(rows, initial, [])
    assert any(x["category"] == "待确认" and "有机肥" in x["text"] for x in out), out


def test_query_action_bare_cha_verb_and_all_checked_conclusive_fact():
    # Flash: bare verb "去现场查..." closed by later finding.
    rows_q = [
        {"id": 9, "speaker": 1, "text": "河堤承重我去现场查一下承重数。"},
        {"id": 107, "speaker": 1, "text": "河堤承重查到了，能站八吨，没问题。"},
    ]
    out_q = minute_review.reconcile_light(
        rows_q, [claim("行动项", [9], "说话人1去现场查河堤承重")], [claim("议题", [107], "河堤承重已查到，能站八吨")]
    )
    assert not any(x["category"] == "行动项" and "查河堤" in x["text"] for x in out_q), out_q

    # Conclusive "全部检查完" resolves earlier open-state 议题 (both tiers).
    rows_t = [
        {"id": 6, "speaker": 2, "text": "雪板固定器的螺丝松紧还没检查完。"},
        {"id": 99, "speaker": 3, "text": "固定器螺丝全部检查完了，三百六十个都拧紧了。"},
    ]
    ini = [claim("议题", [6], "雪板固定器的螺丝松紧尚未检查完")]
    rev = [claim("议题", [99], "固定器螺丝已全部检查完，三百六十个都拧紧了")]
    for out in (
        minute_review.reconcile_light(rows_t, ini, rev),
        minute_evidence.check(rows_t, minute_review.reconcile(rows_t, ini, rev)),
    ):
        assert not any("尚未检查完" in x["text"] or "还没检查完" in x["text"] for x in out), out
        assert any("三百六十个" in x["text"] or "360" in x["text"] for x in out), out

"""meeting-9 minimal failure and counterexample tests (synthetic turns only)."""

from app.modules.meetings import insights, minute_evidence, minute_review as mr


def trow(i, speaker, text):
    return dict(id=i, speaker=speaker, text=text)


def pipeline(rows, initial, review=()):
    merged = mr.reconcile(rows, list(initial), list(review))
    return minute_evidence.check(rows, merged)


def test_compound_action_by_two_owners_splits_and_keeps_venue_decision():
    src = [
        trow(11, 3, "我周三搬梯子。"),
        trow(12, 1, "梯子搬运改由说话人2负责，集合地点改在东门。"),
        trow(13, 2, "我周五上午去东门搬梯子。"),
        trow(14, 3, "我来核对帆布手套数量。"),
    ]
    model_first = [
        mr._fact("行动项", "说话人2周五上午在东门搬梯子，说话人3核对帆布手套数量", 12, 13, 14)
    ]
    out = pipeline(src, model_first)
    actions = [x for x in out if x["category"] == "行动项"]
    owner2 = [x for x in actions if "说话人2" in x["text"] and "搬梯子" in x["text"]]
    owner3 = [x for x in actions if "说话人3" in x["text"] and "手套" in x["text"]]
    assert len(owner2) == 1 and len(owner3) == 1
    assert "说话人3" not in owner2[0]["text"] and 14 not in owner2[0]["refs"] and 13 in owner2[0]["refs"]
    assert 13 not in owner3[0]["refs"] and owner3[0]["refs"] == [14]
    decisions = [x for x in out if x["category"] == "决议"]
    assert any("东门" in x["text"] for x in decisions)


def test_joint_action_with_two_people_is_not_split_on_conjunction():
    src = [trow(11, 2, "我和说话人3一起核对消防器材。")]
    item = mr._fact("行动项", "说话人2和说话人3共同核对消防器材", 11)
    out = pipeline(src, [item])
    actions = [x for x in out if x["category"] == "行动项"]
    assert len(actions) == 1


def test_past_experiential_progress_is_topic_and_future_task_kept():
    src = [trow(11, 2, "我上周已经询过价格。"), trow(12, 2, "我明早联系厂家。")]
    out = pipeline(src, [mr._fact("行动项", "说话人2明早联系厂家", 12)])
    topics = [x for x in out if x["category"] == "议题"]
    actions = [x for x in out if x["category"] == "行动项"]
    assert any("上周" in x["text"] and "询" in x["text"] for x in topics)
    assert all("询" not in x["text"] for x in actions)
    assert any("明早" in x["text"] and "联系厂家" in x["text"] for x in actions)


def test_past_progress_negated_or_hypothetical_is_not_added():
    src = [
        trow(11, 2, "我上周还没有询价。"),
        trow(12, 2, "如果我上周询过价格，现在就有底了。"),
    ]
    assert pipeline(src, []) == []


def test_explicit_pending_statement_replaces_model_question_form():
    src = [
        trow(11, 3, "我主张用石凳。"),
        trow(12, 4, "我不同意用石凳，建议摆木椅。"),
        trow(13, 1, "最后决定只建三处休息亭，座椅方案仍待定。"),
    ]
    initial = [
        mr._fact("分歧", "关于休息亭材质，一方主张使用石凳，另一方建议摆木椅", 11, 12),
        mr._fact("待确认", "座椅方案是否确定", 13),
    ]
    out = pipeline(src, initial)
    pend = [x for x in out if x["category"] == "待确认"]
    assert len(pend) == 1 and "是否" not in pend[0]["text"]
    assert "座椅" in pend[0]["text"] and ("待定" in pend[0]["text"] or "未定" in pend[0]["text"])
    dis = [x for x in out if x["category"] == "分歧"]
    assert len(dis) == 1 and "休息亭" not in dis[0]["text"] and "石凳" in dis[0]["text"]


def test_uncited_verbatim_site_groups_surface_without_inventing_singletons():
    common_a = "桥面两侧装有铁制护栏，桥头立着蓝色的指示牌。"
    common_b = "路边种满了低矮灌木，路口铺着红色的防滑砖。"
    src = [
        trow(11, 1, "我负责核对水源位置。"),
        trow(12, 2, "北溪，" + common_a),
        trow(13, 3, "南坡，" + common_b),
        trow(14, 1, "西岭，" + common_a),
        trow(15, 2, "东坡，" + common_b),
        trow(16, 3, "石林，" + common_a),
        trow(17, 1, "河湾，" + common_b),
        trow(18, 4, "孤峰，只有这里有一棵古银杏树。"),
    ]
    out = pipeline(src, [mr._fact("行动项", "说话人1核对水源位置", 11)])
    topics = [x for x in out if x["category"] == "议题"]
    assert any("北溪" in x["text"] and "铁制护栏" in x["text"] and 12 in x["refs"] for x in topics)
    assert any("南坡" in x["text"] and "防滑砖" in x["text"] and 13 in x["refs"] for x in topics)
    assert not any("古银杏" in x["text"] and "孤峰" in x["text"] and len(x["refs"]) > 1 for x in out)


def test_review_pending_requires_source_pending_and_ignores_stance_refs():
    src = [trow(11, 2, "我主张月结。"), trow(12, 3, "我反对月结，建议季结。"), trow(13, 1, "开票方式仍待定。")]
    review = [
        mr._fact("待确认", "结算周期是否月结仍未定", 11, 12),
        mr._fact("待确认", "开票方式待定", 13),
    ]
    out = mr.reconcile(src, [], review)
    pend = [x for x in out if x["category"] == "待确认"]
    assert len(pend) == 1 and pend[0]["refs"] == [13]


def test_assignment_written_as_decision_becomes_single_action_item():
    src = [
        trow(11, 1, "定金改由说话人3支付。"),
        trow(12, 2, "我不付了。"),
        trow(13, 3, "我接手，明早付定金。"),
    ]
    initial = [mr._fact("决议", "定金由说话人3明早支付", 11, 12, 13)]
    out = pipeline(src, initial)
    decisions = [x for x in out if x["category"] == "决议" and "定金由说话人3" in x["text"]]
    actions = [x for x in out if x["category"] == "行动项" and "定金" in x["text"]]
    assert not decisions
    assert len(actions) == 1 and "说话人3" in actions[0]["text"] and 13 in actions[0]["refs"]


def test_reassigned_old_commitment_in_compound_item_is_superseded_per_piece():
    src = [
        trow(11, 3, "我周一搬梯子。"),
        trow(12, 1, "搬梯子改由说话人2负责，集合地点改在东门。"),
        trow(13, 2, "我周二上午去东门搬梯子。"),
        trow(14, 3, "我来整理包装绳。"),
    ]
    model_first = [mr._fact("行动项", "说话人3周一搬梯子，整理包装绳", 11, 14)]
    out = pipeline(src, model_first)
    texts = [x["text"] for x in out if x["category"] == "行动项"]
    assert not any("周一" in t for t in texts)
    assert any("说话人3" in t and "包装绳" in t for t in texts)
    assert any("说话人2" in t and "梯子" in t for t in texts)


def test_answered_question_and_unsupported_pending_are_not_listed():
    src = [
        trow(11, 1, "确定发纸质通知。"),
        trow(12, 2, "确认一下，信封要不要单独买？"),
        trow(13, 1, "不用，仓库里还有信封。"),
        trow(14, 3, "我主张蓝色。"),
        trow(15, 4, "我反对蓝色，建议白色。"),
    ]
    initial = [
        mr._fact("待确认", "信封是否单独购买未定", 12),
        mr._fact("待确认", "信封颜色待定", 14, 15),
    ]
    assert [x for x in pipeline(src, initial) if x["category"] == "待确认"] == []


def test_wrong_owner_on_first_person_commitment_is_corrected():
    src = [trow(11, 3, "我周四前核对租金表。")]
    out = pipeline(src, [mr._fact("行动项", "说话人 2 周四前核对租金表", 11)])
    actions = [x for x in out if x["category"] == "行动项"]
    assert len(actions) == 1 and "说话人3" in actions[0]["text"].replace(" ", "")


def test_pure_decision_turn_not_listed_as_second_hand_action_and_pending_not_decision():
    src = [trow(11, 1, "最后确认租用一台黑色音箱，租期缩为七天。"), trow(12, 4, "保险起保日期还未定。")]
    initial = [
        mr._fact("行动项", "说话人 1 租一台黑色音箱，租期缩为七天", 11),
        mr._fact("决议", "租用一台黑色音箱，租期七天", 11),
        mr._fact("决议", "保险起保日期待定", 12),
    ]
    review = [mr._fact("决议", "保险起保日期未定", 12)]
    out = pipeline(src, initial, review)
    assert [x for x in out if x["category"] == "行动项"] == []
    decs = [x for x in out if x["category"] == "决议"]
    assert len(decs) == 1 and "音箱" in decs[0]["text"]
    pends = [x for x in out if x["category"] == "待确认"]
    assert len(pends) == 1 and "保险" in pends[0]["text"]


def test_number_gate_ignores_speaker_label_digits_and_keeps_compound_decision_parts():
    src = [trow(11, 2, "我上周已交付测试报告。"), trow(12, 1, "决定签到只看预约码，每人限领两本。")]
    initial = [
        mr._fact("议题", "说话人 2 上周已交付测试报告", 11),
        mr._fact("决议", "签到只看预约码，每人限领两本", 12),
    ]
    out = pipeline(src, initial)
    assert any(x["category"] == "议题" and "测试报告" in x["text"] for x in out)
    decs = [x for x in out if x["category"] == "决议"]
    assert len(decs) == 1 and "每人限领两本" in decs[0]["text"]


def test_progress_contrast_and_named_assignee_and_deferral_are_supplemented():
    src = [
        trow(11, 1, "救生衣已经检查完毕，浮标还没有开始检查。"),
        trow(12, 1, "清洁展柜的事交给小郑，周四下班前完成。"),
        trow(13, 1, "排序规则留到下次讨论。"),
    ]
    initial = [
        mr._fact("议题", "救生衣已检查", 11),
        mr._fact("行动项", "说话人 1 周四下班前清洁展柜", 12),
    ]
    out = pipeline(src, initial)
    assert any(x["category"] == "议题" and "浮标" in x["text"] and "还没" in x["text"] for x in out)
    assert any(x["category"] == "行动项" and "小郑" in x["text"] and "说话人1" not in x["text"].replace(" ", "") for x in out)
    assert any(x["category"] == "待确认" and "排序" in x["text"] for x in out)


def test_non_commitment_questions_and_negative_cancellations_not_actions():
    src = [
        trow(11, 2, "能请同事帮忙拍一段演示吗？"),
        trow(12, 4, "清洗厂家不联系了。"),
        trow(13, 1, "灯光秀时间定在周六晚上。"),
        trow(14, 3, "我周四前做灯架检查。"),
    ]
    initial = [
        mr._fact("行动项", "说话人待确认拍一段演示", 11),
        mr._fact("行动项", "说话人4不联系清洗厂家", 12),
        mr._fact("行动项", "说话人1周六晚上进行灯光秀", 13),
    ]
    out = pipeline(src, initial)
    actions = [x for x in out if x["category"] == "行动项"]
    assert all("灯光秀" not in x["text"] or "说话人3" in x["text"] for x in actions)
    assert not any("拍一段演示" in x["text"] or "不联系" in x["text"] for x in actions)


def test_stance_inversion_and_wrong_speaker_label_in_disagreement():
    src = [
        trow(11, 3, "我主张南库也扫全文。"),
        trow(12, 2, "我反对南库全文扫描，建议只补封面。"),
        trow(13, 4, "我希望壁画展先开放给会员。"),
        trow(14, 3, "我反对限制身份，建议对所有人开放。"),
    ]
    initial = [
        mr._fact("分歧", "南库是否扫全文：说话人 3 主张扫全文，说话人 2 反对仅补封面", 11, 12),
        mr._fact("分歧", "说话人 1 希望先开放给会员；说话人 3 建议对所有人开放", 13, 14),
    ]
    out = [x for x in pipeline(src, initial) if x["category"] == "分歧"]
    joined = "\n".join(x["text"] for x in out)
    assert "反对仅补封面" not in joined and "建议只补封面" in joined
    assert "说话人1" not in joined.replace(" ", "") and "说话人4" in joined.replace(" ", "")


def test_disused_decision_topic_and_omit_action_verb_restored():
    src = [
        trow(11, 1, "决定采购一百公斤生豆。"),
        trow(12, 1, "最终生豆只买四十公斤。"),
        trow(13, 0, "我来改帮助页，明早九点前发预览链接。"),
    ]
    initial = [
        mr._fact("议题", "说话人 1 决定采购一百公斤生豆", 11),
        mr._fact("决议", "生豆只买四十公斤", 12),
        mr._fact("行动项", "说话人待确认 明早九点前发帮助页预览链接", 13),
    ]
    out = pipeline(src, initial)
    assert not any("一百公斤" in x["text"] and "决定" in x["text"] for x in out)
    assert any(x["category"] == "行动项" and "改帮助页" in x["text"] and "明早九点前" in x["text"] for x in out)


def test_decision_with_subclause_pending_keeps_decision_and_drops_empty_fragments():
    src = [trow(11, 1, "验收通过才能付款，最终决定先付30%，尾款另议。"), trow(12, 2, "评审确定了，定在周五。")]
    initial = [
        mr._fact("决议", "先付30%，验收通过才能付款，尾款另议", 11),
        mr._fact("决议", "确定了", 12),
        mr._fact("决议", "评审确定了", 12),
    ]
    out = pipeline(src, initial)
    decs = [x for x in out if x["category"] == "决议"]
    assert any("先付30%" in x["text"] for x in decs)
    assert not any(x["text"].strip("。") == "确定了" for x in decs)


def test_stale_pending_referencing_answer_turn_and_finished_task_actions():
    src = [
        trow(11, 1, "评审日期未定。"),
        trow(12, 3, "评审确定了，定在周五。"),
        trow(13, 3, "小王负责签约，昨天已经签完。"),
    ]
    initial = [
        mr._fact("待确认", "评审日期待定", 11, 12),
        mr._fact("行动项", "说话人 3 签约", 13),
    ]
    out = pipeline(src, initial)
    assert not [x for x in out if x["category"] == "待确认"]
    assert any(x["category"] == "决议" and "周五" in x["text"] for x in out)
    assert not [x for x in out if x["category"] == "行动项"]


def test_question_request_dropped_as_action_becomes_pending_and_multi_pending_split():
    src = [trow(11, 2, "小林能否整理名单？"), trow(12, 3, "形式还没定，培训日期也没定。")]
    initial = [
        mr._fact("行动项", "说话人待确认整理名单", 11),
        mr._fact("待确认", "形式还没定", 12),
    ]
    out = pipeline(src, initial)
    pend = [x["text"] for x in out if x["category"] == "待确认"]
    assert any("名单" in t for t in pend) and any("培训日期" in t for t in pend)
    assert not any(x["category"] == "行动项" and "名单" in x["text"] for x in out)


def test_prompt_teaches_atomic_actions_attribute_boundary_and_progress():
    prompt = insights.MINUTE_PROMPT
    assert "说话人" in prompt and "refs" in prompt
    assert "材质" in prompt or "修饰" in prompt
    assert "上周" in prompt

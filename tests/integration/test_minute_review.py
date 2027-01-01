from app.modules.meetings import minute_review as mr
from app.modules.meetings.insights import MINUTES, validate


def rows(*texts):
    return [dict(id=i, speaker=i, text=t) for i, t in enumerate(texts, 1)]


def test_review_does_not_overwrite_unmentioned_work():
    src = rows("我负责整理样本。", "我主张公交。", "我反对公交，建议步行。", "确定集合时间定在八点。")
    claims = [mr._fact("行动项", "说话人1整理样本", 1), mr._fact("分歧", "公交与步行", 2, 3)]
    final = mr.reconcile(src, claims, [mr._fact("决议", "集合时间八点", 4)])
    assert all(x in final for x in claims)
    assert len(final) == 3


def test_uncited_retraction_and_scope():
    src = rows("东区合同和西区合同都要寄出。", "取消东区合同的寄送。", "建议取消西区合同的寄送。")
    claims = [mr._fact("行动项", f"说话人1寄出{side}区合同", 1) for side in ("东", "西")]
    assert src[1] in mr.review_rows(src, claims)
    assert [x for x in mr.reconcile(src, claims, []) if x["category"] == "行动项"] == claims[1:]


def test_one_decision_can_contain_independent_subjects():
    src = rows("甲线用快车，乙线维持慢车。", "甲线改为慢车。")
    claims = [mr._fact("决议", t["text"], t["id"]) for t in src]
    result = mr.reconcile(src, claims, [])
    assert [x["text"].rstrip("。") for x in result] == ["乙线维持慢车", "甲线改为慢车"]


def test_question_proposal_and_negation_are_not_revocations():
    src = rows("我来寄资料。", "能否取消寄资料？", "没有取消寄资料。", "我建议取消寄资料。")
    action = mr._fact("行动项", "说话人1寄资料", 1)
    assert mr.reconcile(src, [action], []) == [action]


def test_disagreement_and_open_question_are_independent():
    src = rows("我建议包车。", "我反对包车，主张坐火车。", "交通方式待定。")
    pending = mr._fact("待确认", "交通方式未定", 3)
    result = mr.reconcile(src, [pending], [])
    assert result[0]["category"] == "分歧" and result[0]["refs"] == [1, 2]
    assert result[1] == pending


def test_ignore_hypotheticals_and_finished_tasks():
    src = rows(
        "我来寄件可以吗？",
        "如果批准，我来打印清单。",
        "我已经发过文件。",
        "我负责的部分完成了。",
        "我今晚不发报告。",
    )
    assert not any(x["category"] == "行动项" for x in mr.reconcile(src, [], []))


def test_mixed_location_numbers_use_original_records():
    src = rows("北楼已收到箱子15个。", "西楼已收到箱子18个。", "东楼已收到箱子21个。")
    result = mr.reconcile(src, [mr._fact("议题", "北楼收到21个", 1, 2, 3)], [])
    assert [x["text"] for x in result] == [r["text"].rstrip("。") for r in src]
    assert validate({"items": result}, src, MINUTES) == (result, 0)


def test_reason_numbering():
    item = mr._fact("分歧", "发言人11和发言人12意见不同", 11, 12)
    item["reason"] = "发言 11 和 12 说明了分歧，发言 13 表示待定"
    mr.restore_refs(item, {11: 1, 12: 2, 13: 3})
    assert item["refs"] == [1, 2] and item["text"].startswith("发言人11")
    assert item["reason"] == "发言 1 和 2 说明了分歧，发言 3 表示待定"


def test_revised_quantity_and_distinct_dates():
    src = rows("会议决定讲解时长四十分钟。", "讲解时长缩到三十分钟。", "最后敲定讲解时长二十分钟。")
    claims = [mr._fact("决议", r["text"], r["id"]) for r in src]
    assert mr.reconcile(src, claims, []) == claims[-1:]
    src = rows("复试时间未定，笔试安排在周一。", "笔试资料改在周日发出。")
    result = mr.reconcile(src, [mr._fact("议题", src[0]["text"], 1)], [])
    assert [(x["category"], x["text"]) for x in result] == [
        ("待确认", "复试时间未定"),
        ("决议", "笔试安排在周一"),
    ]


def test_later_withdrawal_can_be_outside_model_window():
    src = rows("我今晚寄出签字文件。", *(["现场讨论" * 30] * 30), "签字文件不用寄了。")
    initial = [mr._fact("行动项", "说话人1今晚寄出签字文件", 1)]
    assert not mr.reconcile(src, initial, [])


def test_reason_for_cancellation_does_not_retract_other_task():
    src = rows("我来检查地板。", "决定搭建灯架。", "消防检查后取消搭建灯架。")
    action = mr._fact("行动项", "说话人1检查地板", 1)
    old = mr._fact("决议", "搭建灯架", 2)
    final = mr._fact("决议", "取消搭建灯架", 3)
    assert mr.reconcile(src, [action, old, final], []) == [action, final]

import pytest

from app.modules.meetings.minute_evidence import check
from app.modules.meetings.minute_review import _fact


def rows(*texts):
    return [dict(id=i, speaker=i, text=text) for i, text in enumerate(texts, 1)]


def test_assignee_and_other_decision_keep_their_own_sources():
    src = rows("接客户改由说话人2负责，见面地点改在东门。", "我明早去东门接客户。")
    result = check(src, [_fact("决议", "说话人2负责明早接客户，见面地点东门", 1)])
    assert result == [
        _fact("决议", "见面地点改在东门", 1),
        _fact("行动项", "说话人2明早去东门接客户", 2),
    ]


def test_keep_time_boundary_and_actor():
    src = rows("我周三下午三点前提交摄影名单。", "我今晚通知摄影师。")
    task = _fact("行动项", "说话人1提交摄影名单", 1)
    assert check(src, [task]) == [
        _fact("行动项", "说话人1周三下午三点前提交摄影名单", 1),
        _fact("行动项", "说话人2今晚通知摄影师", 2),
    ]
    other = _fact("行动项", "说话人2提交摄影名单", 1)
    assert check(src[:1], [other]) == [other]


@pytest.mark.parametrize(
    "text",
    [
        "我今天已经交了照片。",
        "我明天提交照片吗？",
        "我今天发现照片缺失。",
        "我周一发资料，周二发照片。",
        "我明早不发照片。",
    ],
)
def test_not_a_single_explicit_commitment(text):
    assert check(rows(text), []) == []


def test_completion_is_not_inferred_from_deadline():
    src = rows("报废物品有十二箱。", "我周五前回收物品。")
    assert check(src, [_fact("议题", "十二箱物品已回收完毕", 1, 2)]) == [
        _fact("议题", "报废物品有十二箱", 1),
        _fact("行动项", "说话人2周五前回收物品", 2),
    ]
    real = _fact("议题", "物品已经回收完毕", 1)
    assert check(rows("物品已经回收完毕。"), [real]) == [real]


def test_location_detail_does_not_spread_to_other_sites():
    a = "墙面是涂料，地上铺着灰色的地砖。"
    b = "墙面铺了瓷砖，地上是浅色的木地板。"
    src = rows(
        *[
            name + "，" + (a if i % 2 == 0 else b)
            for i, name in enumerate(["一区", "二区", "三区", "四区", "五区", "六区"])
        ]
    )
    result = check(src, [_fact("议题", "六区都有地砖", 1, 2, 3, 4)])
    assert [x["refs"] for x in result] == [[1, 3, 5], [2, 4, 6]]
    assert "二区" not in result[0]["text"] and "地砖" not in result[1]["text"]


def test_do_not_reintroduce_cancelled_task():
    assert not check(rows("我今天通知分销商。", "通知分销商的任务取消。"), [])


def test_unknown_owner_preserves_estimation_deadline():
    src = [dict(id=1, speaker=0, text="我周五前给两种方案各估一次工时。")]
    assert check(src, []) == [_fact("行动项", "说话人待确认周五前给两种方案各估一次工时", 1)]

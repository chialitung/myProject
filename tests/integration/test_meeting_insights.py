import time
from uuid import uuid4

import pytest

from app.modules.ai.gateway import FakeProvider
from app.modules.meetings import insights, service


def claim(category, speaker, refs, text="先压测", reason=""):
    return dict(
        category=category,
        speaker=speaker,
        refs=refs,
        text=text,
        kind="AI推断" if reason else "明确表达",
        reason=reason,
    )


@pytest.fixture
def meeting(app, db_path, client, csrf_headers):
    root = db_path.parent.parent / "meetings" / db_path.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [
        dict(start=i * 16000, end=(i + 1) * 16000, speaker=n, text=t, final=True)
        for i, (n, t) in enumerate([(1, "上线前先压测。"), (2, "我反对提前上线。"), (0, "再确认排期。")])
    ]
    service.save(
        root,
        dict(
            id=key,
            title="模拟",
            turns=turns,
            marks=[dict(start=0, end=8000, comment="私人批注")],
            people={"1": dict(name="甲方", note="私人备注")},
            finished=True,
            created=0,
        ),
    )
    return "/api/v2/meetings/" + key


def start(client, meeting, headers, allow=False):
    target = client.get(meeting + "/analysis").json()
    return client.post(
        meeting + "/analysis",
        headers=headers,
        json=dict(model=target["model"], target=target["target"], allow_external=allow),
    )


def status(client, meeting):
    for _ in range(150):
        state = client.get(meeting + "/analysis").json()
        if state["state"] != "running":
            return state
        time.sleep(0.02)
    pytest.fail("会议分析未结束")


def test_consent_attribution_and_invalidation(client, app, csrf_headers, meeting):
    provider = FakeProvider(
        responses=[
            {
                "items": [
                    claim("要求", 1, [1]),
                    claim("目的", 1, [1], "可能想降低风险", "先压测再发布"),
                    claim("目的", 1, [2], "冒用他人发言"),
                    claim("态度", 0, [3]),
                ]
            },
            {"items": [claim("态度", 2, [2], "反对提前上线")]},
            {
                "items": [
                    claim("议题", 0, [1, 2], "上线条件"),
                    claim("决议", 0, [1], "误判决议", "似乎已经同意"),
                    claim("分歧", 0, [100]),
                    claim("待确认", 0, [3], "确定排期"),
                ]
            },
        ],
        is_external=True,
    )
    app.state.ctx._ai_provider = provider
    assert start(client, meeting, csrf_headers).status_code == 409
    assert provider.calls == []
    assert start(client, meeting, csrf_headers, True).is_success
    state = status(client, meeting)
    result = state["result"]
    assert result["rejected"] == 4 and len(result["items"]) == 5
    assert len(provider.calls) == 3
    assert all(
        "私人" not in str(req.user_payload) and "甲方" not in str(req.user_payload)
        for req in provider.calls
    )
    md = client.get(meeting + "/minutes").text
    for word in [
        "甲方",
        "AI推断",
        "明确表达",
        "先压测再发布",
        "我反对提前上线。",
        "00:00:01.000",
        "暂无充分依据",
    ]:
        assert word in md
    assert "冒用" not in md and "误判决议" not in md and "私人" not in md
    assert client.post(
        meeting + "/speaker", headers=csrf_headers, json={"start": 0, "speaker": 2}
    ).is_success
    assert not status(client, meeting)["result"]
    assert client.get(meeting + "/minutes").status_code == 409


def test_ignore_result_during_change(client, app, csrf_headers, meeting):
    app.state.ctx._ai_provider = FakeProvider(
        responses=[
            {"items": [claim("要求", 1, [1])]},
            {"items": [claim("态度", 2, [2])]},
            {"items": [claim("议题", 0, [1])]},
        ],
        latency_s=0.2,
    )
    assert start(client, meeting, csrf_headers).is_success
    assert start(client, meeting, csrf_headers).status_code == 409
    assert client.post(
        meeting + "/speaker", headers=csrf_headers, json={"start": 0, "speaker": 2}
    ).is_success
    state = status(client, meeting)
    assert state["state"] == "failed" and not state["result"]


def test_no_unsupported_output(client, app, csrf_headers, meeting):
    app.state.ctx._ai_provider = FakeProvider(
        responses=[{"items": [claim("态度", 1, [2])]}, {"items": []}, {"items": []}]
    )
    assert start(client, meeting, csrf_headers).is_success
    state = status(client, meeting)
    assert state["state"] == "failed" and "依据" in state["error"] and not state["result"]


def test_long_input_and_invalid_ids():
    rows = [{"id": i, "text": "长发言" * 20, "speaker": 1} for i in range(1, 160)]
    parts = list(insights.batches(rows))
    assert len(parts) > 1 and sum(parts, []) == rows
    bad = [
        claim("态度", 1, [True]),
        claim("要求", 1, [159]),
        claim("观点", 1, []),
        dict(claim("目的", 1, [1]), kind="AI推断"),
        None,
    ]
    assert insights.validate({"items": bad}, parts[0], insights.PERSONAL) == ([], 5)


def test_cross_segment_minutes_recheck_original_words():
    from types import SimpleNamespace

    rows = [dict(id=i, speaker=1, text="发言" * 50) for i in range(1, 28)]
    rows[0]["text"] = "决定周五上线"
    rows[-1]["text"] = "取消周五上线，时间待定"

    def complete(prompt, payload, schema):
        turns = payload["turns"]
        if "仅整理逐人分析" in prompt:
            items = [claim("观点", 1, [turns[0]["id"]])]
        elif "跨段原文" in prompt:
            assert turns == [rows[0], rows[-1]]
            items = [claim("决议", 0, [27], "取消周五上线")]
        else:
            ref = turns[0] if turns[0]["id"] == 1 else turns[-1]
            items = [claim("决议", 0, [ref["id"]], ref["text"])]
        return SimpleNamespace(data={"items": items}, model="test", finish_reason="stop")

    result = insights.analyze(rows, complete, lambda *args: None)
    assert [c["text"] for c in result["items"] if not c["speaker"]] == ["取消周五上线"]


def test_commitment_is_not_request_and_deadline_does_not_shift():
    row = dict(id=1, speaker=1, text="我负责整理名单，周二下午发给你。")
    result, bad = insights.validate(
        {"items": [claim("要求", 1, [1], "负责整理名单")]}, [row], insights.PERSONAL
    )
    assert bad == 1 and not result
    result, bad = insights.validate(
        {"items": [claim("行动项", 0, [1], "周二下午前整理名单")]}, [row], insights.MINUTES
    )
    assert not bad and result[0]["text"] == row["text"]

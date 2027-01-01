import time
from uuid import uuid4

import pytest

from app.modules.ai.config import save_ai_config
from app.modules.ai.providers import FakeProvider
from app.modules.meetings import service


@pytest.fixture
def meeting(app, db_path):
    root = db_path.parent.parent / "meetings" / db_path.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [
        dict(start=0, end=16000, speaker=1, text="我周四前提交压测报告。", final=True),
        dict(start=16000, end=32000, speaker=2, text="我反对提前上线。", final=True),
    ]
    service.save(
        root,
        dict(id=key, title="吃力信号测试会议", turns=turns, marks=[], finished=True, created=0),
    )
    return "/api/v2/meetings/" + key


def _status(client, url):
    for _ in range(200):
        s = client.get(url + "/analysis").json()
        if s["state"] != "running":
            return s
        time.sleep(0.02)
    pytest.fail("分析超时未结束")


def test_strain_exposed_then_one_click_advanced_replaces_result(
    client, app, db_path, csrf_headers, meeting
):
    save_ai_config(
        db_path,
        dict(provider="deepseek", model="deepseek-flash", base_url="https://api.deepseek.com", enabled=True),
    )
    provider = FakeProvider(
        responses=[
            # Normal call 1 (personal speaker 1)
            {"items": [dict(category="观点", speaker=1, refs=[1], text="压测时间偏紧", kind="明确表达", reason="")]},
            # Normal call 2 (personal speaker 2)
            {"items": []},
            # Normal call 3 (minutes with encoded ids 11, 12): 2 rejected refs + 1 altered deadline
            {"items": [
                dict(category="议题", speaker=0, refs=[999], text="无效议题甲", kind="明确表达", reason=""),
                dict(category="议题", speaker=0, refs=[998], text="无效议题乙", kind="明确表达", reason=""),
                dict(category="行动项", speaker=0, refs=[11], text="说话人1周五前交报告", kind="明确表达", reason=""),
                dict(category="议题", speaker=0, refs=[12], text="上线时间存在分歧", kind="明确表达", reason=""),
            ]},
            # Advanced call 1..3 (personal x2, minutes x1)
            {"items": []},
            {"items": []},
            {"items": [
                dict(category="行动项", speaker=0, refs=[11], text="说话人1周四前提交压测报告", kind="明确表达", reason=""),
            ]},
        ],
        is_external=False,
    )
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None

    s0 = client.get(meeting + "/analysis").json()
    assert s0["strain"]["triggered"] is False
    adv = next(t for t in s0["tiers"] if t["key"] == "advanced")
    normal = next(t for t in s0["tiers"] if t["key"] == "normal")

    r = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="normal", model=normal["model"], target=normal["target"], allow_external=False),
    )
    assert r.status_code == 200, r.text
    s1 = _status(client, meeting)
    assert s1["state"] == "idle", s1
    assert s1["result"]["tier"] == "normal"
    assert s1["result"]["rejected"] >= 2
    assert s1["strain"]["triggered"] is True, s1["strain"]
    assert len(s1["strain"]["reasons"]) >= 1

    # One user consent -> single POST with tier=advanced & allow_external=True -> finishes
    r2 = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="advanced", model=adv["model"], target=adv["target"], allow_external=True),
    )
    assert r2.status_code == 200, r2.text
    s2 = _status(client, meeting)
    assert s2["state"] == "idle", s2
    assert s2["result"]["tier"] == "advanced"
    assert s2["strain"]["triggered"] is False
    assert any(c["category"] == "行动项" and "周四前" in c["text"] for c in s2["result"]["items"])
    adv_calls = [c for c in provider.calls if c.purpose == "meeting_insights_advanced"]
    assert adv_calls and all(c.allow_external for c in adv_calls)

import io
import json
import time
from uuid import uuid4

import pytest
from docx import Document

from app.modules.ai.config import save_ai_config
from app.modules.ai.providers import FakeProvider
from app.modules.meetings import behavior_v2 as bmod
from app.modules.meetings import minutes_v2 as gmod
from app.modules.meetings import service

GOV_RESPONSE = {
    "place": "三楼会议室",
    "host": "陈晓东",
    "attendees": ["陈晓东", "周建军"],
    "topics": [{"title": "结算资料报送", "content": "双方确认于9月5日前完成报送", "refs": [2]}],
    "resolutions": [{"text": "会议决定按原定节点组织验收", "refs": [3]}],
    "todos": [
        {"desc": "将完整结算资料报送区财政局", "responsible": "说话人1", "deadline_raw": "9月5日前", "refs": [2]},
    ],
    "off_topic_ids": [],
}

BEHAVIOR_RESPONSE = {
    "patterns": [
        {
            "dimension": "模糊限定", "title": "关键判断限定词偏多", "impact": "中",
            "quote_ref": 2, "context_refs": [3], "what": "分析对象在回应预算时用可能表述",
            "why": "与会者难以判断预算是否确定", "better": "预算差额是三千元，我今天下班前核对",
            "action": "先给确定结论", "trigger": "被问到预算", "target": "限定语密度低于 4 次/千字",
        }
    ],
    "highlights": [],
    "listening": [
        {"ref": 1, "heard": "对方提出结算节点", "action": "确认", "alternative": "我确认一下，你要求9月5日前报送对吗"}
    ],
}


@pytest.fixture
def meeting(app, db_path, client):
    save_ai_config(db_path, dict(provider="local", model="qwen3.5:4b", base_url="http://127.0.0.1:11434/v1", enabled=True))
    root = db_path.parent.parent / "meetings" / db_path.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    service.save(
        root,
        {
            "id": key, "title": "竣工验收协调会", "created": 1754889600000, "length": 160000, "finished": True,
            "people": {"1": {"name": "陈晓东"}, "2": {"name": "周建军"}},
            "turns": [
                {"start": 0, "end": 48000, "speaker": 2, "text": "结算什么时候报？", "final": True},
                {"start": 48000, "end": 96000, "speaker": 1, "text": "我可能在9月5日前将结算资料报上去。", "final": True},
                {"start": 96000, "end": 144000, "speaker": 2, "text": "会议决定按原定节点组织验收，就这么定了。", "final": True},
            ],
            "marks": [],
        },
    )
    return "/api/v2/meetings/" + key, key


def _wait_job(client, base):
    for _ in range(200):
        s = client.get(base + "/minutes-v2").json()
        data = s.get("data", s)
        if data["job"]["state"] != "running":
            return data
        time.sleep(0.03)
    pytest.fail("v2 纪要任务超时")


def test_v2_gov_generate_edit_derive_and_export(client, app, csrf_headers, meeting):
    base, key = meeting
    st = client.get(base + "/minutes-v2").json()
    st = st.get("data", st)
    assert st["preset"]["scenario"] == "acceptance"
    assert {t["key"] for t in st["templates"]} == {"official", "quick_card", "behavior"}

    provider = FakeProvider(by_purpose={gmod.PURPOSE: [GOV_RESPONSE]}, model="qwen-test")
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None

    # Default advanced tier is external and requires consent; use normal local tier here.
    tiers = {t["key"]: t for t in st["tiers"]}
    norm = tiers["normal"]
    resp = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={
        "template": "quick_card", "scenario": "general", "tier": "normal",
        "model": norm["model"], "target": norm["target"], "allow_external": False,
    })
    assert resp.status_code == 200, resp.text
    final = _wait_job(client, base)
    assert final["job"]["state"] != "failed", final["job"]
    assert len(final["drafts"]) == 1
    draft = final["drafts"][0]
    assert draft["template"] == "quick_card" and draft["content"]["todos"][0]["deadline"] == "2025-09-05"

    # Edit quick card then save.
    edited = draft["content"]
    edited["topics"][0]["title"] = "我改过的议题标题"
    saved = client.post(base + f"/minutes-v2/{draft['id']}/save", headers=csrf_headers, json={
        "base_revision": draft["revision"], "content": edited,
        "footer": {"recorder": "小李", "org": "项目公司", "date": "2025年8月12日"},
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["draft"]["revision"] == draft["revision"] + 1
    # Stale revision rejected.
    stale = client.post(base + f"/minutes-v2/{draft['id']}/save", headers=csrf_headers, json={
        "base_revision": draft["revision"], "content": edited,
    })
    assert stale.status_code == 409

    # Derive official: zero additional model calls, exact user-edited content preserved.
    before_calls = len(provider.calls)
    derived = client.post(base + f"/minutes-v2/{draft['id']}/derive", headers=csrf_headers, json={})
    assert derived.status_code == 200, derived.text
    official = derived.json().get("data", derived.json())["draft"]
    assert official["template"] == "official"
    assert official["content"]["topics"][0]["title"] == "我改过的议题标题"
    assert official["footer"]["recorder"] == "小李"
    assert len(provider.calls) == before_calls
    listing = client.get(base + "/minutes-v2").json()
    assert len(listing["drafts"]) == 2

    # Export docx / json / md / csv
    exp = base + f"/minutes-v2/{official['id']}/export"
    docx_resp = client.get(exp + "/docx")
    assert docx_resp.status_code == 200
    doc = Document(io.BytesIO(docx_resp.content))
    assert any("我改过的议题标题" in p.text for p in doc.paragraphs)
    js = client.get(exp + "/json").json()
    assert set(js.keys()) == {"topic", "time", "place", "host", "attendees", "topics", "resolutions", "todos"}
    assert client.get(exp + "/md").text.find("我改过的议题标题") > 0
    assert client.get(exp + "/todo-csv").content.startswith(b"\xef\xbb\xbf")

    # Transcript speaker correction keeps draft but flags stale.
    corr = client.post(base + "/speaker", headers=csrf_headers, json={"start": 48000, "speaker": 3})
    assert corr.status_code == 200
    after = client.get(base + "/minutes-v2").json()
    after = after.get("data", after)
    assert after["drafts"][0]["stale"] is True
    # v1 endpoint still intact (code preserved, just not exposed in UI).
    v1 = client.get(base + "/analysis")
    assert v1.status_code == 200


def test_v2_external_consent_enforced(client, app, csrf_headers, meeting):
    base, _ = meeting
    save_ai_config(app.state.ctx.db_path, {
        "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com",
        "enabled": True, "api_key": "sk-test-key-123456",
    })
    # Inject external FakeProvider so preflight sees external target.
    provider = FakeProvider(by_purpose={gmod.PURPOSE: [GOV_RESPONSE]}, model="deepseek-flash", is_external=True)
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    st = client.get(base + "/minutes-v2").json()
    st = st.get("data", st)
    adv = next(t for t in st["tiers"] if t["key"] == "advanced")
    assert adv["available"] is True and adv["external"] is True
    payload = {
        "template": "official", "scenario": "general", "tier": "advanced",
        "model": adv["model"], "target": adv["target"], "allow_external": False,
    }
    denied = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json=payload)
    assert denied.status_code == 409 and provider.calls == []
    ok = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={**payload, "allow_external": True})
    assert ok.status_code == 200, ok.text
    final = _wait_job(client, base)
    assert final["drafts"] and final["drafts"][0]["tier"] == "advanced"


def test_v2_behavior_requires_mapping_and_exports_redacted(client, app, csrf_headers, meeting):
    base, _ = meeting
    provider = FakeProvider(by_purpose={bmod.PURPOSE: [BEHAVIOR_RESPONSE]}, model="qwen-test")
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    st = client.get(base + "/minutes-v2").json()
    st = st.get("data", st)
    norm = next(t for t in st["tiers"] if t["key"] == "normal")

    bad = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={
        "template": "behavior", "tier": "normal", "model": norm["model"], "target": norm["target"],
        "behavior": {"target_speaker": 1, "speaker_labels": {"1": "陈晓东", "2": "周建军"}, "confirmed_mapping": False},
    })
    assert bad.status_code == 422

    ok = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={
        "template": "behavior", "tier": "normal", "model": norm["model"], "target": norm["target"],
        "behavior": {
            "target_speaker": 1, "speaker_labels": {"1": "陈晓东", "2": "周建军"},
            "confirmed_mapping": True, "dimensions": ["模糊限定"], "min_turn": 10, "filler_scope": "both",
        },
    })
    assert ok.status_code == 200, ok.text
    final = _wait_job(client, base)
    assert final["job"]["state"] != "failed", final["job"]
    draft = final["drafts"][0]
    assert draft["template"] == "behavior" and draft["behavior"]["patterns"][0]["quote"] == "我可能在9月5日前将结算资料报上去。"
    # In-page report has original names and verbatim quote; export is redacted.
    exp = base + f"/minutes-v2/{draft['id']}/export"
    md = client.get(exp + "/md").text
    assert "陈晓东" not in md and "周建军" not in md and "同事 A" in md and "更好的说法" in md
    mapping = client.get(exp + "/mapping-json").json()
    assert "陈晓东" in json.dumps(mapping, ensure_ascii=False)
    stats_j = client.get(exp + "/stats-json").json()
    assert "陈晓东" not in json.dumps(stats_j, ensure_ascii=False)
    html = client.get(exp + "/html").text
    assert html.startswith("<!DOCTYPE html>") and "陈晓东" not in html


def test_multibatch_merge_compact_payload_no_retry_amplification(client, app, csrf_headers, meeting):
    base, key = meeting
    root = app.state.ctx.db_path.parent.parent / "meetings" / (app.state.ctx.db_path.name)
    item = service.load(root, key)
    # ~19000 chars -> 4 normal batches at 6000-char budget, forcing the merge stage.
    item["turns"] = [
        {"start": i * 20000, "end": (i + 1) * 20000, "speaker": 1 if i % 2 == 0 else 2,
         "text": f"第{i}段进展说明：项目模块推进正常，9月5日前需完成核对。" * 6, "final": True}
        for i in range(65)
    ]
    service.save(root, item)
    seen_payloads = []

    def responder(req):
        payload = req.user_payload
        seen_payloads.append(payload)
        if "candidates" in payload:
            # Merge call: return candidates mapped to schema, subset refs only.
            c = payload["candidates"]
            first_tid = c["topics"][0]["refs"][0]
            return {
                "place": "三楼会议室", "host": "", "attendees": ["陈晓东"],
                "topics": [{"title": "合并后议题", "content": "各阶段核对推进正常", "refs": [first_tid]}],
                "resolutions": [{"text": "会议决定按节点完成核对", "refs": [first_tid]}],
                "todos": [{"desc": "完成资料核对", "responsible": "陈晓东", "deadline_raw": "9月5日前", "refs": [first_tid]}],
                "off_topic_ids": [],
            }
        tid = payload["turns"][0]["id"]
        return {
            "place": "", "host": "", "attendees": [],
            "topics": [{"title": f"议题{tid}", "content": "进展正常", "refs": [tid]}],
            "resolutions": [],
            "todos": [{"desc": f"核对第{tid}段资料", "responsible": "说话人1", "deadline_raw": "9月5日前", "refs": [tid]}],
            "off_topic_ids": [],
        }

    provider = FakeProvider(responses=responder, model="qwen-test")
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    st = client.get(base + "/minutes-v2").json()
    norm = next(t for t in st["tiers"] if t["key"] == "normal")
    resp = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={
        "template": "official", "scenario": "general", "tier": "normal",
        "model": norm["model"], "target": norm["target"],
    })
    assert resp.status_code == 200, resp.text
    initial_total = resp.json()["total"]
    final = _wait_job(client, base)
    assert final["job"]["state"] != "failed", final["job"]
    # Multi-batch extraction + 1 merge = exactly initial_total calls (max_attempts=1, no retry loops).
    assert initial_total >= 3
    assert len(provider.calls) == initial_total, f"expected {initial_total} calls, got {len(provider.calls)}"
    merge_calls = [c for c in provider.calls if "candidates" in c.user_payload]
    assert len(merge_calls) == 1 and "turns" not in merge_calls[0].user_payload
    draft = final["drafts"][0]
    assert draft["content"]["topics"][0]["title"] == "合并后议题"
    assert draft["provenance"]["merge_fallback"] is False


def test_cancel_running_generation_keeps_drafts_untouched(client, app, csrf_headers, meeting):
    import threading

    base, key = meeting
    started = threading.Event()
    release = threading.Event()

    def slow_responder(req):
        started.set()
        release.wait(timeout=8)
        tid = req.user_payload["turns"][0]["id"]
        return {
            "place": "", "host": "", "attendees": [],
            "topics": [{"title": "不应保存的议题", "content": "内容", "refs": [tid]}],
            "resolutions": [], "todos": [], "off_topic_ids": [],
        }

    provider = FakeProvider(responses=slow_responder, model="qwen-test")
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    st = client.get(base + "/minutes-v2").json()
    norm = next(t for t in st["tiers"] if t["key"] == "normal")
    resp = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={
        "template": "official", "scenario": "general", "tier": "normal",
        "model": norm["model"], "target": norm["target"],
    })
    assert resp.status_code == 200
    assert started.wait(timeout=5)
    cancel = client.post(base + "/minutes-v2/cancel", headers=csrf_headers, json={})
    assert cancel.status_code == 200 and cancel.json()["cancelling"] is True
    release.set()
    for _ in range(100):
        s = client.get(base + "/minutes-v2").json()
        if s["job"]["state"] != "running":
            break
        time.sleep(0.03)
    assert s["job"]["state"] == "idle" and "已取消" in (s["job"].get("notice") or "")
    assert s["drafts"] == []  # cancelled run never persisted a draft



def test_off_topic_filter_protection_and_strict_switch(client, app, csrf_headers, meeting):
    base, key = meeting
    root = app.state.ctx.db_path.parent.parent / "meetings" / app.state.ctx.db_path.name
    item = service.load(root, key)
    item["turns"] = [
        {"start": 0, "end": 16000, "speaker": 2, "text": "喂，你那边麦克风没声音，调一下线", "final": True},
        {"start": 16000, "end": 32000, "speaker": 2, "text": "大家周末去哪玩了，路上堵不堵", "final": True},
        {"start": 32000, "end": 48000, "speaker": 1, "text": "现在开始开会，第一项议题是结算", "final": True},
        {"start": 48000, "end": 80000, "speaker": 1, "text": "我负责9月5日前将结算资料报区财政局", "final": True},
        {"start": 80000, "end": 112000, "speaker": 1, "text": "今天就到这里，散会", "final": True},
        {"start": 112000, "end": 128000, "speaker": 2, "text": "晚上一起去吃烧烤吧", "final": True},
    ]
    service.save(root, item)
    off_payload = {
        "place": "", "host": "", "attendees": ["陈晓东"],
        "topics": [
            {"title": "纯闲聊条目应被剥离引用并丢弃", "content": "吃烧烤", "refs": [6]},
            {"title": "结算资料报送", "content": "9月5日前完成报送", "refs": [4]},
        ],
        "resolutions": [],
        "todos": [{"desc": "报送结算资料", "responsible": "说话人1", "deadline_raw": "9月5日前", "refs": [4]}],
        # Model wrongly proposes turn 6 (chit-chat ok) plus turn 4 (contains deadline+owner -> must be rescued).
        "off_topic_ids": [1, 2, 4, 6],
    }
    provider = FakeProvider(by_purpose={gmod.PURPOSE: [off_payload]}, model="qwen-test")
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    st = client.get(base + "/minutes-v2").json()
    norm = next(t for t in st["tiers"] if t["key"] == "normal")
    common = {"template": "official", "scenario": "general", "tier": "normal", "model": norm["model"], "target": norm["target"]}

    # Reserved strict switch returns explicit 422 before any model call.
    strict = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json={**common, "strict_off_topic": True})
    assert strict.status_code == 422 and provider.calls == []

    resp = client.post(base + "/minutes-v2/generate", headers=csrf_headers, json=common)
    assert resp.status_code == 200, resp.text
    final = _wait_job(client, base)
    draft = final["drafts"][0]
    assert draft["off_topic_ids"] == [1, 2, 6]
    assert draft["provenance"]["off_topic_rescued"] == 1
    titles = [t["title"] for t in draft["content"]["topics"]]
    assert "纯闲聊条目应被剥离引用并丢弃" not in titles and "结算资料报送" in titles
    assert draft["off_topic_ids"] == [1, 2, 6]
    # Source transcript is never deleted.
    assert len(client.get(base).json()["turns"]) == 6

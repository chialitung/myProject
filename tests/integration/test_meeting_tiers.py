import time
from uuid import uuid4

import pytest

from app.modules.ai.config import save_ai_config
from app.modules.ai.providers import FakeProvider
from app.modules.meetings import insights, service


@pytest.fixture
def meeting(app, db_path, client, csrf_headers):
    root = db_path.parent.parent / "meetings" / db_path.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [
        dict(start=0, end=16000, speaker=1, text="上线前先压测。", final=True),
        dict(start=16000, end=32000, speaker=2, text="我反对提前上线。", final=True),
    ]
    service.save(
        root,
        dict(
            id=key,
            title="档位测试会议",
            turns=turns,
            marks=[],
            finished=True,
            created=0,
        ),
    )
    return "/api/v2/meetings/" + key


def _status(client, url):
    for _ in range(150):
        s = client.get(url + "/analysis").json()
        if s["state"] != "running":
            return s
        time.sleep(0.02)
    pytest.fail("分析超时未结束")


def test_status_exposes_both_summary_tiers(client, db_path, meeting):
    save_ai_config(db_path, dict(provider="local", model="qwen3.5:4b", base_url="http://127.0.0.1:11434/v1", enabled=True))
    s = client.get(meeting + "/analysis").json()
    tiers = {t["key"]: t for t in s["tiers"]}
    assert set(tiers) == {"normal", "advanced"}
    assert tiers["normal"]["model"] == "qwen3.5:4b" and tiers["normal"]["external"] is False
    assert tiers["advanced"]["model"] == "deepseek-flash" and tiers["advanced"]["external"] is True
    # Legacy top-level fields remain available for older callers.
    assert "model" in s and "target" in s and "external" in s


def test_advanced_tier_requires_external_consent_then_runs_flash_pipeline(
    client, app, db_path, csrf_headers, meeting
):
    save_ai_config(
        db_path,
        dict(provider="deepseek", model="deepseek-flash", base_url="https://api.deepseek.com", enabled=True),
    )
    provider = FakeProvider(
        responses=[
            {"items": []},
            {"items": []},
            {"items": [dict(category="行动项", speaker=0, refs=[11], text="说话人1上线前先压测", kind="明确表达", reason="")]},
        ],
        is_external=True,
    )
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    s = client.get(meeting + "/analysis").json()
    adv = next(t for t in s["tiers"] if t["key"] == "advanced")

    body = dict(tier="advanced", model=adv["model"], target=adv["target"], allow_external=False)
    denied = client.post(meeting + "/analysis", headers=csrf_headers, json=body)
    assert denied.status_code == 409 and provider.calls == []

    ok = client.post(
        meeting + "/analysis", headers=csrf_headers, json=dict(body, allow_external=True)
    )
    assert ok.status_code == 200, ok.text
    final = _status(client, meeting)
    assert final["state"] != "failed", final.get("error")
    result = final["result"]
    assert result["tier"] == "advanced" and result["version"] == insights.FLASH_VERSION
    assert result["items"] and [c["refs"] for c in result["items"] if c["category"] == "行动项"] == [[1]]
    minute_reqs = [r for r in provider.calls if r.purpose == "meeting_insights_advanced"]
    assert minute_reqs and all(r.prompt_version == insights.FLASH_VERSION for r in minute_reqs)


def test_normal_tier_uses_local_prompt_even_when_global_provider_is_deepseek(
    client, app, db_path, csrf_headers, meeting
):
    save_ai_config(
        db_path,
        dict(provider="deepseek", model="deepseek-flash", base_url="https://api.deepseek.com", enabled=True),
    )
    provider = FakeProvider(
        responses=[
            {"items": []},
            {"items": []},
            {"items": [dict(category="决议", speaker=0, refs=[11], text="上线前先压测", kind="明确表达", reason="")]},
        ],
        is_external=False,
    )
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None
    s = client.get(meeting + "/analysis").json()
    norm = next(t for t in s["tiers"] if t["key"] == "normal")
    assert norm["external"] is False
    ok = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="normal", model=norm["model"], target=norm["target"], allow_external=False),
    )
    assert ok.status_code == 200, ok.text
    final = _status(client, meeting)
    assert final["state"] != "failed", final.get("error")
    assert final["result"]["tier"] == "normal" and final["result"]["version"] == insights.VERSION
    assert provider.calls and all(r.prompt_version == insights.VERSION for r in provider.calls)


def test_explicit_tier_rejects_stale_model_target_and_unknown_tier(
    client, db_path, csrf_headers, meeting
):
    save_ai_config(db_path, dict(provider="local", model="qwen3.5:4b", base_url="http://127.0.0.1:11434/v1", enabled=True))
    s = client.get(meeting + "/analysis").json()
    norm = next(t for t in s["tiers"] if t["key"] == "normal")
    stale = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="normal", model="deepseek-flash", target=norm["target"], allow_external=False),
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "model_changed"
    bad_tier = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="super", model=norm["model"], target=norm["target"], allow_external=False),
    )
    assert bad_tier.status_code == 422


def test_make_gateway_builds_isolated_providers_per_tier(app, db_path):
    from app.modules.meetings import summary_tiers

    save_ai_config(
        db_path,
        dict(
            provider="deepseek",
            model="deepseek-flash",
            base_url="https://api.deepseek.com",
            api_key="sk-test-only-placeholder",
            enabled=True,
        ),
    )
    app.state.ctx._ai_provider = None
    adv = summary_tiers.resolve_tier(app.state.ctx, "advanced")
    gw_adv = summary_tiers.make_gateway(app.state.ctx, adv)
    assert gw_adv._provider.model == "deepseek-flash"
    assert gw_adv._provider.disable_thinking is True
    assert gw_adv._provider.api_key == "sk-test-only-placeholder"

    norm = summary_tiers.resolve_tier(app.state.ctx, "normal")
    gw_norm = summary_tiers.make_gateway(app.state.ctx, norm)
    assert gw_norm._provider.model == "qwen3.5:4b"
    assert gw_norm._provider.is_external is False


def test_normal_multipass_skips_personal_review_and_aligns_progress_total(
    client, app, db_path, csrf_headers, meeting
):
    class MultiPassFake(FakeProvider):
        multipass_capable = True

    save_ai_config(
        db_path,
        dict(provider="local", model="qwen3.5:4b", base_url="http://127.0.0.1:11434/v1", enabled=True),
    )
    provider = MultiPassFake(
        responses=[
            {"items": [dict(category="态度", speaker=1, kind="明确表达", text="对上线前先压测无异议", refs=[1], reason="")]},
            {"items": [dict(category="态度", speaker=2, kind="明确表达", text="反对提前上线", refs=[2], reason="")]},
            {"items": [dict(category="议题", speaker=0, kind="明确表达", text="上线前先压测", refs=[11], reason="")]},
        ],
        is_external=False,
    )
    app.state.ctx._ai_provider = provider
    app.state.ctx._ai_gateway = None

    norm = next(t for t in client.get(meeting + "/analysis").json()["tiers"] if t["key"] == "normal")
    posted = client.post(
        meeting + "/analysis",
        headers=csrf_headers,
        json=dict(tier="normal", model=norm["model"], target=norm["target"], allow_external=False),
    )
    assert posted.status_code == 200, posted.text
    # 2 speaker first-pass batches + 1 minute batch = 3 total; no per-speaker model review steps.
    assert posted.json()["total"] == 3
    final = _status(client, meeting)
    assert final["state"] != "failed", final.get("error")
    assert final["result"]["version"] == "meeting-16"
    personal_texts = [c["text"] for c in final["result"]["items"] if c["speaker"]]
    assert "对上线前先压测无异议" not in personal_texts
    assert "反对提前上线" in personal_texts
    assert len(provider.calls) == 3
    assert all(not r.system_prompt.startswith("仅整理逐人分析（复核）") for r in provider.calls)
    assert all(r.max_tokens == 32768 and r.presence_penalty is None for r in provider.calls)

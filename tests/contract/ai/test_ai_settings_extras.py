from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.modules.ai import providers
from app.modules.ai.config import ai_config_path, load_ai_config


@pytest.fixture
def mock_models_transport(monkeypatch):
    state = {"calls": [], "handler": None}
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(request)
        if state["handler"] is not None:
            return state["handler"](request)
        return httpx.Response(200, json={"data": [{"id": "model-a"}, {"id": "model-b"}, {"id": "model-a"}]})

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(providers.httpx, "Client", client_factory)
    return state


def test_models_endpoint_get_models_uses_saved_key_and_no_chat(client, monkeypatch, mock_models_transport):
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    secret = "sk-saved-models-secret-123456"
    r_save = client.put("/api/v2/settings/ai", json={
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": secret,
    })
    assert r_save.status_code == 200, r_save.text

    def forbidden_chat(*args, **kwargs):
        raise AssertionError("models endpoint must not call chat/completions")

    monkeypatch.setattr(providers.DeepSeekProvider, "complete", forbidden_chat)
    r = client.post("/api/v2/settings/ai/models", json={"base_url": "https://api.deepseek.com/v1", "api_key": ""})
    assert r.status_code == 200, r.text
    body = r.json()
    data = body["data"]
    assert data["ok"] is True and data["models"] == ["model-a", "model-b"]
    assert data["message"] == "获取到 2 个可用模型" and isinstance(body["revision"], int)
    assert secret not in r.text

    assert len(mock_models_transport["calls"]) == 1
    req = mock_models_transport["calls"][0]
    assert req.method == "GET"
    assert str(req.url).endswith("/models") and "/chat/completions" not in str(req.url)
    assert req.headers.get("authorization") == f"Bearer {secret}"
    assert not req.content and "cookie" not in req.headers


def test_models_endpoint_form_overrides_and_redacts_error_messages(client, monkeypatch, mock_models_transport):
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    saved_key = "sk-saved-key-abcdef123456"
    form_key = "sk-form-key-987654321"
    client.put("/api/v2/settings/ai", json={
        "base_url": "https://api.deepseek.com", "model": "deepseek-chat", "api_key": saved_key,
    })

    r_form = client.post("/api/v2/settings/ai/models", json={
        "base_url": "http://127.0.0.1:18123/v1", "api_key": form_key, "model": "local-model",
    })
    assert r_form.status_code == 200 and r_form.json()["data"]["ok"] is True
    req0 = mock_models_transport["calls"][0]
    assert str(req0.url) == "http://127.0.0.1:18123/v1/models"
    assert req0.headers["authorization"] == f"Bearer {form_key}"

    def reject_with_key(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"unauthorized token={form_key}")

    mock_models_transport["handler"] = reject_with_key
    r401 = client.post("/api/v2/settings/ai/models", json={"api_key": form_key})
    assert r401.status_code == 200 and r401.json()["data"]["ok"] is False
    assert form_key not in r401.text and saved_key not in r401.text
    assert "HTTP 401" in r401.json()["data"]["message"]

    def timeout_with_key(request: httpx.Request):
        raise httpx.ReadTimeout(f"ReadTimeout while sending {form_key}", request=request)

    mock_models_transport["handler"] = timeout_with_key
    rt = client.post("/api/v2/settings/ai/models", json={"api_key": form_key})
    assert rt.status_code == 200 and rt.json()["data"]["ok"] is False
    assert form_key not in rt.text and saved_key not in rt.text

    before_calls = len(mock_models_transport["calls"])
    r_ssrf = client.post("/api/v2/settings/ai/models", json={"base_url": "http://169.254.169.254/latest"})
    assert r_ssrf.status_code == 422 and r_ssrf.json()["error"]["code"] == "ssrf_blocked"
    r_host = client.post("/api/v2/settings/ai/models", json={"base_url": "https://evil-unlisted.example.com/v1"})
    assert r_host.status_code == 422
    assert len(mock_models_transport["calls"]) == before_calls


def test_clear_api_key_true_distinct_from_omitted_key(client, app, monkeypatch):
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    secret = "sk-clear-test-key-123456"
    r1 = client.put("/api/v2/settings/ai", json={"api_key": secret, "model": "deepseek-chat"})
    assert r1.status_code == 200 and r1.json()["data"]["has_api_key"] is True

    r_keep = client.put("/api/v2/settings/ai", json={"model": "deepseek-reasoner"})
    assert r_keep.status_code == 200 and r_keep.json()["data"]["has_api_key"] is True
    assert load_ai_config(app.state.ctx.db_path)["api_key"] == secret

    r_clear = client.put("/api/v2/settings/ai", json={"clear_api_key": True})
    assert r_clear.status_code == 200 and r_clear.json()["data"]["has_api_key"] is False
    assert secret not in r_clear.text
    assert load_ai_config(app.state.ctx.db_path)["api_key"] == ""
    assert ai_config_path(app.state.ctx.db_path).is_file()


def test_usage_today_and_daily_aggregation(client, app):
    from app.platform.db import engine

    today = datetime.now(UTC).date()
    today_s = today.isoformat()
    yesterday_s = (today - timedelta(days=1)).isoformat()
    rows = [
        ("u-1", "settled", 100, 20, 0.002, 0.0015, f"{today_s}T02:00:00+00:00"),  # 10:00 CST peak
        ("u-2", "settled", 50, 10, 0.001, 0.0005, f"{today_s}T05:00:00+00:00"),   # 13:00 CST offpeak
        ("u-rel", "released", 999, 999, 9.9, 9.9, f"{today_s}T03:00:00+00:00"),
        ("u-y", "settled", 30, 5, 0.0006, 0.0004, f"{yesterday_s}T03:00:00+00:00"),
    ]
    with engine.connection(app.state.ctx.db_path) as conn:
        for rid, status, pt, ct, est, act, ts in rows:
            conn.execute(
                "INSERT INTO ai_usage_ledger "
                "(id, job_id, provider, model, purpose, status, prompt_tokens, completion_tokens, "
                "estimated_cost_yuan, actual_cost_yuan, attempts, created_at, updated_at) "
                "VALUES (?, NULL, 'deepseek', 'deepseek-chat', 'test', ?, ?, ?, ?, ?, 1, ?, ?)",
                (rid, status, pt, ct, est, act, ts, ts),
            )
        conn.commit()

    r = client.get("/api/v2/ai/usage")
    assert r.status_code == 200
    d = r.json()["data"]
    for legacy_key in ("total_calls", "by_status", "prompt_tokens", "completion_tokens", "unsettled", "vector"):
        assert legacy_key in d

    today_data = d["today"]
    assert set(today_data) == {
        "date", "calls", "prompt_tokens", "completion_tokens", "total_tokens",
        "estimated_cost_yuan", "actual_cost_yuan",
    }
    assert today_data["date"] == today_s
    assert today_data["calls"] == 2 and today_data["total_tokens"] == 180
    assert today_data["prompt_tokens"] == 150 and today_data["completion_tokens"] == 30
    assert abs(today_data["estimated_cost_yuan"] - 0.003) < 1e-9

    daily = d["daily"]
    assert isinstance(daily, list) and len(daily) == 14
    assert daily[-1]["date"] == today_s and daily[-2]["date"] == yesterday_s
    assert [x["date"] for x in daily] == sorted(x["date"] for x in daily)
    t_row = next(x for x in daily if x["date"] == today_s)
    assert t_row["peak_calls"] == 1 and t_row["offpeak_calls"] == 1
    for item in daily:
        assert item["peak_calls"] + item["offpeak_calls"] == item["calls"]
        assert item["total_tokens"] == item["prompt_tokens"] + item["completion_tokens"]

from __future__ import annotations

import dataclasses
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from app.errors import AppError
from app.modules.ai.config import save_ai_config
from app.modules.ai.gateway import (
    AiDisabledError,
    AiGateway,
    AiOutputInvalid,
    AiProviderError,
    ExternalConsentRequired,
    FakeProvider,
    LlmRequest,
    LlmResult,
    OpenAICompatibleLocalProvider,
    ReplayProvider,
    compute_cache_key,
    get_ai_gateway,
    get_ai_provider,
)
from app.modules.ai.providers import DeepSeekProvider, ReplayMissError
from app.platform.db import engine

SCHEMA = {"type": "object", "required": ["value"], "properties": {"value": {"type": "integer"}}}


def make_req(**kw) -> LlmRequest:
    base = dict(
        purpose="unit_test",
        prompt_version="v1",
        system_prompt="输出 JSON",
        user_payload={"q": "ping"},
        response_schema=SCHEMA,
        max_tokens=100,
    )
    base.update(kw)
    return LlmRequest(**base)


def test_contract_dataclasses_and_exceptions():
    req_fields = [(f.name, f.default) for f in dataclasses.fields(LlmRequest)]
    names = [n for n, _ in req_fields]
    assert names == [
        "purpose", "prompt_version", "system_prompt", "user_payload", "response_schema",
        "max_tokens", "timeout_s", "job_id", "step_key", "allow_external", "presence_penalty",
    ]
    assert [d for n, d in req_fields[5:]] == [4096, 60.0, None, None, False, None]
    res_names = [f.name for f in dataclasses.fields(LlmResult)]
    assert res_names == [
        "data", "raw_text", "prompt_tokens", "completion_tokens", "model",
        "finish_reason", "repaired_syntax_only", "cache_hit", "latency_ms",
    ]
    cases = [
        (AiDisabledError, 409, "ai_not_configured"),
        (ExternalConsentRequired, 409, "external_consent_required"),
        (AiProviderError("x", retryable=True), 502, "ai_provider_error"),
        (AiOutputInvalid(), 502, "ai_output_invalid"),
    ]
    from app.modules.ai.gateway import BudgetExceededError

    cases.append((BudgetExceededError, 409, "budget_exceeded"))
    for cls, code, cname in cases:
        err = cls() if isinstance(cls, type) else cls
        assert isinstance(err, AppError)
        assert err.http_status == code and err.code == cname
    assert AiProviderError("a", retryable=True).retryable is True
    assert AiProviderError("b", retryable=False).retryable is False


def test_success_cache_and_ledger_settled(db_path):
    fp = FakeProvider([{"value": 42}])
    gw = AiGateway(db_path, db_path.parent, provider=fp)
    r1 = gw.complete_structured(make_req())
    assert r1.data == {"value": 42} and not r1.cache_hit and fp.call_count == 1
    r2 = gw.complete_structured(make_req())
    assert r2.data == {"value": 42} and r2.cache_hit and fp.call_count == 1
    with engine.connection(db_path, readonly=True) as conn:
        rows = conn.execute("SELECT status, prompt_tokens, completion_tokens FROM ai_usage_ledger").fetchall()
        cache_cnt = conn.execute("SELECT COUNT(*) FROM ai_cache").fetchone()[0]
    assert len(rows) == 1 and rows[0][0] == "settled"
    assert rows[0][1] > 0 and rows[0][2] > 0
    assert cache_cnt == 1


def test_429_retry_same_reservation_and_non_retryable_released(db_path):
    ok = {"text": '{"value": 7}', "prompt_tokens": 12, "completion_tokens": 4}
    fp = FakeProvider([AiProviderError("限流 429", retryable=True), ok])
    gw = AiGateway(db_path, db_path.parent, provider=fp)
    gw.backoff_base_s = 0
    res = gw.complete_structured(make_req())
    assert res.data == {"value": 7} and fp.call_count == 2
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute("SELECT status, attempts, prompt_tokens FROM ai_usage_ledger").fetchone()
        cnt = conn.execute("SELECT COUNT(*) FROM ai_usage_ledger").fetchone()[0]
    assert cnt == 1 and row[0] == "settled" and row[1] == 2 and row[2] == 12

    db2_req = make_req(user_payload={"q": "nonretry"})
    fp2 = FakeProvider([AiProviderError("bad request 400", retryable=False)])
    gw2 = AiGateway(db_path, db_path.parent, provider=fp2)
    with pytest.raises(AiProviderError) as ei:
        gw2.complete_structured(db2_req)
    assert ei.value.retryable is False and fp2.call_count == 1
    with engine.connection(db_path, readonly=True) as conn:
        st = conn.execute("SELECT status FROM ai_usage_ledger ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    assert st == "released"

    # Timeout retried once then fails after 2 attempts
    fp3 = FakeProvider([TimeoutError("timeout"), TimeoutError("timeout")])
    gw3 = AiGateway(db_path, db_path.parent, provider=fp3)
    gw3.backoff_base_s = 0
    with pytest.raises(AiProviderError):
        gw3.complete_structured(make_req(user_payload={"q": "timeout"}))
    assert fp3.call_count == 2


def test_length_not_cached_and_returned_to_caller(db_path):
    fp = FakeProvider([
        {"text": '{"value":', "finish_reason": "length", "prompt_tokens": 30, "completion_tokens": 50},
        {"value": 5},
    ])
    gw = AiGateway(db_path, db_path.parent, provider=fp)
    r1 = gw.complete_structured(make_req())
    assert r1.finish_reason == "length" and not r1.cache_hit
    r2 = gw.complete_structured(make_req())
    assert r2.finish_reason == "stop" and not r2.cache_hit
    with engine.connection(db_path, readonly=True) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM ai_cache").fetchone()[0]
        ledger_statuses = {r[0] for r in conn.execute("SELECT status FROM ai_usage_ledger").fetchall()}
    assert cnt == 1  # only the non-length result cached
    assert ledger_statuses == {"settled"}


def test_invalid_json_raises_output_invalid(db_path):
    fp = FakeProvider(["不是 JSON 文本"])
    gw = AiGateway(db_path, db_path.parent, provider=fp)
    with pytest.raises(AiOutputInvalid):
        gw.complete_structured(make_req())
    with engine.connection(db_path, readonly=True) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM ai_cache").fetchone()[0]
    assert cnt == 0


def test_unconfigured_external_consent_and_ssrf_gates(db_path, monkeypatch):
    monkeypatch.delenv("TM_BOARD2_DEEPSEEK_API_KEY", raising=False)
    gw_plain = AiGateway(db_path, db_path.parent)
    with pytest.raises(AiDisabledError) as e1:
        gw_plain.complete_structured(make_req(allow_external=True))
    assert e1.value.http_status == 409 and e1.value.code == "ai_not_configured"

    # External base_url with configured key but allow_external False -> 0 HTTP calls
    http_calls = []
    monkeypatch.setattr(httpx.Client, "post", lambda self, *a, **k: http_calls.append(1))
    save_ai_config(db_path, {"provider": "deepseek", "base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key": "sk-unit-secret-12345"})
    gw_real = AiGateway(db_path, db_path.parent)
    with pytest.raises(ExternalConsentRequired) as e2:
        gw_real.complete_structured(make_req(allow_external=False))
    assert e2.value.code == "external_consent_required"
    assert len(http_calls) == 0

    # SSRF: private metadata IP & non-whitelisted domain rejected
    gw_ssrf = AiGateway(db_path, db_path.parent, provider=DeepSeekProvider(api_key="sk-x", base_url="http://169.254.169.254/v1"))
    with pytest.raises(AppError) as e4:
        gw_ssrf.complete_structured(make_req(allow_external=True))
    assert e4.value.code == "ssrf_blocked"
    gw_evil = AiGateway(db_path, db_path.parent, provider=DeepSeekProvider(api_key="sk-x", base_url="https://evil-not-whitelist.example/v1"))
    with pytest.raises(AppError):
        gw_evil.complete_structured(make_req(allow_external=True))
    assert len(http_calls) == 0


def test_local_provider_rejects_non_loopback_and_key_never_in_error():
    with pytest.raises(AppError):
        OpenAICompatibleLocalProvider(base_url="http://192.168.1.20:11434/v1")
    key = "sk-super-secret-key-987654321"
    transport = httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError(f"connection refused token={key}", request=req)))
    prov = OpenAICompatibleLocalProvider(base_url="http://127.0.0.1:11434/v1", api_key=key, transport=transport)
    try:
        prov.complete(make_req())
    except AiProviderError as exc:
        assert key not in str(exc) and key not in json.dumps(exc.details or {})


def test_deepseek_http_mock_transport_and_loopback_server():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={
            "model": "deepseek-flash",
            "choices": [{"message": {"role": "assistant", "content": '{"value": 99}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 6},
        })

    prov = DeepSeekProvider(api_key="sk-abc", base_url="https://api.deepseek.com", transport=httpx.MockTransport(handler))
    raw = prov.complete(make_req())
    assert seen["auth"] == "Bearer sk-abc" and seen["body"]["response_format"] == {"type": "json_object"}
    assert raw.text == '{"value": 99}' and raw.prompt_tokens == 11 and raw.completion_tokens == 6

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.dumps({"model": "local", "choices": [{"message": {"content": '{"value": 1}'}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        db_tmp = None
        lp = OpenAICompatibleLocalProvider(base_url=f"http://127.0.0.1:{srv.server_port}/v1", model="local")
        raw2 = lp.complete(make_req())
        assert raw2.prompt_tokens == 5 and json.loads(raw2.text) == {"value": 1}
        _ = db_tmp
    finally:
        srv.shutdown()
        srv.server_close()


def test_cache_key_prompt_version_and_replay_strict(db_path):
    r1 = make_req(prompt_version="v1")
    r2 = make_req(prompt_version="v2")
    assert compute_cache_key("m", r1) != compute_cache_key("m", r2)

    rp = ReplayProvider()
    with pytest.raises(ReplayMissError):
        rp.complete(r1)
    rp.register(r1, {"value": 123})
    out = rp.complete(r1)
    assert json.loads(out.text) == {"value": 123}


def test_get_ai_gateway_and_script_env_and_provider_override(db_path, tmp_path, monkeypatch):
    from app.bootstrap.context import AppContext

    ctx = AppContext(db_path)
    script_file = tmp_path / "script.json"
    script_file.write_text(json.dumps({"by_purpose": {"unit_test": [{"value": 77}]}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("TM_BOARD2_AI_SCRIPT_FILE", str(script_file))
    g1 = get_ai_gateway(ctx)
    g2 = get_ai_gateway(ctx)
    assert g1 is g2
    r = g1.complete_structured(make_req())
    assert r.data == {"value": 77}
    monkeypatch.delenv("TM_BOARD2_AI_SCRIPT_FILE", raising=False)

    fp_override = FakeProvider([{"value": 55}])
    ctx._ai_provider_overrides = {"unit_test": fp_override}
    p = get_ai_provider(ctx, "unit_test")
    assert p is fp_override
    ctx.close_services()


def test_local_ollama_mode_digest_and_context_cache(db_path, monkeypatch):
    from app.modules.ai.providers import QWEN_4B, QWEN_7B

    bodies = []
    tags = [{"name": QWEN_4B, "digest": "first"}, {"name": QWEN_7B, "digest": "old"}]

    def tags_response(url, **kwargs):
        assert url == "http://127.0.0.1:11434/api/tags"
        return httpx.Response(200, request=httpx.Request("GET", url), json={"models": tags})

    def respond(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [
            {"message": {"content": '{"value":7}'}, "finish_reason": "stop"}
        ]})

    monkeypatch.setattr(httpx, "get", tags_response)
    p = OpenAICompatibleLocalProvider(model=QWEN_4B, transport=httpx.MockTransport(respond), num_ctx=4096)
    p.is_network_provider = False
    gw = AiGateway(db_path, db_path.parent, provider=p)
    req = make_req()
    assert not gw.complete_structured(req).cache_hit
    assert bodies[-1]["reasoning_effort"] == "none"
    assert gw.complete_structured(req).cache_hit
    p.reasoning_effort = "high"
    assert not gw.complete_structured(req).cache_hit
    assert bodies[-1]["reasoning_effort"] == "high"
    p.reasoning_effort = "none"
    assert gw.complete_structured(req).cache_hit
    p.num_ctx = 2048
    assert not gw.complete_structured(req).cache_hit
    tags[0]["digest"] = "second"
    assert not gw.complete_structured(req).cache_hit
    tags.pop(0)
    assert not gw.complete_structured(req).cache_hit
    assert not gw.complete_structured(req).cache_hit
    old = OpenAICompatibleLocalProvider(model=QWEN_7B, transport=httpx.MockTransport(respond))
    old.is_network_provider = False
    AiGateway(db_path, db_path.parent, provider=old).complete_structured(req)
    assert "reasoning_effort" not in bodies[-1]


def test_qwen_disabled_thinking_rejects_unexpected_reasoning():
    def respond(request):
        message = {"content": '{"value":7}', "reasoning": "unexpected"}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    provider = OpenAICompatibleLocalProvider(model="qwen3.5:4b", transport=httpx.MockTransport(respond))
    with pytest.raises(AiProviderError, match="未按要求关闭思考"):
        provider.complete(make_req())


def test_provider_selection_uses_the_checked_configuration(db_path, monkeypatch):
    from app.modules.ai import calls, provider_factory

    cfg = {"provider": "local", "model": "local-test", "base_url": "http://127.0.0.1:11434/v1"}
    monkeypatch.setattr(calls, "load_ai_config", lambda path: cfg)
    monkeypatch.setattr(provider_factory, "load_ai_config", lambda path: pytest.fail("read config twice"))
    gw = AiGateway(db_path, db_path.parent)
    gw.preflight(allow_external=False)
    assert not gw.external_target()


def test_model_contracts_and_qa_gateway_compatibility(db_path):
    from types import SimpleNamespace

    from app.modules.ai import gateway, model_contracts, providers
    from app.modules.knowledge import qa_service

    assert gateway.LlmRequest is model_contracts.LlmRequest
    assert gateway.LlmResult is model_contracts.LlmResult
    assert gateway.ProviderPort is providers.ProviderPort is model_contracts.ProviderPort
    assert gateway.RawProviderResponse is providers.RawProviderResponse is model_contracts.RawProviderResponse
    ctx = SimpleNamespace(db_path=db_path, _qa_provider_override=FakeProvider())
    explicit = FakeProvider()
    assert qa_service.get_qa_gateway(ctx)._provider is ctx._qa_provider_override
    assert gateway.get_qa_gateway(ctx, explicit)._provider is explicit
    local = qa_service.get_qa_provider(db_path)
    assert local.model == qa_service.QA_MODEL_DEFAULT
    assert local.base_url == qa_service.QA_BASE_URL_DEFAULT

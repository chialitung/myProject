from __future__ import annotations

import json

import httpx
import pytest

from app.modules.ai.errors import AiProviderError
from app.modules.ai.gateway import LlmRequest
from app.modules.ai.providers import DeepSeekProvider


def _ok_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "deepseek-chat",
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def _req() -> LlmRequest:
    return LlmRequest("test_sampling", "v1", "系统提示", {"q": "测试"}, {"type": "object"}, max_tokens=128)


def test_default_body_unchanged_and_no_sampling_keys():
    secret = "sk-sampling-secret-key-123"
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert secret not in json.dumps(body)
        captured.append(body)
        return _ok_response()

    prov = DeepSeekProvider(api_key=secret, transport=httpx.MockTransport(handler))
    out = prov.complete(_req())
    assert out.text == '{"ok": true}' and len(captured) == 1
    assert set(captured[0]) == {"model", "messages", "max_tokens", "stream", "response_format"}
    assert "temperature" not in captured[0] and "top_p" not in captured[0] and "seed" not in captured[0]


def test_explicit_temperature_zero_top_p_one_sent_without_seed():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _ok_response()

    prov = DeepSeekProvider(api_key="sk-test", temperature=0, top_p=1, transport=httpx.MockTransport(handler))
    prov.complete(_req())
    assert bodies[0]["temperature"] == 0 and bodies[0]["top_p"] == 1
    assert "seed" not in bodies[0]

    only_temp = []
    prov2 = DeepSeekProvider(
        api_key="sk-test", temperature=0.5,
        transport=httpx.MockTransport(lambda r: (only_temp.append(json.loads(r.content)), _ok_response())[1]),
    )
    prov2.complete(_req())
    assert only_temp[0]["temperature"] == 0.5 and "top_p" not in only_temp[0] and "seed" not in only_temp[0]


@pytest.mark.parametrize(
    ("temperature", "top_p"),
    [(-0.01, None), (2.01, None), (None, -0.01), (None, 1.01), (float("nan"), None), (None, float("inf")), (True, None), (None, False)],
)
def test_invalid_sampling_values_rejected(temperature, top_p):
    with pytest.raises(ValueError):
        DeepSeekProvider(temperature=temperature, top_p=top_p)


def test_connection_error_redacts_api_key_and_sends_no_seed():
    secret = "sk-topsecret-sampling-98765"

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"connection failed token={secret}", request=request)

    prov = DeepSeekProvider(
        api_key=secret, temperature=0, top_p=1,
        base_url="https://api.deepseek.com",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AiProviderError) as exc_info:
        prov.complete(_req())
    assert secret not in str(exc_info.value) and "***REDACTED***" in str(exc_info.value)
    assert exc_info.value.retryable is True

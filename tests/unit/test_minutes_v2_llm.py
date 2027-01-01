import json
import threading

import httpx
import pytest

from app.modules.ai.model_contracts import LlmRequest
from app.modules.meetings.minutes_v2_llm import (
    MinutesV2Cancelled,
    MinutesV2LocalProvider,
    has_repetition_loop,
)


def test_loop_detector_only_catches_real_cycles():
    payload = {
        "topics": [{"title": f"议题{i}", "content": "讨论了进度安排和结算资料报送要求", "refs": [i]} for i in range(1, 30)],
        "resolutions": ["会议决定按计划推进"],
    }
    assert has_repetition_loop(json.dumps(payload, ensure_ascii=False)) is False
    cyclic = '{"text":"' + ("项目推进存在严重问题需要立即协调解决。" * 10)
    assert has_repetition_loop(cyclic) is True


def _stream_body(text: str, done_reason: str = "stop") -> bytes:
    c1 = dict(model="qwen-test", done=False, message={"role": "assistant", "content": text})
    c2 = dict(model="qwen-test", done=True, done_reason=done_reason, message={"role": "assistant", "content": ""},
              prompt_eval_count=100, eval_count=50)
    return ("\n".join(json.dumps(c, ensure_ascii=False) for c in (c1, c2)) + "\n").encode()


def test_provider_fixed_ctx_bounded_tokens_and_survives_virtual_300s(monkeypatch):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, content=_stream_body('{"topics":[],"resolutions":[],"todos":[],"place":"","host":"","attendees":[]}'),
                              headers={"content-type": "application/x-ndjson"})

    # Simulate wall clock advancing 20s on every monotonic() call (>75s total generation).
    clock = {"t": 1000.0}

    def fake_mono():
        clock["t"] += 20.0
        return clock["t"]

    monkeypatch.setattr("app.modules.meetings.minutes_v2_llm.time.monotonic", fake_mono)
    provider = MinutesV2LocalProvider(base_url="http://127.0.0.1:11434/v1", model="qwen3.5:4b", transport=httpx.MockTransport(handler))
    req = LlmRequest("meeting_minutes_v2", "minutes-v2-gov.2", "sys", {"turns": ["字" * 20000]}, {}, max_tokens=6144)
    resp = provider.complete(req)
    assert resp.finish_reason == "stop"
    body = captured["body"]
    assert body["options"]["num_ctx"] == 16384  # never blown up to 53248
    assert body["options"]["num_predict"] == 6144  # bounded, not -1
    assert body["think"] is False


def test_provider_cancellation_breaks_stream():
    cancel_event = threading.Event()
    lines = [
        json.dumps({"done": False, "message": {"content": "第一段"}}, ensure_ascii=False),
        json.dumps({"done": False, "message": {"content": "第二段"}}, ensure_ascii=False),
        json.dumps({"done": False, "message": {"content": "第三段"}}, ensure_ascii=False),
    ]

    class CancelStream(httpx.SyncByteStream):
        def __iter__(self):
            for line in lines:
                cancel_event.set()  # user cancels right after first chunk emitted
                yield (line + "\n").encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=CancelStream(), headers={"content-type": "application/x-ndjson"})

    provider = MinutesV2LocalProvider(cancel_event=cancel_event, transport=httpx.MockTransport(handler))
    req = LlmRequest("meeting_minutes_v2", "minutes-v2-gov.2", "sys", {}, {}, max_tokens=4096)
    with pytest.raises(MinutesV2Cancelled):
        provider.complete(req)

"""Local Ollama provider tailored for long-form minutes v2 generation.

Differs from v1 OllamaNativeLocalProvider in three verified failure points:
- Fixed bounded num_ctx (default 16384) instead of 2x input estimate (which pushed
  a 17k-token merge prompt to 53248 context and spilled KV cache off GPU).
- Bounded num_predict instead of -1, and NO 75-second wall-clock kill (merge of
  5 chunks needs far more than 75s at local 4B speeds); only true repeated-text
  cycles abort early.
- Cooperative cancellation closes the HTTP stream immediately, releasing GPU.
"""
from __future__ import annotations

import json
import re
import threading
import time

import httpx

from app.errors import AppError
from app.modules.ai.config import is_loopback_url
from app.modules.ai.errors import AiProviderError
from app.modules.ai.jsonutil import canonical_json
from app.modules.ai.model_contracts import LlmRequest, RawProviderResponse
from app.modules.ai.providers import OllamaNativeLocalProvider


class MinutesV2Cancelled(Exception):
    """Raised when the user cancels an in-flight v2 generation."""


def has_repetition_loop(text: str) -> bool:
    """Detect sustained exact block cycles in the trailing window (no false timeout)."""
    tail = text[-600:]
    # Repeated 16..80-char phrase at least 5 times back-to-back at the end of output.

    m = re.search(r"(.{16,80}?)\1{4,}$", tail, re.S)
    if m and len(set(m.group(1)) - set(" \n，。、,:：{}[]\"0123456789")) >= 3:
        return True
    # Pure punctuation / bracket tail runaway.
    if len(text) > 1200 and re.search(r"[\s\[\]{}\"\",，。、:：]{400}$", tail):
        return True
    return False


def _chat_url(base_url: str) -> str:
    base = (base_url or "http://127.0.0.1:11434/v1").strip().rstrip("/")
    if base.endswith("/api/chat"):
        return base
    if base.endswith("/api"):
        return base + "/chat"
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/api/chat"


class MinutesV2LocalProvider(OllamaNativeLocalProvider):
    """Single-attempt bounded local provider for v2 minutes and merge calls."""

    multipass_capable = True

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = "qwen3.5:4b",
        num_ctx: int = 16384,
        cancel_event: threading.Event | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url,
            model=model,
            temperature=0,
            num_ctx=num_ctx,
            unlimited_output=False,
            repeat_penalty=1.0,
            presence_penalty=1.5,
            transport=transport,
        )
        self.num_ctx = min(24576, max(8192, int(num_ctx or 16384)))
        self.cancel_event = cancel_event

    def local_cache_identity(self) -> list:
        return [*super().local_cache_identity(), "minutes-v2-fixed-ctx-bounded"]

    def _cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        if not is_loopback_url(self.base_url):
            raise AppError("ssrf_blocked", "本地模型 base_url 必须为回环地址", 422)
        if self._cancelled():
            raise MinutesV2Cancelled()
        user_content = req.user_payload if isinstance(req.user_payload, str) else json.dumps(req.user_payload, ensure_ascii=False)
        system_content = (
            req.system_prompt
            + "\n仅输出一个 JSON 对象，符合 JSON Schema："
            + canonical_json(req.response_schema)
        )
        num_predict = min(8192, max(1024, int(req.max_tokens or 6144)))
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_content},
            ],
            "think": False,
            "stream": True,
            "format": req.response_schema,
            "options": {
                "num_ctx": int(self.num_ctx),
                "num_predict": int(num_predict),
                "repeat_penalty": float(self.repeat_penalty),
                "repeat_last_n": 64,
                "presence_penalty": float(self.presence_penalty),
                "frequency_penalty": 0.0,
                "temperature": 0.0,
            },
        }
        timeout = max(180.0, float(req.timeout_s))
        url = _chat_url(self.base_url)
        text_parts: list[str] = []
        text_len = 0
        last_data: dict = {}
        next_check = 600
        started = time.monotonic()

        try:
            with httpx.Client(timeout=timeout, transport=self._transport) as client:
                with client.stream("POST", url, headers=self._headers(), json=body) as resp:
                    status = int(resp.status_code)
                    if status >= 400:
                        raise AiProviderError(f"模型服务请求失败（HTTP {status}）", retryable=False)
                    for line in resp.iter_lines():
                        if self._cancelled():
                            raise MinutesV2Cancelled()
                        if not line or not line.strip():
                            continue
                        chunk = json.loads(line)
                        last_data = chunk
                        msg = chunk.get("message") or {}
                        piece = msg.get("content") or ""
                        if piece:
                            text_parts.append(str(piece))
                            text_len += len(str(piece))
                        if text_len >= next_check:
                            next_check = text_len + 400
                            if has_repetition_loop("".join(text_parts)):
                                raise AiProviderError("模型输出出现连续重复，已中止本次输出", retryable=False)
                        if chunk.get("done"):
                            break
        except MinutesV2Cancelled:
            raise
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise AiProviderError("本地模型请求超时，请缩短输入或重试", retryable=False) from exc
        except httpx.HTTPError as exc:
            raise AiProviderError(f"本地模型连接异常：{str(exc)[:120]}", retryable=False) from exc
        except ValueError as exc:
            raise AiProviderError("本地模型返回了非 JSON 流数据", retryable=False) from exc

        if self._cancelled():
            raise MinutesV2Cancelled()
        text = "".join(text_parts)
        if not text.strip():
            raise AiProviderError("本地模型返回了空结果，请重试", retryable=False)
        done_reason = str(last_data.get("done_reason") or ("length" if len(text) > 0 and not last_data.get("done") else "stop"))
        finish_reason = "length" if (done_reason == "length" or not last_data.get("done")) else "stop"
        prompt_tokens = int(last_data.get("prompt_eval_count") or 0)
        completion_tokens = int(last_data.get("eval_count") or 0)
        usage_extra = {"elapsed_s": round(time.monotonic() - started, 2)}
        return RawProviderResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=str(last_data.get("model") or self.model),
            finish_reason=finish_reason,
            usage_raw=usage_extra,
        )

"""Model adapters: HTTP DeepSeek/local adapters, FakeProvider and ReplayProvider."""

from __future__ import annotations

import json
import math
import re
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.errors import AppError
from app.modules.ai.config import (
    DEFAULT_ALLOWED_HOSTS,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    KEY_ENV_VAR,
    is_loopback_url,
    redact_secret,
    validate_base_url,
)
from app.modules.ai.errors import AiProviderError
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.model_contracts import (
    LlmRequest,
    RawProviderResponse,
    estimate_tokens,
)
from app.modules.ai.model_contracts import ProviderPort as ProviderPort

QWEN_4B = "qwen3.5:4b"
QWEN_7B = "qwen2.5:7b-instruct-q4_k_m"
LOCAL_MODEL_DEFAULT = os.environ.get("TM_BOARD2_LOCAL_MODEL", "").strip() or QWEN_4B


def _endpoint_url(base_url: str) -> str:
    base = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _models_endpoint_url(base_url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(base_url.strip())
    path = parts.path.rstrip("/")
    if path.endswith("/chat/completions"):
        path = path[: -len("/chat/completions")]
    if not path.endswith("/models"):
        path += "/models"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def fetch_openai_models(
    base_url: str,
    api_key: str = "",
    allowed_hosts: list[str] | None = None,
    *,
    timeout_s: float = 8.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch GET {base_url}/models with SSRF/allowlist checks and secret redaction."""

    base = (base_url or DEFAULT_BASE_URL).strip()
    validate_base_url(base, allowed_hosts)
    parts_url = _models_endpoint_url(base)
    key = (api_key or "").strip()

    def clean_error(text: str) -> str:
        safe = redact_secret(text, key)
        if key:
            safe = safe.replace(key, "***REDACTED***")
        return safe[:160]

    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    timeout = max(1.0, min(float(timeout_s or 8.0), 10.0))
    try:
        with httpx.Client(
            timeout=timeout,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            verify=True,
        ) as client:
            resp = client.get(parts_url, headers=headers)
    except (httpx.TimeoutException, TimeoutError):
        return {"ok": False, "models": [], "message": "获取模型列表超时，请检查服务地址与网络"}
    except httpx.HTTPError as exc:
        detail = clean_error(str(exc))
        suffix = f"：{detail}" if detail else ""
        return {"ok": False, "models": [], "message": f"获取模型列表网络连接失败{suffix}"}
    except Exception as exc:  # noqa: BLE001 - never leak transport/auth details
        detail = clean_error(str(exc))
        suffix = f"：{detail}" if detail else ""
        return {"ok": False, "models": [], "message": f"获取模型列表失败{suffix}"}

    status = int(resp.status_code)
    if status != 200:
        if status in (401, 403):
            msg = f"认证未通过（HTTP {status}），请检查 API Key 与访问权限"
        elif status == 429:
            msg = "模型服务访问过于频繁（HTTP 429），请稍后再试"
        else:
            msg = f"获取模型列表失败（HTTP {status}）"
        return {"ok": False, "models": [], "message": msg}

    try:
        payload = resp.json()
    except ValueError:
        return {"ok": False, "models": [], "message": "模型服务返回的模型列表格式无效"}
    raw_items = None
    if isinstance(payload, dict):
        raw_items = payload.get("data")
        if raw_items is None:
            raw_items = payload.get("models")
    elif isinstance(payload, list):
        raw_items = payload
    if not isinstance(raw_items, list):
        return {"ok": False, "models": [], "message": "模型服务返回的模型列表格式无效"}

    models: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        mid = item.get("id") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        if not isinstance(mid, str):
            continue
        name = mid.strip()
        if name and name not in seen:
            seen.add(name)
            models.append(name)
    return {
        "ok": True,
        "models": models,
        "message": f"获取到 {len(models)} 个可用模型",
    }


class DeepSeekProvider:
    """OpenAI-compatible chat/completions HTTP adapter (DeepSeek cloud by default)."""

    is_network_provider = True
    is_external = True

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        *,
        allowed_hosts: list[str] | None = None,
        transport: httpx.BaseTransport | None = None,
        use_response_format: bool = True,
        temperature: float | None = None,
        top_p: float | None = None,
        num_ctx: int | None = None,
        disable_thinking: bool = False,
    ) -> None:
        if temperature is not None and (
            isinstance(temperature, bool) or not isinstance(temperature, (int, float))
            or not math.isfinite(float(temperature)) or not 0.0 <= float(temperature) <= 2.0
        ):
            raise ValueError("temperature 必须是 0..2 之间的有限数值")
        if top_p is not None and (
            isinstance(top_p, bool) or not isinstance(top_p, (int, float))
            or not math.isfinite(float(top_p)) or not 0.0 <= float(top_p) <= 1.0
        ):
            raise ValueError("top_p 必须是 0..1 之间的有限数值")
        self.temperature = float(temperature) if temperature is not None else None
        self.top_p = float(top_p) if top_p is not None else None
        self.num_ctx = int(num_ctx) if num_ctx is not None else None
        self.disable_thinking = bool(disable_thinking)
        self.api_key = api_key if api_key is not None else (os.environ.get(KEY_ENV_VAR) or "")
        self.base_url = base_url or DEFAULT_BASE_URL
        self.model = model or DEFAULT_MODEL
        self.allowed_hosts = list(allowed_hosts or DEFAULT_ALLOWED_HOSTS)
        self._transport = transport
        self.use_response_format = use_response_format
        self.is_external = not is_loopback_url(self.base_url)
        self.provider_name = "deepseek" if self.is_external else "openai_compatible"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        validate_base_url(self.base_url, self.allowed_hosts)
        if not is_loopback_url(self.base_url) and not self.api_key:
            raise AiProviderError("未配置模型 API Key，无法调用外部模型", retryable=False)
        user_content = (
            req.user_payload
            if isinstance(req.user_payload, str)
            else json.dumps(req.user_payload, ensure_ascii=False)
        )
        system_content = (
            req.system_prompt
            + "\n仅输出一个 JSON 对象，符合 JSON Schema："
            + canonical_json(req.response_schema)
        )
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": int(req.max_tokens),
            "stream": False,
        }
        effort = getattr(self, "reasoning_effort", None)
        if effort is not None:
            body["reasoning_effort"] = effort
        if self.model == "deepseek-flash" and (
            self.disable_thinking
            or req.prompt_version.startswith("material_events.")
            or (req.prompt_version.startswith("layered.") and not req.prompt_version.startswith("layered.1."))
        ):
            body["thinking"] = {"type": "disabled"}
        if self.use_response_format:
            if getattr(self, "native_json_schema", False):
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "tm_structured_response",
                        "strict": True,
                        "schema": req.response_schema,
                    },
                }
            else:
                body["response_format"] = {"type": "json_object"}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.top_p is not None:
            body["top_p"] = self.top_p
        if self.num_ctx is not None:
            body["options"] = {"num_ctx": int(self.num_ctx)}

        timeout = max(1.0, float(req.timeout_s))
        try:
            with httpx.Client(timeout=timeout, transport=self._transport) as client:
                resp = client.post(
                    _endpoint_url(self.base_url),
                    headers=self._headers(),
                    json=body,
                )
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise AiProviderError("模型服务请求超时", retryable=True) from exc
        except httpx.HTTPError as exc:
            safe = redact_secret(str(exc), self.api_key)
            raise AiProviderError(f"模型网络连接失败：{safe[:120]}", retryable=True) from exc

        status = int(resp.status_code)
        if status == 429 or status >= 500:
            raise AiProviderError(f"模型服务限流或不可用（HTTP {status}）", retryable=True, details={"http_status": status})
        if status >= 400:
            raise AiProviderError(f"模型服务拒绝请求（HTTP {status}）", retryable=False, details={"http_status": status})

        try:
            data = resp.json()
            choices = data["choices"]
            first = choices[0]
            if effort == "none" and any(
                first["message"].get(key) for key in ("reasoning", "reasoning_content", "thinking")
            ):
                raise AiProviderError("本地模型未按要求关闭思考", retryable=False)
            text = first["message"]["content"]
            if isinstance(text, list):
                text = "".join(
                    part.get("text", "") for part in text if isinstance(part, dict)
                )
            text = str(text or "")
            finish_reason = str(first.get("finish_reason") or "stop")
            model = str(data.get("model") or self.model)
            usage = data.get("usage") or {}
            usage_raw = dict(usage) if isinstance(usage, dict) else {}
            prompt_tokens = int(usage.get("prompt_tokens") or estimate_tokens(system_content + user_content))
            completion_tokens = int(usage.get("completion_tokens") or estimate_tokens(text))
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AiProviderError("模型响应结构无效（缺少 choices/message）", retryable=False) from exc

        return RawProviderResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            finish_reason=finish_reason,
            usage_raw=usage_raw,
        )


class OpenAICompatibleLocalProvider(DeepSeekProvider):
    """OpenAI-compatible local adapter restricted to loopback base_url."""

    provider_name = "local"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = LOCAL_MODEL_DEFAULT,
        api_key: str = "",
        *,
        transport: httpx.BaseTransport | None = None,
        use_response_format: bool = False,
        temperature: float | None = None,
        num_ctx: int | None = None,
    ) -> None:
        if not is_loopback_url(base_url):
            raise AppError("ssrf_blocked", "本地模型 base_url 必须为回环地址", 422)
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            model=model,
            allowed_hosts=[],
            transport=transport,
            use_response_format=use_response_format,
            temperature=temperature,
            num_ctx=num_ctx,
        )
        self.is_external = False
        self.provider_name = "local"
        self.reasoning_effort = "none" if model == QWEN_4B else None

    def local_cache_identity(self) -> list[Any]:
        """Resolve mutable Ollama tags before reading a cached answer."""
        identity = [self.reasoning_effort, self.num_ctx, self.use_response_format]
        if self.model not in (QWEN_4B, QWEN_7B):
            return identity
        root = self.base_url.rstrip("/").removesuffix("/v1")
        if not is_loopback_url(root):
            raise AppError("ssrf_blocked", "本地模型 base_url 必须为回环地址", 422)
        try:
            resp = httpx.get(f"{root}/api/tags", timeout=0.8, trust_env=False)
            resp.raise_for_status()
            for item in resp.json()["models"]:
                if item.get("name") == self.model and item.get("digest"):
                    return [*identity, item["digest"]]
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            pass
        # Never reuse a stale answer when the installed version is unknown.
        return [*identity, uuid.uuid4().hex]

    multipass_capable = False

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        if not is_loopback_url(self.base_url):
            raise AppError("ssrf_blocked", "本地模型 base_url 必须为回环地址", 422)
        return super().complete(req)


def _ollama_chat_url(base_url: str) -> str:
    base = (base_url or "http://127.0.0.1:11434/v1").strip().rstrip("/")
    if base.endswith("/api/chat"):
        return base
    if base.endswith("/api"):
        return base + "/chat"
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/api/chat"


_LOOP_CJK_ALNUM = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")


def _looks_like_loop(text: str) -> bool:
    """Detect runaway generation loops across whitespace, punctuation or numbering."""
    tail = text[-1200:]
    if len(tail) < 120:
        return False
    last = text[-240:]
    # 1. Tail consisting purely of whitespace / JSON punctuation (grammar allows endless whitespace).
    if not _LOOP_CJK_ALNUM.search(last):
        return True
    # 2. Exact block period repetition (p from 2..200 repeated >=4 times at tail).
    end = text[-800:]
    n = len(end)
    for p in range(2, 201):
        if p * 4 > n:
            break
        unit = end[-p:]
        if end[-2 * p:-p] == unit and end[-3 * p:-2 * p] == unit and end[-4 * p:-3 * p] == unit:
            return True
    # 3. Number-normalized exact period repetition (catches loops incrementing only indices).
    norm = re.sub(r"\d+", "#", tail)
    for p in range(4, 220):
        if p * 5 > len(norm):
            break
        unit = norm[-p:]
        if _LOOP_CJK_ALNUM.search(unit) and all(norm[-(k + 1) * p:-k * p] == unit for k in range(1, 5)):
            return True
    return False


class OllamaNativeLocalProvider(OpenAICompatibleLocalProvider):
    """Ollama native /api/chat adapter with uncapped output and per-request num_ctx."""

    multipass_capable = True

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = QWEN_4B,
        api_key: str = "",
        *,
        transport: httpx.BaseTransport | None = None,
        temperature: float | None = 0.0,
        num_ctx: int | None = 32768,
        unlimited_output: bool = True,
        repeat_penalty: float = 1.0,
        presence_penalty: float = 1.5,
    ) -> None:
        super().__init__(
            base_url=base_url,
            model=model,
            api_key=api_key,
            transport=transport,
            use_response_format=False,
            temperature=temperature,
            num_ctx=num_ctx or 32768,
        )
        self.num_ctx = max(4096, int(self.num_ctx or 32768))
        self.unlimited_output = bool(unlimited_output)
        self.repeat_penalty = float(repeat_penalty)
        self.presence_penalty = float(presence_penalty)
        self.native_json_schema = True

    def local_cache_identity(self) -> list[Any]:
        return [
            *super().local_cache_identity(),
            "ollama-native-v2",
            self.num_ctx,
            self.unlimited_output,
            self.repeat_penalty,
            self.presence_penalty,
        ]

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        if not is_loopback_url(self.base_url):
            raise AppError("ssrf_blocked", "本地模型 base_url 必须为回环地址", 422)
        user_content = (
            req.user_payload
            if isinstance(req.user_payload, str)
            else json.dumps(req.user_payload, ensure_ascii=False)
        )
        system_content = (
            req.system_prompt
            + "\n仅输出一个 JSON 对象，符合 JSON Schema："
            + canonical_json(req.response_schema)
        )
        num_ctx = self.num_ctx
        est_tokens = estimate_tokens(system_content + user_content)
        if est_tokens * 2 + 8192 > num_ctx:
            num_ctx = int((est_tokens * 2 + 8192 + 4095) // 4096) * 4096

        url = _ollama_chat_url(self.base_url)
        timeout = max(1.0, float(req.timeout_s))

        attempts = []
        if self.unlimited_output:
            attempts.append({"num_predict": -1, "repeat_penalty": self.repeat_penalty})
            attempts.append({"num_predict": 8192, "repeat_penalty": max(1.25, self.repeat_penalty + 0.15)})
        else:
            attempts.append({"num_predict": int(req.max_tokens), "repeat_penalty": self.repeat_penalty})

        last_err: Exception | None = None
        for attempt_i, plan in enumerate(attempts):
            options: dict[str, Any] = {
                "num_ctx": int(num_ctx),
                "num_predict": int(plan["num_predict"]),
                "repeat_penalty": float(plan["repeat_penalty"]),
                "repeat_last_n": 64,
                "presence_penalty": (float(req.presence_penalty) if req.presence_penalty is not None else self.presence_penalty),
                "frequency_penalty": 0.0,
            }
            if self.temperature is not None:
                options["temperature"] = float(self.temperature)
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_content},
                ],
                "think": False,
                "stream": True,
                "format": req.response_schema,
                "options": options,
            }
            try:
                text_parts: list[str] = []
                text_len = 0
                last_data: dict[str, Any] = {}
                next_check = 400
                looped = False
                first_token_at = None
                with httpx.Client(timeout=timeout, transport=self._transport) as client:
                    with client.stream("POST", url, headers=self._headers(), json=body) as resp:
                        status = int(resp.status_code)
                        if status == 429 or status >= 500:
                            raise AiProviderError(f"模型服务限流或不可用（HTTP {status}）", retryable=True, details={"http_status": status})
                        if status >= 400:
                            raise AiProviderError(f"模型服务拒绝请求（HTTP {status}）", retryable=False, details={"http_status": status})
                        for line in resp.iter_lines():
                            if not line or not line.strip():
                                continue
                            chunk = json.loads(line)
                            last_data = chunk
                            msg = chunk.get("message") or {}
                            if msg.get("thinking"):
                                raise AiProviderError("本地模型未按要求关闭思考", retryable=False)
                            piece = msg.get("content") or ""
                            if piece:
                                if first_token_at is None:
                                    first_token_at = time.monotonic()
                                text_parts.append(str(piece))
                                text_len += len(str(piece))
                            if self.unlimited_output and (text_len >= next_check or (first_token_at and time.monotonic() - first_token_at > 75)):
                                next_check = text_len + 64
                                current = "".join(text_parts)
                                timed_out_gen = bool(first_token_at and time.monotonic() - first_token_at > 75)
                                if timed_out_gen or _looks_like_loop(current) or len(current) > 60000:
                                    looped = True
                                    break
                            if chunk.get("done"):
                                break
                if looped:
                    last_err = AiProviderError("模型输出出现重复循环，已中止", retryable=True)
                    if attempt_i + 1 >= len(attempts):
                        raise last_err
                    continue
                text = "".join(text_parts)
                done_reason = str(last_data.get("done_reason") or "stop")
                finish_reason = "length" if done_reason == "length" else "stop"
                prompt_tokens = int(last_data.get("prompt_eval_count") or estimate_tokens(system_content + user_content))
                completion_tokens = int(last_data.get("eval_count") or estimate_tokens(text))
                return RawProviderResponse(
                    text=text,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    model=str(last_data.get("model") or self.model),
                    finish_reason=finish_reason,
                    usage_raw={},
                )
            except AiProviderError as exc:
                last_err = exc
                if not exc.retryable or attempt_i + 1 >= len(attempts):
                    raise
            except (httpx.TimeoutException, TimeoutError) as exc:
                last_err = AiProviderError("模型服务请求超时", retryable=True)
                if attempt_i + 1 >= len(attempts):
                    raise last_err from exc
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                last_err = AiProviderError(f"模型输出或网络异常：{str(exc)[:100]}", retryable=True)
                if attempt_i + 1 >= len(attempts):
                    raise last_err from exc
        if last_err is not None:
            raise last_err
        raise AiProviderError("模型调用失败", retryable=True)


def _extract_error_from_dict(item: dict[str, Any]) -> Exception | None:
    err = item.get("__error__", item.get("error"))
    if err is None:
        return None
    if isinstance(err, Exception):
        return err
    if isinstance(err, dict):
        code = str(err.get("code") or err.get("type") or "error")
        msg = str(err.get("message") or code)
        retryable = bool(err.get("retryable", code in ("http_429", "http_500", "http_503", "timeout")))
        if code == "timeout":
            return TimeoutError(msg or "模拟模型请求超时")
        return AiProviderError(msg, retryable=retryable, details={"simulated": code})
    code_s = str(err).lower()
    if code_s in ("timeout", "timedout", "readtimeout"):
        return TimeoutError("模拟模型请求超时")
    if code_s in ("429", "http_429", "rate_limit"):
        return AiProviderError("模拟模型限流 HTTP 429", retryable=True)
    if code_s.startswith("http_") and code_s[5:].isdigit():
        st = int(code_s[5:])
        return AiProviderError(f"模拟 HTTP {st}", retryable=(st == 429 or st >= 500), details={"http_status": st})
    return AiProviderError(str(err), retryable=False)


def materialize_fake_item(item: Any, req: LlmRequest, default_model: str) -> RawProviderResponse:
    if callable(item):
        try:
            produced = item(req)
        except TypeError:
            produced = item()
        return materialize_fake_item(produced, req, default_model)
    if isinstance(item, Exception):
        raise item
    if isinstance(item, RawProviderResponse):
        if item.model:
            return item
        return RawProviderResponse(
            text=item.text,
            prompt_tokens=item.prompt_tokens,
            completion_tokens=item.completion_tokens,
            model=default_model,
            finish_reason=item.finish_reason,
            usage_raw=item.usage_raw,
        )
    if isinstance(item, str):
        text = item
        return RawProviderResponse(
            text=text,
            prompt_tokens=estimate_tokens(req.system_prompt + canonical_json(req.user_payload)),
            completion_tokens=estimate_tokens(text),
            model=default_model,
            finish_reason="stop",
        )
    if isinstance(item, dict):
        err = _extract_error_from_dict(item)
        if err is not None:
            raise err
        wrapper_keys = {"text", "finish_reason", "prompt_tokens", "completion_tokens", "model", "usage_raw", "usage"}
        is_response_wrapper = ("data" in item and bool(wrapper_keys & set(item))) or (
            "text" in item and set(item).issubset(wrapper_keys | {"json", "purpose"})
        )
        if is_response_wrapper:
            if "text" in item and isinstance(item["text"], str):
                text = item["text"]
            else:
                payload_data = item.get("data", item.get("json", {}))
                text = payload_data if isinstance(payload_data, str) else json.dumps(payload_data, ensure_ascii=False)
            usage = item.get("usage") or {}
            p_tok = item.get("prompt_tokens", usage.get("prompt_tokens"))
            c_tok = item.get("completion_tokens", usage.get("completion_tokens"))
            return RawProviderResponse(
                text=text,
                prompt_tokens=int(p_tok) if p_tok is not None else estimate_tokens(req.system_prompt + canonical_json(req.user_payload)),
                completion_tokens=int(c_tok) if c_tok is not None else estimate_tokens(text),
                model=str(item.get("model") or default_model),
                finish_reason=str(item.get("finish_reason") or "stop"),
                usage_raw=dict(usage) if isinstance(usage, dict) else {},
            )
        payload_text = json.dumps(item, ensure_ascii=False)
        return RawProviderResponse(
            text=payload_text,
            prompt_tokens=estimate_tokens(req.system_prompt + canonical_json(req.user_payload)),
            completion_tokens=estimate_tokens(payload_text),
            model=default_model,
            finish_reason="stop",
        )
    raise AssertionError(f"FakeProvider 不支持的脚本项类型: {type(item).__name__}")


class FakeProvider:
    """Scripted in-memory provider supporting purpose routing, queues, errors and metrics."""

    is_network_provider = False

    def __init__(
        self,
        responses: Any = None,
        *,
        by_purpose: dict[str, list] | None = None,
        default: Any = None,
        model: str = "fake-model",
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        is_external: bool = False,
        latency_s: float = 0.0,
        repeat_purpose_last: bool = True,
    ) -> None:
        self.model = model
        self.is_external = is_external
        self.prompt_tokens_override = prompt_tokens
        self.completion_tokens_override = completion_tokens
        self.latency_s = latency_s
        self.repeat_purpose_last = repeat_purpose_last
        self._lock = threading.Lock()
        self.calls: list[LlmRequest] = []
        self.prompt_tokens_total = 0
        self.completion_tokens_total = 0
        self.active_calls = 0
        self.max_concurrency_seen = 0

        self.queue: list[Any] = []
        self.by_purpose: dict[str, list] = {}
        self.default_item = default
        self._match_rules: list[dict[str, Any]] = []
        self._purpose_cursors: dict[str, int] = {}
        self.match_call_counts: dict[int, int] = {}

        if isinstance(responses, dict) and any(
            k in responses for k in ("by_purpose", "queue", "match", "default", "responses")
        ) and default is None and by_purpose is None:
            script = responses
            q = script.get("queue")
            if q is not None:
                self.queue = list(q)
            elif isinstance(script.get("responses"), list) and "by_purpose" not in script:
                self.queue = list(script["responses"])
            bp = script.get("by_purpose") or {}
            self.by_purpose = {str(k): list(v) if isinstance(v, list) else [v] for k, v in bp.items()}
            self._match_rules = list(script.get("match") or [])
            if "default" in script:
                self.default_item = script["default"]
        elif isinstance(responses, list):
            self.queue = list(responses)
        elif isinstance(responses, dict):
            self.by_purpose = {str(k): list(v) if isinstance(v, list) else [v] for k, v in responses.items()}
        elif responses is not None and not callable(responses):
            self.default_item = responses
        elif callable(responses):
            self.default_item = responses

        if by_purpose:
            for k, v in by_purpose.items():
                self.by_purpose[str(k)] = list(v) if isinstance(v, list) else [v]

    @classmethod
    def from_script_file(cls, path: str | Path, **kwargs: Any) -> FakeProvider:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(raw, **kwargs)

    def enqueue(self, item: Any, purpose: str | None = None) -> None:
        with self._lock:
            if purpose is None:
                self.queue.append(item)
            else:
                self.by_purpose.setdefault(purpose, []).append(item)

    def reset_metrics(self) -> None:
        with self._lock:
            self.calls.clear()
            self.prompt_tokens_total = 0
            self.completion_tokens_total = 0

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.calls)

    @property
    def total_tokens(self) -> int:
        with self._lock:
            return self.prompt_tokens_total + self.completion_tokens_total

    def _pick_item(self, req: LlmRequest) -> Any:
        for idx, rule in enumerate(self._match_rules):
            purpose_filter = rule.get("purpose")
            if purpose_filter and purpose_filter != req.purpose:
                continue
            needle = rule.get("contains")
            if needle is not None and str(needle) not in json.dumps(req.user_payload, ensure_ascii=False):
                continue
            responses = rule.get("responses")
            if isinstance(responses, list) and responses:
                pos = self.match_call_counts.get(idx, 0)
                self.match_call_counts[idx] = pos + 1
                if len(responses) == 1:
                    return responses[0]
                return responses[pos] if pos < len(responses) else responses[-1]
            if "response" in rule:
                return rule["response"]
            return rule
        if self.queue:
            return self.queue.pop(0)
        lst = self.by_purpose.get(req.purpose)
        if lst:
            pos = self._purpose_cursors.get(req.purpose, 0)
            if pos < len(lst):
                self._purpose_cursors[req.purpose] = pos + 1
                return lst[pos]
            if self.repeat_purpose_last:
                return lst[-1]
            raise AssertionError(f"FakeProvider purpose={req.purpose} 脚本已耗尽")
        if self.default_item is not None:
            return self.default_item
        return {"items": []}

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        with self._lock:
            self.calls.append(req)
            self.active_calls += 1
            self.max_concurrency_seen = max(self.max_concurrency_seen, self.active_calls)
        try:
            if self.latency_s > 0:
                time.sleep(self.latency_s)
            with self._lock:
                item = self._pick_item(req)
            resp = materialize_fake_item(item, req, self.model)
            p_tok = (
                int(self.prompt_tokens_override)
                if self.prompt_tokens_override is not None
                else resp.prompt_tokens
            )
            c_tok = (
                int(self.completion_tokens_override)
                if self.completion_tokens_override is not None
                else resp.completion_tokens
            )
            if p_tok != resp.prompt_tokens or c_tok != resp.completion_tokens:
                resp = RawProviderResponse(
                    text=resp.text,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    model=resp.model or self.model,
                    finish_reason=resp.finish_reason,
                    usage_raw=resp.usage_raw,
                )
            with self._lock:
                self.prompt_tokens_total += p_tok
                self.completion_tokens_total += c_tok
            return resp
        finally:
            with self._lock:
                self.active_calls -= 1


class ReplayMissError(AssertionError):
    """Raised when ReplayProvider has no recorded entry for a request hash."""


class ReplayProvider:
    """Deterministic replay by sha256(purpose + system_prompt + canonical(user_payload))."""

    is_network_provider = False

    def __init__(
        self,
        records: dict[str, Any] | None = None,
        directory: str | Path | None = None,
        *,
        fallback: FakeProvider | None = None,
    ) -> None:
        self.records: dict[str, Any] = {}
        self.fallback = fallback
        self.calls: list[LlmRequest] = []
        self.misses: list[str] = []
        self._lock = threading.Lock()
        self.model = "replay-model"
        if records:
            self._load_mapping(records)
        if directory is not None:
            self.load_directory(directory)
        elif records is None:
            default_dir = Path(__file__).resolve().parents[3] / "evals" / "replay"
            if default_dir.is_dir():
                self.load_directory(default_dir)

    @staticmethod
    def request_key(req_or_purpose: str, system_prompt: str = "", user_payload: Any = None) -> str:
        if isinstance(req_or_purpose, str):
            purpose = req_or_purpose
        else:
            purpose = req_or_purpose.purpose
            system_prompt = req_or_purpose.system_prompt
            user_payload = req_or_purpose.user_payload
        return sha256_hex(purpose + system_prompt + canonical_json(user_payload))

    def _load_mapping(self, mapping: dict[str, Any]) -> None:
        from app.modules.ai.prompts import get_prompt

        if "records" in mapping and isinstance(mapping["records"], dict):
            mapping = mapping["records"]
        for key, entry in mapping.items():
            if isinstance(entry, dict) and "response" in entry and "purpose" in entry:
                sys_prompt = entry.get("system_prompt")
                if sys_prompt is None:
                    try:
                        _pv, sys_prompt, _sc = get_prompt(entry["purpose"])
                    except KeyError:
                        sys_prompt = ""
                k = self.request_key(entry["purpose"], sys_prompt, entry.get("user_payload"))
                self.records[k] = entry["response"]
            else:
                self.records[str(key)] = entry

    def load_directory(self, directory: str | Path) -> int:
        count = 0
        for path in sorted(Path(directory).glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for case in data:
                    if isinstance(case, dict) and "purpose" in case and "response" in case:
                        self.register(
                            case["purpose"],
                            case.get("response"),
                            system_prompt=case.get("system_prompt", ""),
                            user_payload=case.get("user_payload", {}),
                        )
                        count += 1
            elif isinstance(data, dict):
                if "records" in data and isinstance(data["records"], dict):
                    self._load_mapping(data)
                    count += len(data["records"])
                else:
                    case_keys = [
                        k for k, v in data.items()
                        if isinstance(v, dict) and "response" in v and "purpose" in v
                    ]
                    if case_keys:
                        self._load_mapping({k: data[k] for k in case_keys})
                        count += len(case_keys)
                    else:
                        before = len(self.records)
                        self._load_mapping(data)
                        count += len(self.records) - before
        return count

    def register(
        self,
        req_or_purpose: str,
        response: Any,
        *,
        system_prompt: str = "",
        user_payload: Any = None,
    ) -> str:
        if not isinstance(req_or_purpose, str):
            key = self.request_key(req_or_purpose)
        else:
            key = self.request_key(req_or_purpose, system_prompt, user_payload)
        self.records[key] = response
        return key

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        key = self.request_key(req)
        with self._lock:
            self.calls.append(req)
        if key in self.records:
            return materialize_fake_item(self.records[key], req, self.model)
        with self._lock:
            self.misses.append(key)
        if self.fallback is not None:
            return self.fallback.complete(req)
        raise ReplayMissError(f"ReplayProvider 未命中请求哈希 {key} (purpose={req.purpose})")


def make_request_id() -> str:
    return uuid.uuid4().hex

"""Provider-neutral request, response and completion interface."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class LlmRequest:
    purpose: str
    prompt_version: str
    system_prompt: str
    user_payload: dict | str
    response_schema: dict
    max_tokens: int = 4096
    timeout_s: float = 60.0
    job_id: str | None = None
    step_key: str | None = None
    allow_external: bool = False
    presence_penalty: float | None = None


@dataclass(frozen=True)
class LlmResult:
    data: dict
    raw_text: str
    prompt_tokens: int
    completion_tokens: int
    model: str
    finish_reason: str
    repaired_syntax_only: bool
    cache_hit: bool
    latency_ms: float


@dataclass(frozen=True)
class RawProviderResponse:
    text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    finish_reason: str = "stop"
    usage_raw: dict[str, Any] = field(default_factory=dict)


class ProviderPort(Protocol):
    is_network_provider: bool = False

    def complete(self, req: LlmRequest) -> RawProviderResponse:
        ...


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text or "") / 1.5))

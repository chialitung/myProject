"""Public AI API and per-context gateway assembly."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from app.modules.ai.calls import AiGateway, compute_cache_key, recover_stale_reservations
from app.modules.ai.config import AI_SCRIPT_ENV
from app.modules.ai.errors import (
    AiDisabledError,
    AiOutputInvalid,
    AiProviderError,
    BudgetExceededError,
    ExternalConsentRequired,
)
from app.modules.ai.model_contracts import LlmRequest, LlmResult, ProviderPort, RawProviderResponse
from app.modules.ai.provider_factory import QA_BASE_URL_DEFAULT, QA_MODEL_DEFAULT, get_ai_provider, get_qa_provider
from app.modules.ai.providers import (
    DeepSeekProvider,
    FakeProvider,
    OpenAICompatibleLocalProvider,
    ReplayProvider,
)
from app.platform.config import paths_for_db

__all__ = [
    "LlmRequest",
    "LlmResult",
    "AiGateway",
    "AiDisabledError",
    "ExternalConsentRequired",
    "BudgetExceededError",
    "AiProviderError",
    "AiOutputInvalid",
    "ProviderPort",
    "RawProviderResponse",
    "DeepSeekProvider",
    "OpenAICompatibleLocalProvider",
    "FakeProvider",
    "ReplayProvider",
    "get_ai_gateway",
    "get_ai_provider",
    "QA_BASE_URL_DEFAULT",
    "QA_MODEL_DEFAULT",
    "get_qa_gateway",
    "get_qa_provider",
    "recover_stale_reservations",
    "compute_cache_key",
]


def get_ai_gateway(ctx: Any) -> AiGateway:
    cached = getattr(ctx, "_ai_gateway", None)
    if cached is not None:
        return cached
    script_path = os.environ.get(AI_SCRIPT_ENV)
    provider: ProviderPort | None = None
    if script_path and Path(script_path).is_file():
        provider = FakeProvider.from_script_file(script_path)
    elif getattr(ctx, "_ai_provider", None) is not None:
        provider = ctx._ai_provider
    paths = paths_for_db(ctx.db_path)
    gateway = AiGateway(ctx.db_path, paths.config_dir, provider=provider)
    gateway._ctx = ctx
    ctx._ai_gateway = gateway
    return gateway


def get_qa_gateway(ctx: Any, provider_override: Any = None) -> AiGateway:
    provider = provider_override if provider_override is not None else getattr(ctx, "_qa_provider_override", None)
    if provider is None:
        provider = get_qa_provider(ctx.db_path)
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)

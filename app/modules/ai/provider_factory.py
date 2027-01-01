"""Resolve injected, local and hosted providers using one configuration snapshot."""

from __future__ import annotations

from typing import Any

from app.modules.ai.config import DEFAULT_BASE_URL, DEFAULT_MODEL, is_loopback_url, load_ai_config
from app.modules.ai.model_contracts import ProviderPort
from app.modules.ai.providers import LOCAL_MODEL_DEFAULT, DeepSeekProvider, OpenAICompatibleLocalProvider

QA_MODEL_DEFAULT = LOCAL_MODEL_DEFAULT
QA_BASE_URL_DEFAULT = "http://127.0.0.1:11434/v1"


def get_ai_provider(ctx: Any, req_purpose: str, *, config: dict[str, Any] | None = None) -> ProviderPort:
    overrides = getattr(ctx, "_ai_provider_overrides", None)
    if isinstance(overrides, dict):
        if req_purpose in overrides:
            return overrides[req_purpose]
        if "*" in overrides:
            return overrides["*"]
    direct = getattr(ctx, "_ai_provider", None)
    if direct is not None:
        return direct

    db_path = getattr(ctx, "db_path", ctx)
    cfg = config if config is not None else load_ai_config(db_path)
    prov_kind = str(cfg.get("provider") or "deepseek").lower()
    model = cfg.get("model") or DEFAULT_MODEL
    base_url = cfg.get("base_url") or DEFAULT_BASE_URL
    if prov_kind == "local":
        local_url = base_url if is_loopback_url(base_url) else "http://127.0.0.1:11434/v1"
        return OpenAICompatibleLocalProvider(
            base_url=local_url,
            model=model,
            api_key=cfg.get("effective_api_key") or "",
        )
    return DeepSeekProvider(
        api_key=cfg.get("effective_api_key") or "",
        base_url=base_url,
        model=model,
        allowed_hosts=list(cfg.get("allowed_hosts") or []),
    )


def get_qa_provider(db_path: Any, overrides: dict[str, Any] | None = None) -> OpenAICompatibleLocalProvider:
    ov = overrides or {}
    provider = OpenAICompatibleLocalProvider(
        base_url=str(ov.get("base_url") or QA_BASE_URL_DEFAULT),
        model=str(ov.get("model") or QA_MODEL_DEFAULT),
        api_key="",
        use_response_format=bool(ov.get("use_response_format", True)),
        temperature=float(ov.get("temperature", 0.1)),
        num_ctx=int(ov["num_ctx"]) if ov.get("num_ctx") is not None else 4096,
    )
    provider.is_network_provider = False
    return provider

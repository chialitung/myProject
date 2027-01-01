"""Meeting summary tiers: normal (local Qwen 4B) and advanced (DeepSeek V4.1 Flash).

Keeps provider selection, prompt version and external-sending identity separate
per tier so choosing a summary tier never mutates global AI settings.
"""

from urllib.parse import urlsplit

from app.errors import AppError
from app.modules.ai.config import is_loopback_url, load_ai_config
from app.modules.ai.gateway import AiGateway, get_ai_gateway
from app.modules.ai.providers import DeepSeekProvider, OllamaNativeLocalProvider
from app.modules.meetings import insights
from app.platform.config import paths_for_db

NORMAL = "normal"
ADVANCED = "advanced"
TIERS = (NORMAL, ADVANCED)

QWEN_LOCAL_URL = "http://127.0.0.1:11434/v1"
FLASH_MODEL = "deepseek-flash"
FLASH_BASE_URL = "https://api.deepseek.com"
FLASH_HOST = "api.deepseek.com"
FLASH_ALLOWED_HOSTS = ["api.deepseek.com"]


def _normal_base_url(cfg):
    # Respect an explicitly configured local OpenAI-compatible loopback endpoint
    # (useful for local Ollama on another port and for isolated test servers).
    base_url = str(cfg.get("base_url") or "")
    if str(cfg.get("provider") or "").lower() == "local" and is_loopback_url(base_url):
        return base_url
    return QWEN_LOCAL_URL


def resolve_tier(ctx, tier):
    if tier not in TIERS:
        raise AppError("validation_error", "未知的总结档位", 422)
    cfg = load_ai_config(ctx.db_path)
    if tier == NORMAL:
        base_url = _normal_base_url(cfg)
        return {
            "tier": NORMAL,
            "model": "qwen3.5:4b",
            "base_url": base_url,
            "target": urlsplit(base_url).hostname or "127.0.0.1",
            "external": False,
            "prompt_version": insights.VERSION,
            "purpose": "meeting_insights",
        }
    return {
        "tier": ADVANCED,
        "model": FLASH_MODEL,
        "base_url": FLASH_BASE_URL,
        "target": FLASH_HOST,
        "external": True,
        "prompt_version": insights.FLASH_VERSION,
        "purpose": "meeting_insights_advanced",
    }


def public_target(ctx, tier):
    spec = resolve_tier(ctx, tier)
    return {k: spec[k] for k in ("model", "target", "external")}


def public_tiers(ctx):
    cfg = load_ai_config(ctx.db_path)
    specs = [resolve_tier(ctx, NORMAL), resolve_tier(ctx, ADVANCED)]
    advanced_ok = bool(cfg.get("enabled", True) and cfg.get("effective_api_key"))
    hints = {
        NORMAL: "本机 Ollama 运行，不发送外部接口，不消耗 API 费用",
        ADVANCED: "DeepSeek V4.1 Flash，发言文本将外发至官方接口并产生费用",
    }
    out = []
    for spec in specs:
        available = True if spec["tier"] == NORMAL else advanced_ok
        hint = hints[spec["tier"]]
        if spec["tier"] == ADVANCED and not available:
            hint += "（未配置密钥或 AI 已停用）"
        out.append(
            dict(
                key=spec["tier"],
                label="普通总结" if spec["tier"] == NORMAL else "高级总结",
                model=spec["model"],
                target=spec["target"],
                external=spec["external"],
                available=available,
                hint=hint,
            )
        )
    return out


def make_gateway(ctx, spec):
    """Build an isolated gateway for the chosen tier without touching global config."""
    # Tests and DI overrides inject FakeProvider via ctx._ai_provider / overrides.
    if getattr(ctx, "_ai_provider", None) is not None or getattr(ctx, "_ai_provider_overrides", None):
        return get_ai_gateway(ctx)

    cfg = load_ai_config(ctx.db_path)
    if spec["tier"] == NORMAL:
        # Native /api/chat path: per-request num_ctx (not capped by server 4096 default)
        # and num_predict=-1 (no output token cap) for multi-pass quality.
        provider = OllamaNativeLocalProvider(
            base_url=spec["base_url"],
            model=spec["model"],
            temperature=0,
            num_ctx=32768,
            unlimited_output=True,
        )
    else:
        provider = DeepSeekProvider(
            api_key=cfg.get("effective_api_key") or "",
            base_url=spec["base_url"],
            model=spec["model"],
            allowed_hosts=list(FLASH_ALLOWED_HOSTS),
            use_response_format=True,
            temperature=0,
            disable_thinking=True,
        )
    gateway = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)
    gateway._ctx = ctx
    return gateway

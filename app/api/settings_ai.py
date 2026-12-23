"""AI settings routes under /api/v2 (never expose plaintext API keys)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.api.ai import get_ai_gateway_dep
from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.ai import providers
from app.modules.ai.config import is_loopback_url, load_ai_config, public_ai_config, save_ai_config
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.platform.db import engine

router = APIRouter()


def _rev(db_path) -> int:
    with engine.connection(db_path, readonly=True) as conn:
        return int(engine.current_revision(conn))


@router.get("/api/v2/settings/ai")
def get_ai_settings(ctx: AppContext = Depends(get_context)):
    return JSONResponse(
        content={"data": public_ai_config(ctx.db_path), "revision": _rev(ctx.db_path)},
        headers={"ETag": f'"rev-{_rev(ctx.db_path)}"'},
    )


@router.put("/api/v2/settings/ai")
def put_ai_settings(payload: dict[str, Any], ctx: AppContext = Depends(get_context)):
    if not isinstance(payload, dict):
        raise AppError("validation_error", "设置请求体须为对象", 422)
    saved = save_ai_config(ctx.db_path, payload)
    return JSONResponse(
        content={"data": saved, "revision": _rev(ctx.db_path)},
        headers={"ETag": f'"rev-{_rev(ctx.db_path)}"'},
    )


@router.post("/api/v2/settings/ai/models")
def list_ai_models(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    if payload is not None and not isinstance(payload, dict):
        raise AppError("validation_error", "请求体须为对象", 422)
    body = payload or {}
    current = load_ai_config(ctx.db_path)
    raw_base = body.get("base_url")
    base_url = raw_base.strip() if isinstance(raw_base, str) and raw_base.strip() else str(current.get("base_url") or "")
    allowed_hosts = list(current.get("allowed_hosts") or [])
    if isinstance(body.get("allowed_hosts"), list) and all(isinstance(h, str) for h in body["allowed_hosts"]):
        allowed_hosts = [h.strip().lower() for h in body["allowed_hosts"] if h.strip()]
    raw_key = body.get("api_key")
    api_key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else str(current.get("effective_api_key") or "")
    raw_model = body.get("model")
    model = raw_model.strip() if isinstance(raw_model, str) else str(current.get("model") or "")

    result = providers.fetch_openai_models(
        base_url,
        api_key,
        allowed_hosts,
        timeout_s=8.0,
    )
    data = {
        **result,
        "model": model,
        "count": len(result.get("models") or []),
        "external_tested": not is_loopback_url(base_url),
    }
    rev = _rev(ctx.db_path)
    return JSONResponse(
        content={"data": data, "revision": rev},
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.post("/api/v2/settings/ai/test")
def test_ai_connection(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
    gateway: AiGateway = Depends(get_ai_gateway_dep),
):
    body = payload if isinstance(payload, dict) else {}
    confirm_external = body.get("confirm_external") is True
    external = gateway.external_target()
    if external and not confirm_external:
        raise AppError(
            "external_consent_required",
            "测试外部模型会向外部服务发送测试请求，请显式传 confirm_external=true",
            403,
        )
    req = LlmRequest(
        purpose="ai_ping",
        prompt_version="ai_ping.v1",
        system_prompt="你是连通性测试助手，只返回 JSON 对象 {\"ok\": true}。",
        user_payload={"ping": "pong"},
        response_schema={"type": "object"},
        max_tokens=16,
        timeout_s=15.0,
        allow_external=True,
    )
    res = gateway.complete_structured(req)
    return JSONResponse(
        content={
            "data": {
                "ok": True,
                "model": res.model,
                "latency_ms": round(res.latency_ms, 3),
                "cache_hit": res.cache_hit,
                "external_tested": external,
                "reply": res.data,
            },
            "revision": _rev(ctx.db_path),
        },
        headers={"ETag": f'"rev-{_rev(ctx.db_path)}"'},
    )

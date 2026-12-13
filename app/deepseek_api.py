"""Local DeepSeek metadata, write-only API key updates and an opt-in account probe."""

from __future__ import annotations

import json
import time

import httpx
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.deepseek_config import LIMIT, MODELS, get_config, save_config
from app.domain.checks import BoardError, check, decode

MODELS_URL = "https://api.deepseek.com/models"


def _metadata(config):
    # Explicit projection only: the settings object itself must never be serialized.
    return {
        "enabled": config.enabled,
        "model": config.model,
        "has_key": bool(config.api_key),
        "source": config.source,
        "revision": config.revision,
        "models": [{"id": name, "label": label} for name, label in MODELS.items()],
    }


def _probe(*, transport=None):
    config = get_config()
    if not config.api_key:
        return {"ok": False, "message": "请先保存有效的密钥。"}
    # This GET contains no board data, conversations, cookies or generation request.
    headers = {"Authorization": "Bearer " + config.api_key, "Accept-Encoding": "identity"}
    try:
        deadline = time.monotonic() + 12
        with (
            httpx.Client(
                verify=True, trust_env=False, follow_redirects=False, timeout=6, transport=transport
            ) as client,
            client.stream("GET", MODELS_URL, headers=headers) as response,
        ):
            if response.status_code in (401, 403):
                return {"ok": False, "message": "认证未通过，请检查密钥和访问权限。"}
            if response.status_code == 429:
                return {"ok": False, "message": "访问过于频繁，请稍后再试。"}
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return {"ok": False, "message": "暂时无法获取模型列表，请稍后再试。"}
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > 65536 or time.monotonic() > deadline:
                    raise ValueError
                data.extend(chunk)
            models = json.loads(data)["data"]
            if not isinstance(models, list) or not any(
                isinstance(item, dict) and item.get("id") == config.model for item in models
            ):
                return {"ok": False, "message": "账号的模型列表中没有当前模型，请核对模型和权限。"}
    except Exception:  # noqa: BLE001 - Never relay authentication headers, response bodies or transport errors.
        return {"ok": False, "message": "无法验证连接，请检查网络后重试。"}
    return {"ok": True, "message": "连接正常，账号可见当前模型。未发送项目数据。"}


def register_deepseek(app, prefix, read_body):
    path = prefix + "/deepseek"

    def local_only(request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在运行看板的电脑上操作。", 403)
        check(not request.query_params, "$", "配置接口不接受查询参数")

    async def read(request):
        local_only(request)
        if int(request.headers["content-length"]) > LIMIT:
            raise BoardError("too_large", "配置请求过大。", 413)
        return decode(await read_body(request))

    @app.get(path)
    def status(request: Request):
        local_only(request)
        return _metadata(get_config())

    @app.post(path)
    async def save(request: Request):
        return _metadata(await run_in_threadpool(save_config, await read(request)))

    @app.post(path + "/test")
    async def probe(request: Request):
        body = await read(request)
        check(set(body) == {"confirm"} and body["confirm"] is True, "confirm", "请先确认测试连接")
        return await run_in_threadpool(_probe)

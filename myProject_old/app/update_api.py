"""Local-only software update endpoints. Never accept a URL, file list or path from the browser."""

from __future__ import annotations

import re

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app.domain.checks import BoardError, check, decode
from app.layout import ROOT
from update_core import UpdateEngine, UpdateError


def register_updates(app, prefix, read_body):
    # Keep the short-lived, server-owned update plan in the same instance across requests.
    engine = UpdateEngine(ROOT)
    path = prefix + "/updates"

    async def execute(request, action):
        # In addition to the common Host/Origin/CSRF guard, require a loopback peer.
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在运行看板的电脑上操作。", 403)
        check(not request.query_params, "$", "更新接口不接受查询参数")
        args = ()
        if action == "status":
            method = engine.status
        else:
            if int(request.headers["content-length"]) > 1024:
                raise BoardError("too_large", "更新请求过大。", 413)
            body = decode(await read_body(request))
            if action == "check":
                check(not body, "$", "检查更新时请使用空对象")
                method = engine.check
            else:
                check(set(body) == {"plan_id", "confirm"}, "$", "仅接受更新计划编号与确认标志")
                check(body["confirm"] is True, "confirm", "请先确认更新")
                plan_id = body["plan_id"]
                check(
                    isinstance(plan_id, str) and re.fullmatch(r"[0-9a-f]{48}", plan_id),
                    "plan_id",
                    "更新计划无效，请重新检查更新",
                )
                method, args = engine.install, (plan_id,)
        try:
            return await run_in_threadpool(method, *args)
        except UpdateError as exc:
            raise BoardError("update_rejected", str(exc), 409) from exc

    @app.get(path)
    async def update_status(request: Request):
        return await execute(request, "status")

    @app.post(path + "/check")
    async def update_check(request: Request):
        return await execute(request, "check")

    @app.post(path + "/install")
    async def update_install(request: Request):
        return await execute(request, "install")

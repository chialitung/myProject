"""Database environment (production / test) inspection and switching API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.errors import AppError
from app.platform.db import engine

router = APIRouter()


def _respond(payload: dict[str, Any], db_path, env_name: str) -> JSONResponse:
    with engine.connection(db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
    return JSONResponse(
        content={"data": payload, "revision": rev},
        status_code=200,
        headers={"ETag": f'"rev-{rev}"', "X-Board-Environment": env_name},
    )


@router.get("/api/v2/environment")
def get_environment(request: Request):
    app = request.app
    manager = getattr(app.state, "env_manager", None)
    if manager is None:
        active = str(app.state.ctx.db_path)
        payload = {
            "environment": "external",
            "label": "指定数据库",
            "switchable": False,
            "active_db": active,
            "production_db": active,
            "test_db": None,
            "test_db_exists": False,
        }
        return _respond(payload, app.state.ctx.db_path, "external")
    return _respond(manager.info(app), app.state.ctx.db_path, manager.environment)


@router.post("/api/v2/environment")
def post_environment(
    request: Request,
    body: dict[str, Any] = Body(...),
):
    app = request.app
    manager = getattr(app.state, "env_manager", None)
    if manager is None:
        raise AppError("environment_not_switchable", "当前实例由命令行指定数据库，不支持网页切换环境", 409)
    target = str(body.get("environment") or body.get("target") or "").strip()
    info = manager.switch(
        app,
        target,
        start_background=bool(getattr(app.state, "start_background", True)),
        enable_jobs=bool(getattr(app.state, "enable_jobs", True)),
    )
    return _respond(info, app.state.ctx.db_path, info["environment"])

"""Reminders v2 API routes (plans CRUD, deliveries, manual tick)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.reminders.application.delivery import preview_reminder, run_plan_now, tick_reminders
from app.modules.reminders.application.plans import (
    REMINDER_WARNING,
    create_plan,
    delete_plan,
    get_plan,
    get_workspace_revision,
    list_deliveries,
    list_plans,
    plan_public,
    reauthorize_plan,
    update_plan,
)
from app.platform.db import engine
from app.platform.security.idempotency import idempotency_key_dependency

router = APIRouter()


def _json(data, rev: int, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        status_code=status_code,
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.get("/api/v2/reminders/plans")
def get_plans(enabled: bool | None = None, ctx: AppContext = Depends(get_context)):
    items, rev = list_plans(ctx, enabled=enabled)
    return _json({"items": items, "warning": REMINDER_WARNING}, rev)


@router.post("/api/v2/reminders/plans")
def post_plan(
    body: dict = Body(...),
    key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    out, rev, replayed = create_plan(ctx, body, key)
    return JSONResponse(
        content=out,
        status_code=200 if replayed else 201,
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.patch("/api/v2/reminders/plans/{plan_id}")
def patch_plan(
    plan_id: str,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    item, rev = update_plan(ctx, plan_id, body, if_match)
    return _json(item, rev)


@router.post("/api/v2/reminders/plans/{plan_id}/delete")
def post_delete_plan(
    plan_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    item, rev = delete_plan(ctx, plan_id, if_match)
    return _json(item, rev)


@router.delete("/api/v2/reminders/plans/{plan_id}")
def delete_plan_route(
    plan_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    item, rev = delete_plan(ctx, plan_id, if_match)
    return _json(item, rev)


@router.post("/api/v2/reminders/plans/{plan_id}/reauthorize")
def post_reauthorize_plan(
    plan_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    item, rev = reauthorize_plan(ctx, plan_id, if_match)
    item = {**item, "reauthorized": True, "warning": item.get("warning") or REMINDER_WARNING}
    return _json(item, rev)


@router.post("/api/v2/reminders/preview")
def post_reminder_preview(
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    data, rev = preview_reminder(ctx, body)
    return _json(data, rev)


@router.post("/api/v2/reminders/plans/{plan_id}/preview")
def post_saved_reminder_preview(
    plan_id: str,
    body: dict | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    overrides = body if isinstance(body, dict) else {}
    with engine.connection(ctx.db_path, readonly=True) as conn:
        item = plan_public(get_plan(conn, plan_id))
    merged = {
        "name": overrides.get("name", item["name"]),
        "schedule": overrides.get("schedule", item["schedule"]),
        "scope": overrides.get("scope", item["scope"]),
        "template": overrides.get("template", item["template"]),
    }
    if overrides.get("date") or overrides.get("slot_date"):
        merged["date"] = overrides.get("date") or overrides.get("slot_date")
    data, rev = preview_reminder(ctx, merged)
    data["plan_id"] = plan_id
    return _json(data, rev)


@router.post("/api/v2/reminders/plans/{plan_id}/run-now")
def post_run_now_plan(
    plan_id: str,
    body: dict | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    payload = body if isinstance(body, dict) else {}
    if payload.get("confirm") is not True:
        raise AppError("validation_error", "立即运行须显式传 confirm=true", 422, {"field": "confirm"})
    send_now = payload.get("send_now", True) is not False
    result = run_plan_now(
        ctx,
        plan_id,
        send_now=send_now,
        business_date=payload.get("date") or payload.get("slot_date"),
    )
    return _json(result, get_workspace_revision(ctx))


@router.get("/api/v2/reminders/deliveries")
def get_deliveries(
    limit: int = 100,
    offset: int = 0,
    plan_id: str | None = None,
    status: str | None = None,
    ctx: AppContext = Depends(get_context),
):
    data, rev = list_deliveries(ctx, limit=limit, offset=offset, plan_id=plan_id, status=status or None)
    return _json(data, rev)


@router.post("/api/v2/reminders/tick")
def post_tick(
    body: dict | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = body if isinstance(body, dict) else {}
    send_now = body.get("send_now") is True
    result = tick_reminders(
        ctx,
        business_date=body.get("slot_date") or body.get("business_date"),
        force_time=body.get("time"),
        send_now=send_now,
    )
    return _json({**result, "send_now": send_now}, get_workspace_revision(ctx))

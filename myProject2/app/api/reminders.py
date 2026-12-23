"""Reminders v2 API routes (plans CRUD, deliveries, manual tick)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.modules.reminders.application.delivery import tick_reminders
from app.modules.reminders.application.plans import (
    REMINDER_WARNING,
    create_plan,
    delete_plan,
    get_workspace_revision,
    list_deliveries,
    list_plans,
    reauthorize_plan,
    update_plan,
)
from app.modules.reminders.integration import register_reminder_jobs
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


@router.get("/api/v2/reminders/deliveries")
def get_deliveries(
    limit: int = 50,
    offset: int = 0,
    plan_id: str | None = None,
    ctx: AppContext = Depends(get_context),
):
    data, rev = list_deliveries(ctx, limit=limit, offset=offset, plan_id=plan_id)
    return _json(data, rev)


@router.post("/api/v2/reminders/tick")
def post_tick(
    body: dict | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = body if isinstance(body, dict) else {}
    result = tick_reminders(
        ctx,
        business_date=body.get("slot_date") or body.get("business_date"),
        force_time=body.get("time"),
    )
    send_now = body.get("send_now") is True
    if send_now:
        register_reminder_jobs(ctx, start_scheduler=False)
        ctx.job_runner.run_until_idle(timeout=15.0)
    return _json({**result, "send_now": send_now}, get_workspace_revision(ctx))

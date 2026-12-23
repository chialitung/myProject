"""SMTP settings v2 API routes."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.modules.reminders.application.plans import get_smtp_settings, save_smtp_and_pause

router = APIRouter()


@router.get("/api/v2/settings/smtp")
def get_smtp(ctx: AppContext = Depends(get_context)):
    data, rev = get_smtp_settings(ctx)
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})


@router.put("/api/v2/settings/smtp")
def put_smtp(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    data, rev = save_smtp_and_pause(ctx, body, if_match)
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})

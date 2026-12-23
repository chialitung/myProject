"""Weekly report email delivery settings routes."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.modules.reports.application.service import (
    save_weekly_mail_config,
    weekly_mail_public,
)

router = APIRouter()


@router.get("/api/v2/settings/weekly-mail")
def get_weekly_mail(ctx: AppContext = Depends(get_context)):
    data = weekly_mail_public(ctx.db_path)
    return JSONResponse(
        content={"data": data, "revision": data["revision"]},
        headers={"ETag": f'"rev-{data["revision"]}"'},
    )


@router.put("/api/v2/settings/weekly-mail")
def put_weekly_mail(
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    data = save_weekly_mail_config(ctx.db_path, body)
    return JSONResponse(
        content={"data": data, "revision": data["revision"]},
        headers={"ETag": f'"rev-{data["revision"]}"'},
    )

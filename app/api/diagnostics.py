"""Read-only runtime diagnostics v2 API route."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.modules.reports.application.diagnostics import collect_diagnostics

router = APIRouter()


@router.get("/api/v2/diagnostics")
def get_diagnostics(ctx: AppContext = Depends(get_context)):
    data, rev = collect_diagnostics(ctx.db_path)
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})

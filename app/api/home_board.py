"""Home board read-model endpoint returning 1.0-shaped board view model."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.modules.views.application.home_board import home_board_data
from app.platform.db import engine

router = APIRouter()


@router.get("/api/v2/home-board")
def get_home_board(ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = home_board_data(conn)
        rev = engine.current_revision(conn)
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})

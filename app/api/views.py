"""Views v2 API: gantt, graph, search, saved views, dashboard, exports."""

from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import FileResponse, JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.views.application.exporter import export_to_file
from app.modules.views.application.saved_views import create_view, delete_view, update_view
from app.modules.views.queries import (
    dashboard_summary,
    gantt_data,
    graph_data,
    list_saved_views,
    neighborhood_data,
    search_data,
)
from app.platform.db import engine
from app.platform.sandbox import RUNTIME_DIR, ensure_writable
from app.platform.security.concurrency import verify_if_match
from app.platform.security.idempotency import (
    hash_request_body,
    idempotency_key_dependency,
    lookup,
)

router = APIRouter()


def _json(data, rev: int, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        status_code=status_code,
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.get("/api/v2/dashboard-summary")
def get_dashboard_summary(module_id: int | None = None, ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = dashboard_summary(conn, module_id)
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.get("/api/v2/views/dashboard-summary")
def get_dashboard_summary_alias(module_id: int | None = None, ctx: AppContext = Depends(get_context)):
    return get_dashboard_summary(module_id, ctx)


@router.get("/api/v2/gantt")
def get_gantt(
    start: str | None = None,
    end: str | None = None,
    module_id: int | None = None,
    status: str | None = None,
    ctx: AppContext = Depends(get_context),
):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = gantt_data(conn, start=start, end=end, module_id=module_id, status=status)
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.get("/api/v2/graph/neighborhood")
def get_graph_neighborhood(
    root: str,
    depth: int = 1,
    types: str | None = None,
    ctx: AppContext = Depends(get_context),
):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = neighborhood_data(conn, root=root, depth=depth, types=types)
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.get("/api/v2/graph")
def get_graph(
    module_id: int | None = None,
    limit: int = 600,
    ctx: AppContext = Depends(get_context),
):
    limit = max(1, min(limit, 2000))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = graph_data(conn, module_id=module_id, limit=limit)
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.get("/api/v2/search")
def get_search(q: str = "", limit: int = 20, ctx: AppContext = Depends(get_context)):
    limit = max(1, min(limit, 100))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = search_data(conn, q=q, limit=limit)
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.get("/api/v2/views")
def get_views(view_kind: str | None = None, ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        items = list_saved_views(conn, view_kind)
        rev = engine.current_revision(conn)
    return _json(items, rev)


@router.post("/api/v2/views", status_code=201)
def post_view(
    body: dict = Body(...),
    key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    req_hash = hash_request_body(body)
    cached = None
    out: dict = {}
    with ctx.uow() as uow:
        cached = lookup(uow.conn, key, req_hash)
        if cached is not None:
            uow.rollback()
        else:
            item = create_view(uow, body)
            out = {"data": item, "revision": 0}
            uow.save_idempotency(key, req_hash, out)
    if cached is not None:
        stored, rev = cached
        return JSONResponse(content=stored, status_code=201, headers={"ETag": f'"rev-{rev}"'})
    return JSONResponse(content=out, status_code=201, headers={"ETag": f'"rev-{out["revision"]}"'})


def _view_changes(body: dict) -> dict:
    if isinstance(body, dict) and isinstance(body.get("changes"), dict):
        return body["changes"]
    return body if isinstance(body, dict) else {}


@router.patch("/api/v2/views/{view_id}")
def patch_view(
    view_id: str,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        item = update_view(uow, view_id, _view_changes(body))
    rev = uow.revision
    return _json(item, rev)


@router.post("/api/v2/views/{view_id}/delete")
def post_delete_view(
    view_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        result = delete_view(uow, view_id)
    rev = uow.revision
    return _json(result, rev)


@router.delete("/api/v2/views/{view_id}")
def delete_view_http(
    view_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    return post_delete_view(view_id, if_match, ctx)


def _do_export(fmt: str, ctx: AppContext):
    result, rev = export_to_file(ctx.db_path, fmt)
    return _json(result, rev)


@router.post("/api/v2/exports/json")
def post_export_json(ctx: AppContext = Depends(get_context)):
    return _do_export("json", ctx)


@router.post("/api/v2/exports/xlsx")
def post_export_xlsx(ctx: AppContext = Depends(get_context)):
    return _do_export("xlsx", ctx)


@router.get("/api/v2/exports/download/{file_name}")
def get_export_download(file_name: str):
    if (
        not file_name
        or "/" in file_name
        or "\\" in file_name
        or ".." in file_name
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.(json|xlsx)", file_name)
    ):
        raise AppError("bad_request", "非法导出文件名", 400)
    candidate = ensure_writable(RUNTIME_DIR / "exports" / file_name, RUNTIME_DIR)
    if candidate.is_symlink() or not candidate.is_file():
        raise AppError("not_found", "导出文件不存在", 404)
    media = "application/json" if file_name.endswith(".json") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return FileResponse(str(candidate), media_type=media, filename=file_name)

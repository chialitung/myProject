"""Local library HTTP routes under /api/v2/library."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.library import file_ops, service
from app.modules.library import search as library_search
from app.platform.db import engine

router = APIRouter()


def _rev(db_path) -> int:
    with engine.connection(db_path, readonly=True) as conn:
        return int(engine.current_revision(conn))


def _json(data: Any, rev: int, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"data": data, "revision": rev},
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.get("/api/v2/library/materials")
def list_materials(
    q: str | None = None,
    category_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    module_id: int | None = None,
    stage_id: int | None = None,
    qa_enabled: bool | None = None,
    limit: int = 100,
    offset: int = 0,
    ctx: AppContext = Depends(get_context),
):
    data = service.list_materials(
        ctx.db_path,
        q=q,
        category_id=category_id,
        kind=kind,
        tag=tag,
        module_id=module_id,
        stage_id=stage_id,
        qa_enabled=qa_enabled,
        limit=limit,
        offset=offset,
    )
    return _json(data, _rev(ctx.db_path))


@router.post("/api/v2/library/materials")
def create_material(payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.create_material(
        ctx.db_path,
        payload.get("title"),
        category_id=payload.get("category_id"),
        kind=payload.get("kind", "other"),
        note=payload.get("note", ""),
        qa_enabled=payload.get("qa_enabled", False),
        version_policy=payload.get("version_policy", "all"),
        file_paths=payload.get("file_paths"),
    )
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.get("/api/v2/library/search")
def search_library(
    q: str = "",
    source: str = "all",
    limit: int = 30,
    ctx: AppContext = Depends(get_context),
):
    data = library_search.fuzzy_search_library(ctx, q or "", source=source, limit=limit)
    return _json(data, _rev(ctx.db_path))


@router.get("/api/v2/library/materials/{mid}")
def get_material(mid: int, ctx: AppContext = Depends(get_context)):
    data = service.get_material(ctx.db_path, mid)
    return _json(data, _rev(ctx.db_path))


@router.put("/api/v2/library/materials/{mid}")
def update_material(mid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.update_material(ctx.db_path, mid, payload)
    return _json(data, _rev(ctx.db_path))


@router.delete("/api/v2/library/materials/{mid}")
def delete_material(mid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_material(ctx.db_path, mid)
    return _json(data, _rev(ctx.db_path))


@router.post("/api/v2/library/materials/{mid}/versions")
def add_version(mid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.add_version(
        ctx.db_path,
        mid,
        payload.get("file_path"),
        version_label=payload.get("version_label"),
        version_seq=payload.get("version_seq"),
        version_date=payload.get("version_date"),
        tags=payload.get("tags"),
        note=payload.get("note"),
        is_final=payload.get("is_final"),
    )
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.post("/api/v2/library/materials/{mid}/scan")
def scan_folder(mid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    recursive = payload.get("recursive", False)
    if not isinstance(recursive, bool):
        raise field_error("recursive", "recursive 须为布尔值")
    data = service.scan_folder(ctx.db_path, mid, payload.get("folder_path"), recursive=recursive)
    return _json(data, _rev(ctx.db_path))


@router.put("/api/v2/library/versions/{vid}")
def update_version(vid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.update_version(ctx.db_path, vid, payload)
    return _json(data, _rev(ctx.db_path))


@router.delete("/api/v2/library/versions/{vid}")
def delete_version(vid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_version(ctx.db_path, vid)
    return _json(data, _rev(ctx.db_path))


@router.post("/api/v2/library/versions/{vid}/reveal")
def reveal_version(
    vid: int,
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload or {}
    action = body.get("action") or "reveal"
    if action not in ("reveal", "open"):
        raise field_error("action", "action 仅支持 reveal 或 open")
    path = service.get_version_file_path(ctx.db_path, vid)
    real = file_ops.assert_reveal_allowed(ctx.db_path, path)
    try:
        if action == "open":
            file_ops.open_file(str(real))
        else:
            file_ops.reveal_path(str(real))
    except OSError as exc:
        raise AppError("open_failed", f"打开失败: {exc}", 500) from None
    return _json({"ok": True, "action": action, "path": str(real)}, _rev(ctx.db_path))


@router.get("/api/v2/library/categories")
def list_categories(ctx: AppContext = Depends(get_context)):
    items = service.list_categories(ctx.db_path)
    return _json({"items": items}, _rev(ctx.db_path))


@router.post("/api/v2/library/categories")
def create_category(payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.create_category(
        ctx.db_path,
        payload.get("name"),
        parent_id=payload.get("parent_id"),
        sort_order=payload.get("sort_order", 0),
    )
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.put("/api/v2/library/categories/{cid}")
def update_category(cid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.update_category(ctx.db_path, cid, payload)
    return _json(data, _rev(ctx.db_path))


@router.delete("/api/v2/library/categories/{cid}")
def delete_category(cid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_category(ctx.db_path, cid)
    return _json(data, _rev(ctx.db_path))


@router.post("/api/v2/library/materials/{mid}/links")
def add_link(mid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.add_link(
        ctx.db_path,
        mid,
        payload.get("target_kind"),
        payload.get("target_id"),
        version_mode=payload.get("version_mode", "latest"),
        pinned_version_id=payload.get("pinned_version_id"),
    )
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.delete("/api/v2/library/links/{lid}")
def delete_link(lid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_link(ctx.db_path, lid)
    return _json(data, _rev(ctx.db_path))


@router.post("/api/v2/library/materials/{mid}/relations")
def add_relation(mid: int, payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.add_relation(
        ctx.db_path,
        mid,
        payload.get("dst_material_id"),
        payload.get("rel_type", "related"),
    )
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.delete("/api/v2/library/relations/{rid}")
def delete_relation(rid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_relation(ctx.db_path, rid)
    return _json(data, _rev(ctx.db_path))


@router.get("/api/v2/library/roots")
def list_roots(ctx: AppContext = Depends(get_context)):
    items = service.list_roots(ctx.db_path)
    return _json({"items": items}, _rev(ctx.db_path))


@router.post("/api/v2/library/roots")
def add_root(payload: dict[str, Any] = Body(...), ctx: AppContext = Depends(get_context)):
    data = service.add_root(ctx.db_path, payload.get("path"), payload.get("label", ""))
    return _json(data, _rev(ctx.db_path), status_code=201)


@router.delete("/api/v2/library/roots/{rid}")
def delete_root(rid: int, ctx: AppContext = Depends(get_context)):
    data = service.delete_root(ctx.db_path, rid)
    return _json(data, _rev(ctx.db_path))


@router.get("/api/v2/library/browse")
def browse(path: str = "", ext: str | None = None, ctx: AppContext = Depends(get_context)):
    data = service.browse_dir(path, ext_filter=ext)
    return _json(data, _rev(ctx.db_path))

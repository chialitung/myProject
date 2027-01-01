"""Workspace v2 API: bootstrap, modules, stages, stakeholders, reorder."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.capabilities import current_capabilities
from app.bootstrap.context import AppContext
from app.modules.workspace.application.bootstrap import bootstrap_data
from app.modules.workspace.application.handlers import (
    create_module,
    create_stage,
    create_stakeholder,
    delete_modules,
    delete_stages,
    delete_stakeholder,
    reorder_entities,
    update_module,
    update_stage,
    update_stakeholder,
)
from app.modules.workspace.queries import list_stages, list_stakeholders, module_tree
from app.platform.db import engine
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


def _changes(body: dict) -> dict:
    if isinstance(body, dict) and isinstance(body.get("changes"), dict):
        return body["changes"]
    return body if isinstance(body, dict) else {}


def _delete_acks(body: dict | None, kind: str, uid: int):
    body = body or {}
    if "acknowledgements" in body:
        return body.get("acknowledgements")
    if "name" in body:
        return [{"type": kind, "id": uid, "name": body.get("name")}]
    return None


@router.get("/api/v2/bootstrap")
def get_bootstrap(ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = bootstrap_data(conn)
        rev = engine.current_revision(conn)
    data["capabilities"] = current_capabilities(ctx.db_path)
    return _json(data, rev)


@router.get("/api/v2/modules")
def get_modules(ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        tree = module_tree(conn)
        rev = engine.current_revision(conn)
    return _json(tree, rev)


@router.post("/api/v2/modules", status_code=201)
def post_module(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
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
            item = create_module(uow, body)
            out = {"data": item, "revision": 0}
            uow.save_idempotency(key, req_hash, out)
    if cached is not None:
        stored, rev = cached
        return JSONResponse(content=stored, status_code=201, headers={"ETag": f'"rev-{rev}"'})
    return JSONResponse(content=out, status_code=201, headers={"ETag": f'"rev-{out["revision"]}"'})


@router.patch("/api/v2/modules/{module_id}")
def patch_module(
    module_id: int,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        item = update_module(uow, module_id, _changes(body))
    rev = uow.revision
    return _json(item, rev)


@router.post("/api/v2/modules/{module_id}/delete")
def post_delete_module(
    module_id: int,
    body: dict | None = Body(default=None),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        summary = delete_modules(uow, [module_id], _delete_acks(body, "module", module_id))
    rev = uow.revision
    return _json(summary, rev)


@router.get("/api/v2/stages")
def get_stages(module_id: int | None = None, ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        items = list_stages(conn, module_id)
        rev = engine.current_revision(conn)
    return _json(items, rev)


@router.post("/api/v2/stages", status_code=201)
def post_stage(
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
            item = create_stage(uow, body)
            out = {"data": item, "revision": 0}
            uow.save_idempotency(key, req_hash, out)
    if cached is not None:
        stored, rev = cached
        return JSONResponse(content=stored, status_code=201, headers={"ETag": f'"rev-{rev}"'})
    return JSONResponse(content=out, status_code=201, headers={"ETag": f'"rev-{out["revision"]}"'})


@router.patch("/api/v2/stages/{stage_id}")
def patch_stage(
    stage_id: int,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        item = update_stage(uow, stage_id, _changes(body))
    rev = uow.revision
    return _json(item, rev)


@router.post("/api/v2/stages/{stage_id}/delete")
def post_delete_stage(
    stage_id: int,
    body: dict | None = Body(default=None),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        summary = delete_stages(uow, [stage_id], _delete_acks(body, "stage", stage_id))
    rev = uow.revision
    return _json(summary, rev)


@router.post("/api/v2/reorder")
def post_reorder(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        kind = body.get("kind")
        ids = body.get("ids")
        parent_id = body.get("parent_id")
        reorder_entities(uow, kind, ids, parent_id)
    rev = uow.revision
    return _json({"kind": kind, "ids": ids, "parent_id": parent_id}, rev)


@router.get("/api/v2/stakeholders")
def get_stakeholders(ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        items = list_stakeholders(conn)
        rev = engine.current_revision(conn)
    return _json(items, rev)


@router.post("/api/v2/stakeholders", status_code=201)
def post_stakeholder(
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
            item = create_stakeholder(uow, body)
            out = {"data": item, "revision": 0}
            uow.save_idempotency(key, req_hash, out)
    if cached is not None:
        stored, rev = cached
        return JSONResponse(content=stored, status_code=201, headers={"ETag": f'"rev-{rev}"'})
    return JSONResponse(content=out, status_code=201, headers={"ETag": f'"rev-{out["revision"]}"'})


@router.patch("/api/v2/stakeholders/{stakeholder_id}")
def patch_stakeholder(
    stakeholder_id: int,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        item = update_stakeholder(uow, stakeholder_id, _changes(body))
    rev = uow.revision
    return _json(item, rev)


@router.post("/api/v2/stakeholders/{stakeholder_id}/delete")
def post_delete_stakeholder(
    stakeholder_id: int,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        delete_stakeholder(uow, stakeholder_id)
    rev = uow.revision
    return _json({"id": stakeholder_id, "deleted": True}, rev)


@router.delete("/api/v2/stakeholders/{stakeholder_id}")
def delete_stakeholder_http(
    stakeholder_id: int,
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    return post_delete_stakeholder(stakeholder_id, if_match, ctx)

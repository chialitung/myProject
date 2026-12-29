"""REST routes for records, links and local precheck (mounted under /api/v2 paths)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from app.api.deps import (
    get_context,
    idempotency_key_dependency,
    if_match_dependency,
    verify_if_match,
)
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.records.application.handlers import (
    create_link,
    create_record,
    delete_link,
    update_record,
)
from app.modules.records.application.precheck_local import local_precheck
from app.modules.records.queries import get_record_detail, query_records
from app.platform.db import engine
from app.platform.security.idempotency import hash_request_body, lookup

router = APIRouter()

_RECORD_KINDS = ("task", "risk", "agenda")


def _etag(rev: int) -> dict[str, str]:
    return {"ETag": f'"rev-{rev}"'}


def _json_body(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise field_error("$", "请求体须为 JSON 对象", http_status=400)
    return payload


def _list_params(request: Request) -> dict:
    params: dict = {}
    for key in request.query_params.keys():
        values = request.query_params.getlist(key)
        params[key] = values if len(values) > 1 and key in ("kind", "status", "agenda_type") else values[-1]
    return params


@router.get("/api/v2/records")
def list_records_route(request: Request, ctx: AppContext = Depends(get_context)):
    params = _list_params(request)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        result = query_records(conn, params)
        rev = engine.current_revision(conn)
    return JSONResponse(content={"data": result, "revision": rev}, headers=_etag(rev))


@router.get("/api/v2/records/{kind}/{record_id}")
def get_record_route(kind: str, record_id: int, ctx: AppContext = Depends(get_context)):
    if kind not in _RECORD_KINDS:
        raise AppError("not_found", "记录类型不存在", 404)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        detail = get_record_detail(conn, kind, record_id)
        rev = engine.current_revision(conn)
    if detail is None:
        raise AppError("not_found", "记录不存在", 404)
    return JSONResponse(content={"data": detail, "revision": rev}, headers=_etag(rev))


@router.post("/api/v2/records", status_code=201)
def create_record_route(
    ctx: AppContext = Depends(get_context),
    idem_key: str = Depends(idempotency_key_dependency),
    payload: dict = Body(...),
):
    _json_body(payload)
    kind = payload.get("kind")
    if kind not in _RECORD_KINDS:
        raise field_error("kind", "记录类型须为 task、risk 或 agenda")
    data = payload.get("data")
    if data is None:
        data = {k: v for k, v in payload.items() if k not in ("kind", "acknowledgements")}
    elif not isinstance(data, dict):
        raise field_error("data", "data 须为对象")
    acknowledgements = payload.get("acknowledgements")
    req_hash = hash_request_body(payload)

    cached_out = None
    item = None
    with ctx.uow() as uow:
        cached = lookup(uow.conn, idem_key, req_hash)
        if cached is not None:
            cached_out = cached
        else:
            item = create_record(uow, kind, data, acknowledgements)
            uow.save_idempotency(idem_key, req_hash, {"data": item, "revision": 0})
    rev = uow.revision

    if cached_out is not None:
        payload_json, cached_rev = cached_out
        return JSONResponse(
            content=payload_json, status_code=201, headers=_etag(int(cached_rev))
        )
    return JSONResponse(
        content={"data": item, "revision": rev},
        status_code=201,
        headers=_etag(rev),
    )


@router.patch("/api/v2/records/{kind}/{record_id}")
def patch_record_route(
    kind: str,
    record_id: int,
    ctx: AppContext = Depends(get_context),
    if_match: int = Depends(if_match_dependency),
    payload: dict = Body(...),
):
    _json_body(payload)
    if kind not in _RECORD_KINDS:
        raise AppError("not_found", "记录类型不存在", 404)
    changes = payload.get("changes")
    if changes is None:
        changes = {}
    if not isinstance(changes, dict):
        raise field_error("changes", "changes 须为对象")
    with ctx.uow() as uow:
        verify_if_match(if_match, engine.current_revision(uow.conn))
        result = update_record(
            uow,
            kind,
            record_id,
            changes,
            progress_add=payload.get("progress_add"),
            progress_update=payload.get("progress_update"),
            acknowledgements=payload.get("acknowledgements"),
        )
    rev = uow.revision
    return JSONResponse(content={"data": result, "revision": rev}, headers=_etag(rev))


@router.post("/api/v2/links")
def create_link_route(
    ctx: AppContext = Depends(get_context),
    if_match: int = Depends(if_match_dependency),
    payload: dict = Body(...),
):
    _json_body(payload)
    with ctx.uow() as uow:
        verify_if_match(if_match, engine.current_revision(uow.conn))
        link = create_link(uow, payload)
    rev = uow.revision
    return JSONResponse(content={"data": link, "revision": rev}, headers=_etag(rev))


@router.post("/api/v2/links/delete")
def delete_link_route(
    ctx: AppContext = Depends(get_context),
    if_match: int = Depends(if_match_dependency),
    payload: dict = Body(...),
):
    _json_body(payload)
    with ctx.uow() as uow:
        verify_if_match(if_match, engine.current_revision(uow.conn))
        delete_link(uow, payload)
    rev = uow.revision
    return JSONResponse(content={"data": {"deleted": True}, "revision": rev}, headers=_etag(rev))


@router.post("/api/v2/precheck/local")
def precheck_local_route(
    ctx: AppContext = Depends(get_context),
    payload: dict = Body(...),
):
    _json_body(payload)
    kind = payload.get("kind")
    if kind not in _RECORD_KINDS:
        raise field_error("kind", "记录类型须为 task、risk 或 agenda")
    candidate = payload.get("candidate")
    if not isinstance(candidate, dict):
        raise field_error("candidate", "candidate 须为对象")
    exclude_id = payload.get("exclude_id")
    if exclude_id is not None and (type(exclude_id) is not int or exclude_id <= 0):
        raise field_error("exclude_id", "exclude_id 须为正整数")
    result = local_precheck(ctx.db_path, kind, candidate, exclude_id)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = engine.current_revision(conn)
    return JSONResponse(content={"data": result, "revision": rev}, headers=_etag(rev))

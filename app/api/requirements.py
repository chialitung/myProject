"""Requirements pool v2 API."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.requirements.application.service import delete_requirement, save_requirement
from app.modules.requirements.queries import get_requirement, list_requirement_links, list_requirements
from app.platform.db import engine
from app.platform.security.concurrency import verify_if_match

router = APIRouter()


def _json(data, rev: int) -> JSONResponse:
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})


def _save_body(body: dict) -> tuple[dict, list, bool]:
    if not isinstance(body, dict):
        raise field_error("$", "请求体须为对象")
    item = body.get("item")
    if not isinstance(item, dict):
        raise field_error("item", "缺少需求对象 item")
    links = body.get("links", [])
    if not isinstance(links, list):
        raise field_error("links", "links 须为数组")
    create = body.get("create", True)
    if type(create) is not bool:
        raise field_error("create", "create 须为布尔值")
    return item, links, create


@router.get("/api/v2/requirements")
def get_requirements(
    module_id: int | None = None,
    status: str | None = None,
    ctx: AppContext = Depends(get_context),
):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        data = {
            "items": list_requirements(conn, module_id=module_id, status=status),
            "links": list_requirement_links(conn),
        }
        rev = engine.current_revision(conn)
    return _json(data, rev)


@router.post("/api/v2/requirements/save")
def post_requirement_save(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    item, links, create = _save_body(body)
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        saved = save_requirement(uow, item, links, create)
        all_links = list_requirement_links(uow.conn)
    rev = uow.revision
    return _json({"item": saved, "links": all_links}, rev)


@router.post("/api/v2/requirements/delete")
def post_requirement_delete(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    req_id = body.get("id") if isinstance(body, dict) else None
    if not isinstance(req_id, str) or not req_id:
        raise field_error("id", "缺少需求编号")
    with ctx.uow() as uow:
        verify_if_match(if_match, uow.revision)
        result = delete_requirement(uow, req_id)
    rev = uow.revision
    return _json(result, rev)


@router.post("/api/v2/requirements")
def post_requirement(
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    return post_requirement_save(body, if_match, ctx)


@router.get("/api/v2/requirements/{req_id}")
def get_requirement_detail(req_id: str, ctx: AppContext = Depends(get_context)):
    with engine.connection(ctx.db_path, readonly=True) as conn:
        item = get_requirement(conn, req_id)
        if item is None:
            raise AppError("not_found", "需求不存在", 404)
        rev = engine.current_revision(conn)
    return _json(item, rev)

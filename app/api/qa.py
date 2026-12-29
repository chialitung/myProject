"""Local knowledge QA HTTP routes under /api/v2/qa."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.modules.knowledge.file_indexer import sync_qa_index
from app.modules.knowledge.project_graph import knowledge
from app.modules.knowledge.qa_service import (
    VALID_ORIGIN_TYPES,
    ask_qa_events,
    build_qa_status,
    get_qa_scope,
    update_qa_scope,
)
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


@router.get("/api/v2/qa/scope")
def qa_scope_get(ctx: AppContext = Depends(get_context)):
    return _json(get_qa_scope(ctx), _rev(ctx.db_path))


@router.put("/api/v2/qa/scope")
def qa_scope_put(
    payload: dict[str, Any] = Body(...),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    entity_flags = body.get("entity_flags")
    if entity_flags is not None and not isinstance(entity_flags, dict):
        raise field_error("entity_flags", "entity_flags 须为对象")
    material_ids = body.get("material_ids")
    if material_ids is not None and (
        not isinstance(material_ids, list) or any(type(m) is not int for m in material_ids)
    ):
        raise field_error("material_ids", "material_ids 须为整数数组")
    material_enabled = body.get("material_enabled")
    if material_enabled is not None and not isinstance(material_enabled, bool):
        raise field_error("material_enabled", "material_enabled 须为布尔值")
    version_policy = body.get("version_policy")
    if version_policy is not None and version_policy not in ("all", "final"):
        raise field_error("version_policy", "version_policy 仅支持 all 或 final")
    scope_dict, job_id = update_qa_scope(
        ctx,
        entity_flags=entity_flags,
        material_ids=material_ids,
        material_enabled=material_enabled,
        version_policy=version_policy,
    )
    if job_id:
        scope_dict["job_id"] = job_id
    return _json(scope_dict, _rev(ctx.db_path))


@router.post("/api/v2/qa/index/sync")
def qa_index_sync(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    full = bool(body.get("full", False))
    wait = bool(body.get("wait", False))
    if wait:
        result = sync_qa_index(ctx, full=full)
        return _json({"mode": "sync", "result": result}, _rev(ctx.db_path))
    job_id = ctx.job_queue.enqueue("knowledge.qa_sync", {"full": full})
    return _json({"mode": "async", "job_id": job_id, "status": "queued"}, _rev(ctx.db_path))


@router.get("/api/v2/qa/index/status")
def qa_index_status(ctx: AppContext = Depends(get_context)):
    return _json(build_qa_status(ctx), _rev(ctx.db_path))


@router.get("/api/v2/qa/knowledge")
def qa_knowledge(ref: str, mode: str = "object", depth: int = 1, limit: int = 50,
                 as_of: str | None = None, ctx: AppContext = Depends(get_context)):
    result = knowledge(ctx.db_path, ref, mode, depth=depth, limit=limit, as_of=as_of)
    return _json(result, result["revision"])


@router.post("/api/v2/qa/ask")
def qa_ask(
    payload: dict[str, Any] = Body(...),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    question = body.get("question")
    if not isinstance(question, str) or not question.strip():
        raise field_error("question", "question 不能为空")
    if len(question) > 2000:
        raise field_error("question", "question 不能超过 2000 字")
    context = body.get("context")
    if context is not None and not isinstance(context, dict):
        raise field_error("context", "context 须为对象")
    include_types = body.get("include_types")
    if include_types is not None:
        if not isinstance(include_types, list) or any(
            not isinstance(t, str) or t not in VALID_ORIGIN_TYPES for t in include_types
        ):
            raise field_error("include_types", f"include_types 仅支持 {list(VALID_ORIGIN_TYPES)}")

    def stream():
        for ev in ask_qa_events(ctx, question.strip(), context=context, include_types=include_types):
            yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

"""Knowledge base HTTP routes under /api/v2."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.knowledge.service import (
    add_document,
    build_full_index,
    build_knowledge_status,
    cleanup_stale_generations,
    clear_vector_store,
    delete_document,
    get_meta,
    is_semantic_user_enabled,
    list_documents,
    prune_orphan_vectors,
    run_incremental_once,
    search_knowledge,
    set_meta,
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


@router.get("/api/v2/knowledge/documents")
def knowledge_documents(
    include_sources: bool = False,
    ctx: AppContext = Depends(get_context),
):
    items = list_documents(ctx, include_record_sources=include_sources)
    return _json({"items": items, "total": len(items)}, _rev(ctx.db_path))


@router.post("/api/v2/knowledge/documents")
def create_knowledge_document(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
):
    title = payload.get("title") if isinstance(payload, dict) else None
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(title, str) or not title.strip():
        raise field_error("title", "文档标题不能为空")
    if not isinstance(text, str) or not text.strip():
        raise field_error("text", "文档正文不能为空")
    source_type = str(payload.get("source_type") or "document")
    source_ref = str(payload.get("source_ref") or "")
    res = add_document(ctx, title.strip(), text, source_type, source_ref)
    return _json(res, int(res["revision"]), status_code=201)


@router.post("/api/v2/knowledge/documents/{doc_id}/delete")
def delete_knowledge_document_post(doc_id: str, ctx: AppContext = Depends(get_context)):
    res = delete_document(ctx, doc_id)
    return _json(res, _rev(ctx.db_path))


@router.delete("/api/v2/knowledge/documents/{doc_id}")
def delete_knowledge_document_del(doc_id: str, ctx: AppContext = Depends(get_context)):
    res = delete_document(ctx, doc_id)
    return _json(res, _rev(ctx.db_path))


@router.post("/api/v2/knowledge/reindex")
def knowledge_reindex(
    payload: dict[str, Any] | None = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    body = payload if isinstance(payload, dict) else {}
    mode = body.get("mode", "full")
    with engine.connection(ctx.db_path, readonly=True) as conn:
        index_paused = (get_meta(conn, "index_paused", "0") or "0") == "1"
        index_enabled = (get_meta(conn, "index_enabled", "1") or "1") != "0"
    if index_paused:
        raise AppError("index_paused", "索引构建已暂停，请先恢复索引后再重建", 409)
    if not index_enabled:
        raise AppError("index_disabled", "知识索引已停用，请先启用索引后再重建", 409)
    if mode == "async":
        job_id = ctx.job_queue.enqueue("knowledge.reindex", {"encode_vectors": True})
        return _json({"job_id": job_id, "status": "queued"}, _rev(ctx.db_path))
    incr_n = run_incremental_once(ctx)
    if mode == "incremental":
        with engine.connection(ctx.db_path, readonly=True) as conn:
            gen = int(get_meta(conn, "active_generation", "1") or 1)
        return _json({"mode": "incremental", "processed_events": incr_n, "generation": gen}, _rev(ctx.db_path))
    info = build_full_index(ctx, chunk_chars=int(body.get("chunk_chars") or 800))
    info["mode"] = "full"
    info["processed_events"] = incr_n
    return _json(info, _rev(ctx.db_path))


@router.get("/api/v2/knowledge/status")
def knowledge_status(ctx: AppContext = Depends(get_context)):
    data, rev = build_knowledge_status(ctx)
    return _json(data, rev)


@router.post("/api/v2/knowledge/control")
def knowledge_control(
    payload: dict[str, Any] = Body(...),
    ctx: AppContext = Depends(get_context),
):
    action = payload.get("action") if isinstance(payload, dict) else None
    db_path = ctx.db_path
    extra: dict[str, Any] = {}
    if action == "pause":
        set_meta(db_path, "index_paused", "1")
    elif action == "resume":
        set_meta(db_path, "index_paused", "0")
        extra["processed_events"] = run_incremental_once(ctx)
    elif action == "enable_index":
        set_meta(db_path, "index_enabled", "1")
        set_meta(db_path, "index_paused", "0")
    elif action == "disable_index":
        set_meta(db_path, "index_enabled", "0")
    elif action == "clear_index":
        set_meta(db_path, "index_enabled", "1")
        set_meta(db_path, "index_paused", "0")
        cleanup_stale_generations(db_path)
        clear_vector_store(db_path)
        info = build_full_index(ctx, encode_vectors=is_semantic_user_enabled(db_path))
        prune_orphan_vectors(db_path)
        extra["rebuilt"] = True
        extra["generation"] = info.get("generation")
    elif action == "enable_vector":
        set_meta(db_path, "semantic_user_enabled", "1")
    elif action == "disable_vector":
        set_meta(db_path, "semantic_user_enabled", "0")
    else:
        raise field_error("action", "action 仅支持 pause/resume/enable_index/disable_index/clear_index/enable_vector/disable_vector")

    data, rev = build_knowledge_status(ctx)
    data.update(extra)
    return _json(data, rev)


@router.post("/api/v2/knowledge/search")
def knowledge_search(
    payload: dict[str, Any],
    ctx: AppContext = Depends(get_context),
):
    q = payload.get("query") if isinstance(payload, dict) else None
    if not isinstance(q, str) or not q.strip():
        raise field_error("query", "检索词 query 不能为空")
    limit = payload.get("limit", 10)
    try:
        limit_int = int(limit)
    except (TypeError, ValueError):
        raise field_error("limit", "limit 须为整数") from None
    mode = str(payload.get("mode") or "hybrid")
    if mode not in ("hybrid", "keyword"):
        raise AppError("validation_error", "mode 仅支持 hybrid 或 keyword", 422)
    res = search_knowledge(ctx, q.strip(), limit=limit_int, mode=mode)
    return _json(res, _rev(ctx.db_path))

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
    delete_document,
    get_meta,
    get_vector_client,
    list_documents,
    run_incremental_once,
    search_knowledge,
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
    vclient = get_vector_client(ctx)
    vstatus = vclient.status()
    with engine.connection(ctx.db_path, readonly=True) as conn:
        active_gen = int(get_meta(conn, "active_generation", "1") or 1)
        b_raw = get_meta(conn, "building_generation", "") or ""
        building_gen = int(b_raw) if str(b_raw).isdigit() and int(b_raw) else None
        doc_count = int(conn.execute("SELECT COUNT(*) FROM knowledge_docs").fetchone()[0])
        chunk_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM knowledge_chunks WHERE generation = ?", (active_gen,)
            ).fetchone()[0]
        )
        outbox_cursor = int(get_meta(conn, "outbox_cursor", "0") or 0)
        rev = int(engine.current_revision(conn))
    state = vstatus.get("state")
    if state == "not_installed":
        degradation = "向量语义模型未安装，当前使用本地关键词检索（BM25）"
        semantic_enabled = False
    elif state == "circuit_open":
        degradation = "向量服务熔断中，当前回退关键词检索（BM25）"
        semantic_enabled = False
    else:
        degradation = None if state == "ready" else "向量 worker 尚未启动，首次语义检索时将尝试连接"
        semantic_enabled = state not in ("not_installed", "circuit_open")
    return _json(
        {
            "active_generation": active_gen,
            "building_generation": building_gen,
            "doc_count": doc_count,
            "chunk_count": chunk_count,
            "outbox_cursor": outbox_cursor,
            "vector": vstatus,
            "vector_status": state,
            "model_status": vstatus.get("model") or ("not_installed" if state == "not_installed" else "unknown"),
            "model_name": vstatus.get("model"),
            "semantic_enabled": semantic_enabled,
            "mode": "hybrid" if state == "ready" else "keyword",
            "degradation_reason": degradation,
        },
        rev,
    )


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

"""Knowledge status, document listing and ranked keyword/hybrid retrieval."""

from __future__ import annotations

import array
import math
import re
import sqlite3
from typing import Any

from app.modules.knowledge.index_store import (
    get_meta,
    get_vector_client,
    try_encode_chunks,
    vectors_conn,
)
from app.platform.db import engine


def build_knowledge_status(ctx: Any) -> tuple[dict[str, Any], int]:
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
        index_enabled = (get_meta(conn, "index_enabled", "1") or "1") != "0"
        index_paused = (get_meta(conn, "index_paused", "0") or "0") == "1"
        semantic_user = (get_meta(conn, "semantic_user_enabled", "1") or "1") != "0"
        rev = int(engine.current_revision(conn))
    vclient = get_vector_client(ctx)
    vstatus = vclient.status()
    state = vstatus.get("state")
    if not semantic_user:
        degradation = "语义检索已停用，当前使用关键词检索（BM25）"
        semantic_enabled = False
    elif state == "not_installed":
        degradation = "向量语义模型未安装，当前使用本地关键词检索（BM25）"
        semantic_enabled = False
    elif state == "circuit_open":
        degradation = "向量服务熔断中，当前回退关键词检索（BM25）"
        semantic_enabled = False
    else:
        degradation = None if state == "ready" else "向量 worker 尚未启动，首次语义检索时将尝试连接"
        semantic_enabled = state not in ("not_installed", "circuit_open")
    return (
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
            "mode": "hybrid" if (semantic_user and state == "ready") else "keyword",
            "degradation_reason": degradation,
            "index_enabled": index_enabled,
            "index_paused": index_paused,
            "semantic_user_enabled": semantic_user,
        },
        rev,
    )


def _make_snippet(text: str, query: str, radius: int = 80) -> str:
    if not text:
        return ""
    pos = -1
    term = query.strip().split()[0] if query.strip() else ""
    if term:
        pos = text.find(term)
    if pos < 0 and len(term) >= 2:
        pos = text.find(term[: max(2, len(term) // 2)])
    center = pos if pos >= 0 else 0
    start = max(0, center - radius)
    end = min(len(text), center + len(term) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"


def list_documents(ctx: Any, *, include_record_sources: bool = True) -> list[dict[str, Any]]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT d.id, d.title, d.source_type, d.source_ref, d.sha256, d.byte_size, d.created_at, "
            "(SELECT COUNT(*) FROM knowledge_chunks c WHERE c.doc_id = d.id) AS chunk_count "
            "FROM knowledge_docs d ORDER BY d.created_at DESC, d.id ASC"
        ).fetchall()
    out = []
    for r in rows:
        if not include_record_sources and r["source_type"] in ("record", "module"):
            continue
        out.append({
            "id": r["id"],
            "title": r["title"],
            "source_type": r["source_type"],
            "source_ref": r["source_ref"],
            "sha256": r["sha256"],
            "byte_size": r["byte_size"],
            "created_at": r["created_at"],
            "chunk_count": int(r["chunk_count"] or 0),
        })
    return out


def _cosine(a: list[float] | array.array, b: list[float] | array.array) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += float(x) * float(y)
        na += float(x) * float(x)
        nb += float(y) * float(y)
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / math.sqrt(na * nb)


def _bm25_top30(conn: sqlite3.Connection, active_gen: int, query: str) -> tuple[list[str], dict[str, float]]:
    q = query.strip()
    chunk_ids: list[str] = []
    bm25_scores: dict[str, float] = {}

    if len(q) >= 3:
        expr = '"' + q.replace('"', '""') + '"'
        try:
            rows = conn.execute(
                "SELECT chunk_id, bm25(knowledge_fts) FROM knowledge_fts "
                "WHERE knowledge_fts MATCH ? ORDER BY bm25(knowledge_fts) LIMIT 120",
                (expr,),
            ).fetchall()
            active_ids = {
                r[0]
                for r in conn.execute(
                    "SELECT id FROM knowledge_chunks WHERE generation = ?", (active_gen,)
                ).fetchall()
            }
            for cid, score in rows:
                if cid in active_ids and cid not in bm25_scores:
                    bm25_scores[cid] = float(score)
                    chunk_ids.append(cid)
                if len(chunk_ids) >= 30:
                    break
        except sqlite3.OperationalError:
            pass

        if len(chunk_ids) < 30:
            grams = []
            for i in range(0, max(1, len(q) - 2)):
                g = q[i : i + 3]
                if len(g) == 3 and g not in grams and " " not in g:
                    grams.append(g)
                if len(grams) >= 10:
                    break
            if grams:
                or_expr = " OR ".join('"' + g.replace('"', '""') + '"' for g in grams)
                try:
                    orows = conn.execute(
                        "SELECT chunk_id, bm25(knowledge_fts) FROM knowledge_fts "
                        "WHERE knowledge_fts MATCH ? ORDER BY bm25(knowledge_fts) LIMIT 60",
                        (or_expr,),
                    ).fetchall()
                    active_ids = {
                        r[0]
                        for r in conn.execute(
                            "SELECT id FROM knowledge_chunks WHERE generation = ?", (active_gen,)
                        ).fetchall()
                    }
                    for cid, score in orows:
                        if cid in active_ids and cid not in bm25_scores:
                            bm25_scores[cid] = float(score)
                            chunk_ids.append(cid)
                        if len(chunk_ids) >= 30:
                            break
                except sqlite3.OperationalError:
                    pass

    # LIKE supplement / short-token fallback (also catches non-phrase OR partial matches)
    like_params: list[Any] = [active_gen]
    terms = [t for t in re.split(r"\s+", q) if t]
    like_conds = []
    for t in terms[:4]:
        esc = t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_conds.append("text LIKE ? ESCAPE '\\'")
        like_params.append(f"%{esc}%")
    if like_conds and len(chunk_ids) < 30:
        sql = f"SELECT id FROM knowledge_chunks WHERE generation = ? AND ({' OR '.join(like_conds)}) LIMIT 60"
        try:
            lrows = conn.execute(sql, like_params).fetchall()
            for (cid,) in lrows:
                if cid not in bm25_scores:
                    bm25_scores[cid] = -0.1
                    chunk_ids.append(cid)
                if len(chunk_ids) >= 30:
                    break
        except sqlite3.OperationalError:
            pass
    return chunk_ids[:30], bm25_scores


def search_knowledge(
    ctx: Any,
    query: str,
    *,
    limit: int = 10,
    mode: str = "hybrid",
) -> dict[str, Any]:
    limit = max(1, min(50, int(limit)))
    mode = mode if mode in ("hybrid", "keyword") else "hybrid"
    q = str(query or "").strip()
    if not q:
        return {"hits": [], "mode_used": mode, "degradation_reason": None, "query": q}

    with engine.connection(ctx.db_path, readonly=True) as conn:
        active_gen = int(get_meta(conn, "active_generation", "1") or 1)
        semantic_user = (get_meta(conn, "semantic_user_enabled", "1") or "1") != "0"
        bm_ids, _bm_scores = _bm25_top30(conn, active_gen, q)

    degradation_reason: str | None = None
    vec_ids: list[str] = []
    mode_used = "keyword"

    if mode == "hybrid" and not semantic_user:
        degradation_reason = "语义检索已停用，当前使用关键词检索（BM25）"
    elif mode == "hybrid":
        vclient = get_vector_client(ctx)
        vstatus = vclient.status()
        if vstatus.get("state") == "not_installed" or not vstatus.get("configured"):
            degradation_reason = "向量语义模型未安装（未配置向量解释器），当前使用关键词检索"
        elif vstatus.get("state") == "circuit_open":
            degradation_reason = "向量服务连续失败熔断中，已回退关键词检索"
        else:
            try:
                q_vecs = vclient.embed([q], timeout=getattr(vclient, "embed_timeout", 3.0))
                qvec = q_vecs[0]
            except Exception as exc:
                degradation_reason = f"向量服务暂不可用，已回退关键词检索（{type(exc).__name__}）"
            else:
                # Ensure active generation has vectors encoded for existing chunks
                with engine.connection(ctx.db_path, readonly=True) as conn:
                    active_chunks = [
                        {"id": r["id"], "text": r["text"], "sha256": r["sha256"]}
                        for r in conn.execute(
                            "SELECT id, text, sha256 FROM knowledge_chunks WHERE generation = ? LIMIT 1000",
                            (active_gen,),
                        ).fetchall()
                    ]
                try_encode_chunks(ctx, active_chunks, vclient)

                active_ids_set = {c["id"] for c in active_chunks}
                vconn = vectors_conn(ctx.db_path)
                try:
                    vrows = vconn.execute("SELECT chunk_id, dim, vector FROM chunk_vectors").fetchall()
                finally:
                    vconn.close()
                scored: list[tuple[float, str]] = []
                for cid, dim, blob in vrows:
                    if cid not in active_ids_set or int(dim) != len(qvec):
                        continue
                    arr = array.array("f")
                    arr.frombytes(blob)
                    cos = _cosine(qvec, arr)
                    scored.append((cos, cid))
                scored.sort(key=lambda p: (-p[0], p[1]))
                vec_ids = [cid for _s, cid in scored[:30]]
                if vec_ids:
                    mode_used = "hybrid"
                    degradation_reason = None
                elif degradation_reason is None:
                    degradation_reason = "向量索引暂无向量数据，当前使用关键词检索"

    rrf_scores: dict[str, float] = {}
    for rank, cid in enumerate(bm_ids, start=1):
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
    if mode_used == "hybrid":
        for rank, cid in enumerate(vec_ids, start=1):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)

    ordered_ids = sorted(rrf_scores.keys(), key=lambda cid: (-rrf_scores[cid], cid))[:limit]

    hits: list[dict[str, Any]] = []
    if ordered_ids:
        marks = ",".join("?" for _ in ordered_ids)
        with engine.connection(ctx.db_path, readonly=True) as conn:
            rows = conn.execute(
                f"SELECT c.id, c.doc_id, c.text, c.seq, c.generation, d.title, d.source_ref, d.source_type "
                f"FROM knowledge_chunks c JOIN knowledge_docs d ON d.id = c.doc_id "
                f"WHERE c.id IN ({marks})",
                ordered_ids,
            ).fetchall()
        by_id = {r["id"]: r for r in rows}
        for cid in ordered_ids:
            r = by_id.get(cid)
            if r is None:
                continue
            hits.append({
                "chunk_id": cid,
                "doc_id": r["doc_id"],
                "title": r["title"],
                "text": r["text"],
                "snippet": _make_snippet(r["text"], q, 80),
                "score": round(rrf_scores.get(cid, 0.0), 6),
                "source_ref": r["source_ref"],
                "source_type": r["source_type"],
                "seq": r["seq"],
            })

    return {
        "hits": hits,
        "mode_used": mode_used,
        "degradation_reason": degradation_reason,
        "query": q,
        "generation": active_gen,
        "bm25_count": len(bm_ids),
        "vector_count": len(vec_ids) if mode_used == "hybrid" else 0,
    }

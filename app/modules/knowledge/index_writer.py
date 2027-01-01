"""Document, FTS and vector writes shared by file and entity synchronisation."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.modules.knowledge import index_store
from app.platform.db import engine


def delete_vectors_for_chunks(db_path: str | Path, chunk_ids: list[str]) -> None:
    if not chunk_ids:
        return
    vpath = index_store.vectors_db_path(db_path)
    if not vpath.is_file():
        return
    vconn = sqlite3.connect(str(vpath), timeout=10.0)
    try:
        for i in range(0, len(chunk_ids), 500):
            batch = chunk_ids[i : i + 500]
            marks = ",".join("?" for _ in batch)
            vconn.execute(f"DELETE FROM chunk_vectors WHERE chunk_id IN ({marks})", batch)
        vconn.commit()
    finally:
        vconn.close()


def delete_docs_by_ids(db_path: str | Path, doc_ids: list[str]) -> int:
    ids = sorted({str(d) for d in doc_ids if d})
    if not ids:
        return 0
    conn = engine.connect(db_path)
    removed_chunks: list[str] = []
    removed_docs = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        for i in range(0, len(ids), 200):
            batch = ids[i : i + 200]
            marks = ",".join("?" for _ in batch)
            cids = [
                r[0]
                for r in conn.execute(
                    f"SELECT id FROM knowledge_chunks WHERE doc_id IN ({marks})", batch
                ).fetchall()
            ]
            removed_chunks.extend(cids)
            for j in range(0, len(cids), 200):
                sub = cids[j : j + 200]
                smarks = ",".join("?" for _ in sub)
                for fr in conn.execute(
                    f"SELECT rowid FROM knowledge_fts WHERE chunk_id IN ({smarks})", sub
                ).fetchall():
                    conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
            conn.execute(f"DELETE FROM knowledge_chunks WHERE doc_id IN ({marks})", batch)
            for j in range(0, len(cids), 200):
                sub = cids[j : j + 200]
                smarks = ",".join("?" for _ in sub)
                conn.execute(f"DELETE FROM knowledge_vector_state WHERE chunk_id IN ({smarks})", sub)
            cur = conn.execute(f"DELETE FROM knowledge_docs WHERE id IN ({marks})", batch)
            removed_docs += max(0, int(cur.rowcount or 0))
            conn.execute(f"DELETE FROM knowledge_doc_texts WHERE doc_id IN ({marks})", batch)
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()
    delete_vectors_for_chunks(db_path, removed_chunks)
    return removed_docs


def upsert_doc_row_tx(conn: sqlite3.Connection, meta: dict[str, Any]) -> None:
    now = index_store.utc_now()
    vals = {
        "id": meta["id"],
        "title": meta.get("title") or "",
        "source_type": meta.get("source_type") or "document",
        "source_ref": meta.get("source_ref") or "",
        "sha256": meta.get("sha256") or "",
        "byte_size": int(meta.get("byte_size") or 0),
        "created_at": now,
        "origin_kind": meta.get("origin_kind") or "document",
        "module_id": meta.get("module_id"),
        "stage_id": meta.get("stage_id"),
        "material_id": meta.get("material_id"),
        "version_id": meta.get("version_id"),
        "version_label": meta.get("version_label") or "",
        "version_seq": meta.get("version_seq"),
        "version_date": meta.get("version_date") or "",
        "is_final": int(meta.get("is_final") or 0),
        "in_qa_scope": int(meta.get("in_qa_scope") or 0),
        "index_status": meta.get("index_status") or "ready",
        "index_error": meta.get("index_error") or "",
    }
    cols = list(vals.keys())
    col_sql = ", ".join(cols)
    q_sql = ", ".join("?" for _ in cols)
    updates = ", ".join(
        f"{c} = excluded.{c}" for c in cols if c not in ("id", "created_at")
    )
    conn.execute(
        f"INSERT INTO knowledge_docs ({col_sql}) VALUES ({q_sql}) "
        f"ON CONFLICT(id) DO UPDATE SET {updates}",
        tuple(vals[c] for c in cols),
    )


def write_doc_chunks_tx(
    conn: sqlite3.Connection,
    doc_id: str,
    items: list[dict[str, Any]],
    generation: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    gen = int(generation or index_store.get_meta(conn, "active_generation", "1") or 1)
    old_ids = [
        r[0]
        for r in conn.execute("SELECT id FROM knowledge_chunks WHERE doc_id = ?", (doc_id,)).fetchall()
    ]
    for oid in old_ids:
        for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (oid,)).fetchall():
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
    if old_ids:
        marks = ",".join("?" for _ in old_ids)
        conn.execute(f"DELETE FROM knowledge_vector_state WHERE chunk_id IN ({marks})", old_ids)
    conn.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (doc_id,))

    new_chunks: list[dict[str, Any]] = []
    for seq, item in enumerate(items):
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        sha = index_store.sha256_text(text)
        cid = f"chk_{index_store.sha256_text(f'{doc_id}:{seq}:{gen}')[:28]}"
        rec_key = item.get("record_key")
        conn.execute(
            "INSERT INTO knowledge_chunks "
            "(id, doc_id, seq, text, module_id, record_key, sha256, generation, stage_id, heading_path, locator) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cid,
                doc_id,
                len(new_chunks),
                text,
                item.get("module_id"),
                rec_key,
                sha,
                gen,
                item.get("stage_id"),
                item.get("heading_path") or "",
                item.get("locator") or "",
            ),
        )
        conn.execute(
            "INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES (?, ?, ?)",
            (text, cid, gen),
        )
        new_chunks.append({"id": cid, "doc_id": doc_id, "text": text, "sha256": sha, "generation": gen})
    return new_chunks, old_ids


def encode_chunks_to_store(
    db_path: str | Path,
    chunks: list[dict[str, Any]],
    vclient: Any,
) -> tuple[int, str | None]:
    if not chunks:
        return 0, None
    try:
        if not index_store.is_semantic_user_enabled(db_path):
            return 0, "语义检索已停用，已使用本地关键词检索"
    except Exception:
        pass
    if vclient is None:
        return 0, "向量客户端未提供，已使用本地关键词检索"
    try:
        st = vclient.status()
    except Exception as exc:
        return 0, f"向量状态查询失败（{type(exc).__name__}），已使用本地关键词检索"
    state = st.get("state")
    if state == "not_installed" or not st.get("configured", True):
        return 0, "向量语义模型未安装，已使用本地关键词检索"
    if state == "circuit_open":
        return 0, "向量服务熔断中，已使用本地关键词检索"

    model_name = st.get("model") or getattr(vclient, "model", None) or ""
    pending: list[dict[str, Any]] = []
    try:
        with engine.connection(db_path, readonly=True) as conn:
            for c in chunks:
                row = conn.execute(
                    "SELECT content_sha256, dirty, model FROM knowledge_vector_state WHERE chunk_id = ?",
                    (c["id"],),
                ).fetchone()
                if row and not row[1] and row[0] == c["sha256"] and (not model_name or row[2] == model_name):
                    continue
                pending.append(c)
    except Exception:
        pending = list(chunks)
    if not pending:
        return 0, None

    try:
        vectors = vclient.embed([c["text"] for c in pending], timeout=30.0)
        if not isinstance(vectors, list) or len(vectors) != len(pending):
            raise RuntimeError("向量数量不匹配")
    except Exception as exc:
        return 0, f"向量服务暂不可用（{type(exc).__name__}），已使用本地关键词检索"

    now = index_store.utc_now()
    used_model = model_name or "vector-worker"
    vconn = index_store.vectors_conn(db_path, timeout=10.0)
    try:
        for c, vec in zip(pending, vectors):
            import array

            arr = array.array("f", vec)
            vconn.execute(
                "INSERT OR REPLACE INTO chunk_vectors (chunk_id, model, dim, vector, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (c["id"], used_model, len(arr), arr.tobytes(), now),
            )
        vconn.commit()
    finally:
        vconn.close()

    conn = engine.connect(db_path)
    try:
        for c in pending:
            conn.execute(
                "INSERT INTO knowledge_vector_state (chunk_id, content_sha256, model, dirty, updated_at) "
                "VALUES (?, ?, ?, 0, ?) ON CONFLICT(chunk_id) DO UPDATE SET "
                "content_sha256 = excluded.content_sha256, model = excluded.model, "
                "dirty = 0, updated_at = excluded.updated_at",
                (c["id"], c["sha256"], used_model, now),
            )
        conn.commit()
    finally:
        conn.close()
    return len(pending), None

"""File-version indexing for local QA: scope filtering, extraction, chunks, FTS and vectors."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.modules.knowledge import extractors, service
from app.platform.db import engine

VECTOR_DDL = """
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL
)
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def version_doc_id(version_id: int) -> str:
    return f"kb-file-v{version_id}"


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def version_in_scope(item_row: Any, version_row: Any) -> bool:
    policy = _row_get(item_row, "version_policy", "all") or "all"
    is_final = _row_get(version_row, "is_final", 0)
    return policy == "all" or int(is_final or 0) == 1


def _connect_vectors(db_path: str | Path) -> sqlite3.Connection:
    p = service.vectors_db_path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10.0)
    conn.execute(VECTOR_DDL)
    return conn


def delete_vectors_for_chunks(db_path: str | Path, chunk_ids: list[str]) -> None:
    if not chunk_ids:
        return
    vpath = service.vectors_db_path(db_path)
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


def delete_version_docs(
    db_path: str | Path,
    version_ids: list[int] | None = None,
    material_ids: list[int] | None = None,
) -> int:
    doc_ids: set[str] = {version_doc_id(int(v)) for v in (version_ids or [])}
    if material_ids:
        marks = ",".join("?" for _ in material_ids)
        with engine.connection(db_path, readonly=True) as conn:
            for r in conn.execute(
                f"SELECT id FROM knowledge_docs WHERE material_id IN ({marks})",
                [int(m) for m in material_ids],
            ).fetchall():
                doc_ids.add(str(r[0]))
    return delete_docs_by_ids(db_path, sorted(doc_ids))


def upsert_doc_row_tx(conn: sqlite3.Connection, meta: dict[str, Any]) -> None:
    now = utc_now()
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
    gen = int(generation or service.get_meta(conn, "active_generation", "1") or 1)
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
        sha = service.sha256_text(text)
        cid = f"chk_{service.sha256_text(f'{doc_id}:{seq}:{gen}')[:28]}"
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
        if not service.is_semantic_user_enabled(db_path):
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

    now = utc_now()
    used_model = model_name or "vector-worker"
    vconn = _connect_vectors(db_path)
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


def _material_link_scopes(conn: sqlite3.Connection, material_ids: list[int]) -> dict[int, dict[str, int | None]]:
    out: dict[int, dict[str, int | None]] = {}
    if not material_ids:
        return out
    marks = ",".join("?" for _ in material_ids)
    links = conn.execute(
        f"SELECT material_id, target_kind, target_id FROM material_biz_link "
        f"WHERE material_id IN ({marks}) ORDER BY id ASC",
        material_ids,
    ).fetchall()
    for material_id, target_kind, target_id in links:
        slot = out.setdefault(int(material_id), {"module_id": None, "stage_id": None})
        tid = str(target_id or "").strip()
        try:
            if target_kind == "module" and tid.isdigit() and slot["module_id"] is None:
                slot["module_id"] = int(tid)
            elif target_kind == "stage" and tid.isdigit():
                if slot["stage_id"] is None:
                    slot["stage_id"] = int(tid)
                if slot["module_id"] is None:
                    srow = conn.execute("SELECT module_id FROM stages WHERE id = ?", (int(tid),)).fetchone()
                    if srow is not None and srow[0] is not None:
                        slot["module_id"] = int(srow[0])
            elif target_kind in ("task", "risk", "agenda") and tid.isdigit():
                rrow = conn.execute(
                    "SELECT module_id, stage_id FROM records WHERE id = ? AND kind = ?",
                    (int(tid), target_kind),
                ).fetchone()
                if rrow is not None:
                    if slot["module_id"] is None and rrow[0] is not None:
                        slot["module_id"] = int(rrow[0])
                    if slot["stage_id"] is None and rrow[1] is not None:
                        slot["stage_id"] = int(rrow[1])
            elif target_kind == "requirement" and tid:
                qrow = conn.execute("SELECT module_id FROM requirements WHERE id = ?", (tid,)).fetchone()
                if qrow is not None and qrow[0] is not None and slot["module_id"] is None:
                    slot["module_id"] = int(qrow[0])
        except (TypeError, ValueError):
            continue
    return out


def sync_versions(
    ctx: Any,
    version_ids: list[int] | None = None,
    material_ids: list[int] | None = None,
    force: bool = False,
    encode_vectors: bool = True,
) -> dict[str, Any]:
    db_path = Path(ctx.db_path)
    where: list[str] = []
    params: list[Any] = []
    if version_ids and material_ids:
        where.append(
            f"(v.id IN ({','.join('?' for _ in version_ids)}) "
            f"OR v.material_id IN ({','.join('?' for _ in material_ids)}))"
        )
        params.extend(int(v) for v in version_ids)
        params.extend(int(m) for m in material_ids)
    elif version_ids:
        where.append(f"v.id IN ({','.join('?' for _ in version_ids)})")
        params.extend(int(v) for v in version_ids)
    elif material_ids:
        where.append(f"v.material_id IN ({','.join('?' for _ in material_ids)})")
        params.extend(int(m) for m in material_ids)

    sql = (
        "SELECT v.id AS vid, v.material_id, v.version_label, v.version_seq, v.version_date, "
        "v.file_path, v.sha256 AS v_sha256, v.byte_size, v.is_final, "
        "i.title AS material_title, i.qa_enabled, i.version_policy "
        "FROM material_version v JOIN material_item i ON i.id = v.material_id"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY v.material_id ASC, COALESCE(v.version_seq, 0) ASC, v.id ASC"

    with engine.connection(db_path, readonly=True) as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        mat_ids = sorted({int(r["material_id"]) for r in rows})
        link_scopes = _material_link_scopes(conn, mat_ids)
        active_gen = int(service.get_meta(conn, "active_generation", "1") or 1)
        existing_meta: dict[str, tuple] = {}
        for r in rows:
            did = version_doc_id(int(r["vid"]))
            erow = conn.execute(
                "SELECT sha256, index_status FROM knowledge_docs WHERE id = ?", (did,)
            ).fetchone()
            cnt = int(conn.execute(
                "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ? AND generation = ?",
                (did, active_gen),
            ).fetchone()[0])
            existing_meta[did] = (erow[0], erow[1], cnt) if erow else (None, None, 0)

    stats: dict[str, Any] = {
        "synced": 0,
        "indexed": 0,
        "skipped": 0,
        "removed": 0,
        "errors": 0,
        "chunks": 0,
        "encoded_vectors": 0,
        "degradation_reason": None,
    }
    vclient = getattr(ctx, "_vector_client", None)
    skipped_doc_metas: list[dict[str, Any]] = []

    for r in rows:
        vid = int(r["vid"])
        did = version_doc_id(vid)
        if not version_in_scope(r, r):
            stats["removed"] += delete_version_docs(db_path, version_ids=[vid])
            continue

        file_sha = str(r.get("v_sha256") or "")
        if not file_sha and r.get("file_path"):
            try:
                fp = Path(r["file_path"])
                if fp.is_file():
                    file_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
            except OSError:
                pass
        prev_sha, prev_status, prev_cnt = existing_meta.get(did, (None, None, 0))
        scope_meta = link_scopes.get(int(r["material_id"]), {"module_id": None, "stage_id": None})
        label = str(r.get("version_label") or "")
        fname = Path(str(r.get("file_path") or "")).name
        title = f"{r.get('material_title') or ''} · {label or fname}".strip(" ·")
        doc_meta = {
            "id": did,
            "title": title or did,
            "source_type": "file",
            "source_ref": f"file_version:{vid}",
            "origin_kind": "file",
            "module_id": scope_meta["module_id"],
            "stage_id": scope_meta["stage_id"],
            "material_id": int(r["material_id"]),
            "version_id": vid,
            "version_label": label,
            "version_seq": r.get("version_seq"),
            "version_date": str(r.get("version_date") or ""),
            "is_final": int(r.get("is_final") or 0),
            "in_qa_scope": 1,
            "sha256": file_sha,
            "byte_size": int(r.get("byte_size") or 0),
        }

        unchanged_empty = prev_status in ("scanned", "unsupported")
        if not force and prev_sha == file_sha and (
            (prev_status == "ready" and prev_cnt > 0) or unchanged_empty
        ):
            skipped_doc_metas.append(doc_meta)
            stats["skipped"] += 1
            continue

        try:
            ext = extractors.extract_file(r.get("file_path") or "")
            st = ext["status"]
            idx_status = st if st in ("ready", "scanned", "unsupported") else "error"
            idx_err = "" if st in ("scanned", "unsupported") else str(ext.get("error") or "")
            text = ext.get("text") or ""
            doc_meta["index_status"] = idx_status
            doc_meta["index_error"] = idx_err
            doc_meta["byte_size"] = len(text.encode("utf-8"))

            items: list[dict[str, Any]] = []
            if idx_status == "ready" and text.strip():
                blocks = extractors.split_structured_blocks(ext.get("blocks") or [], max_chars=700)
                if not blocks:
                    blocks = [{"text": p, "heading_path": "", "locator": ""} for p in service.split_chunks(text, 700)]
                for b in blocks:
                    items.append({
                        "text": b["text"],
                        "heading_path": b.get("heading_path") or "",
                        "locator": b.get("locator") or "",
                        "module_id": scope_meta["module_id"],
                        "stage_id": scope_meta["stage_id"],
                        "record_key": doc_meta["source_ref"],
                    })

            conn = engine.connect(db_path)
            old_chunk_ids: list[str] = []
            new_chunks: list[dict[str, Any]] = []
            try:
                conn.execute("BEGIN IMMEDIATE")
                upsert_doc_row_tx(conn, doc_meta)
                conn.execute(
                    "INSERT OR REPLACE INTO knowledge_doc_texts (doc_id, text) VALUES (?, ?)",
                    (did, text),
                )
                new_chunks, old_chunk_ids = write_doc_chunks_tx(conn, did, items, active_gen)
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
            finally:
                conn.close()

            delete_vectors_for_chunks(db_path, old_chunk_ids)
            if new_chunks and encode_vectors:
                if vclient is None:
                    try:
                        vclient = service.get_vector_client(ctx)
                    except Exception:
                        vclient = None
                enc_n, deg = encode_chunks_to_store(db_path, new_chunks, vclient)
                stats["encoded_vectors"] += enc_n
                if deg and not stats["degradation_reason"]:
                    stats["degradation_reason"] = deg

            stats["synced"] += 1
            stats["indexed"] += 1
            stats["chunks"] += len(new_chunks)
            if idx_status == "error":
                stats["errors"] += 1
        except Exception as exc:  # noqa: BLE001 - one bad file must not abort the batch
            stats["errors"] += 1
            conn = engine.connect(db_path)
            try:
                doc_meta["index_status"] = "error"
                doc_meta["index_error"] = f"{type(exc).__name__}: {exc}"[:500]
                upsert_doc_row_tx(conn, doc_meta)
                conn.commit()
            finally:
                conn.close()
    if skipped_doc_metas:
        conn = engine.connect(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            for meta in skipped_doc_metas:
                upsert_doc_row_tx(conn, meta)
            conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()
    return stats


def sync_qa_index(ctx: Any, full: bool = False, encode_vectors: bool = True) -> dict[str, Any]:
    from app.modules.knowledge import entity_sync

    ent_stats = entity_sync.sync_all_entities(ctx, encode_vectors=encode_vectors)
    file_stats = sync_versions(ctx, force=bool(full), encode_vectors=encode_vectors)
    return {
        "entities": ent_stats,
        "files": file_stats,
        "synced": int(ent_stats.get("synced", 0)) + int(file_stats.get("synced", 0)),
        "removed": int(ent_stats.get("removed", 0)) + int(file_stats.get("removed", 0)),
        "encoded_vectors": int(ent_stats.get("encoded_vectors", 0)) + int(file_stats.get("encoded_vectors", 0)),
    }

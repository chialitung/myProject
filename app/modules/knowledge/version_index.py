"""File-version indexing for local QA: scope filtering, extraction, chunks, FTS and vectors."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from app.modules.knowledge import extractors, index_store
from app.modules.knowledge.index_writer import (
    delete_docs_by_ids,
    delete_vectors_for_chunks,
    encode_chunks_to_store,
    upsert_doc_row_tx,
    write_doc_chunks_tx,
)
from app.platform.db import engine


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
        active_gen = int(index_store.get_meta(conn, "active_generation", "1") or 1)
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
                    blocks = [{"text": p, "heading_path": "", "locator": ""} for p in index_store.split_chunks(text, 700)]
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
                        vclient = index_store.get_vector_client(ctx)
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

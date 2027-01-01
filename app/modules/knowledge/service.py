"""Public knowledge operations, generation publication and incremental orchestration."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.knowledge import entity_sync, version_index
from app.modules.knowledge.index_store import (
    clear_vector_store,
    get_meta,
    get_vector_client,
    is_semantic_user_enabled,
    prune_orphan_vectors,
    set_meta,
    set_meta_tx,
    sha256_text,
    split_chunks,
    try_encode_chunks,
    utc_now,
    vectors_conn,
    vectors_db_path,
    warm_vector_client,
)
from app.modules.knowledge.queries import build_knowledge_status, list_documents, search_knowledge
from app.modules.records.queries import get_record_detail
from app.platform.db import engine


__all__ = [
    "add_document", "build_full_index", "build_knowledge_status", "cleanup_stale_generations",
    "clear_vector_store", "delete_document", "get_meta", "get_vector_client",
    "is_semantic_user_enabled", "list_documents", "parse_entity_ref", "prune_orphan_vectors",
    "run_incremental_once", "search_knowledge", "set_meta", "sha256_text", "split_chunks",
    "vectors_db_path", "warm_vector_client",
]


def _publish_kb_event(ctx: Any, action: str, extra: dict | None = None) -> None:
    hub = getattr(ctx, "hub", None)
    if hub is None:
        return
    db_path = ctx.db_path
    try:
        with engine.connection(db_path, readonly=True) as conn:
            rev = engine.current_revision(conn)
    except Exception:
        rev = 0
    payload = {"revision": rev, "scopes": ["knowledge"], "ids": [], "action": action}
    if extra:
        payload.update(extra)
    hub.publish(payload, event="revision")


def cleanup_stale_generations(db_path: str | Path) -> int:
    """Remove unfinished building generations without touching active_generation."""
    removed = 0
    conn = engine.connect(db_path)
    try:
        active = int(get_meta(conn, "active_generation", "1") or 1)
        building_raw = get_meta(conn, "building_generation", "") or ""
        gens = {
            int(r[0])
            for r in conn.execute("SELECT DISTINCT generation FROM knowledge_chunks").fetchall()
            if int(r[0]) != active
        }
        if building_raw.isdigit() and int(building_raw) != active:
            gens.add(int(building_raw))
        if gens:
            marks = ",".join("?" for _ in gens)
            glist = sorted(gens)
            chunk_ids = [
                r[0] for r in conn.execute(
                    f"SELECT id FROM knowledge_chunks WHERE generation IN ({marks})", glist
                ).fetchall()
            ]
            for cid in chunk_ids:
                frow = conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (cid,)).fetchall()
                for fr in frow:
                    conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
            conn.execute(f"DELETE FROM knowledge_chunks WHERE generation IN ({marks})", glist)
            removed = len(chunk_ids)
        set_meta_tx(conn, "building_generation", "")
        conn.commit()
    finally:
        conn.close()
    return removed


def _delete_chunks_fts_for_generation(conn: sqlite3.Connection, generation: int) -> int:
    ids = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM knowledge_chunks WHERE generation = ?", (generation,)
        ).fetchall()
    ]
    for cid in ids:
        for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (cid,)).fetchall():
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
    cur = conn.execute("DELETE FROM knowledge_chunks WHERE generation = ?", (generation,))
    return int(cur.rowcount)


def build_full_index(
    ctx: Any,
    *,
    chunk_chars: int = 800,
    before_publish_hook: Any = None,
    encode_vectors: bool = True,
) -> dict[str, Any]:
    """Build a new generation alongside active, verify counts, atomically switch pointer."""
    db_path = Path(ctx.db_path)
    with engine.connection(db_path, readonly=True) as conn:
        active_gen = int(get_meta(conn, "active_generation", "1") or 1)
        index_enabled = (get_meta(conn, "index_enabled", "1") or "1") != "0"
        index_paused = (get_meta(conn, "index_paused", "0") or "0") == "1"
        max_gen_row = conn.execute("SELECT MAX(generation) FROM knowledge_chunks").fetchone()
        max_gen = int(max_gen_row[0] or 0)
        docs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, source_type, source_ref FROM knowledge_docs ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ]
    if not index_enabled or index_paused:
        reason = "知识索引已停用，未执行全量构建" if not index_enabled else "知识索引构建已暂停，未执行全量构建"
        with engine.connection(db_path, readonly=True) as conn:
            active_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM knowledge_chunks WHERE generation = ?", (active_gen,)
                ).fetchone()[0]
            )
        return {
            "skipped": True,
            "reason": reason,
            "generation": active_gen,
            "active_generation": active_gen,
            "chunk_count": active_cnt,
            "doc_count": len(docs),
            "encoded_vectors": 0,
            "vector_status": None,
            "degradation_reason": reason,
        }
    new_gen = max(active_gen, max_gen) + 1

    doc_texts = _load_doc_texts(ctx.db_path, docs)

    set_meta(db_path, "building_generation", str(new_gen))
    chunks_rows: list[dict[str, Any]] = []
    try:
        batch_rows: list[tuple] = []
        batch_fts: list[tuple] = []
        conn = engine.connect(db_path)
        try:
            for d in docs:
                parts = split_chunks(doc_texts.get(d["id"], ""), chunk_chars)
                for seq, part in enumerate(parts):
                    did = d["id"]
                    cid = f"chk_{sha256_text(f'{did}:{seq}:{new_gen}')[:28]}"
                    sha = sha256_text(part)
                    module_id = None
                    record_key = d["source_ref"] if d["source_type"] in ("record", "module") else None
                    row_tuple = (cid, d["id"], seq, part, module_id, record_key, sha, new_gen)
                    batch_rows.append(row_tuple)
                    batch_fts.append((part, cid, new_gen))
                    chunks_rows.append({
                        "id": cid, "doc_id": d["id"], "seq": seq, "text": part, "sha256": sha,
                    })
                    if len(batch_rows) >= 50:
                        conn.executemany(
                            "INSERT INTO knowledge_chunks "
                            "(id, doc_id, seq, text, module_id, record_key, sha256, generation) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            batch_rows,
                        )
                        conn.executemany(
                            "INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES (?, ?, ?)",
                            batch_fts,
                        )
                        conn.commit()
                        batch_rows.clear()
                        batch_fts.clear()
            if batch_rows:
                conn.executemany(
                    "INSERT INTO knowledge_chunks "
                    "(id, doc_id, seq, text, module_id, record_key, sha256, generation) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    batch_rows,
                )
                conn.executemany(
                    "INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES (?, ?, ?)",
                    batch_fts,
                )
                conn.commit()
        finally:
            conn.close()

        if before_publish_hook is not None:
            before_publish_hook()

        conn = engine.connect(db_path)
        try:
            check = conn.execute("PRAGMA integrity_check").fetchone()[0]
            actual_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM knowledge_chunks WHERE generation = ?", (new_gen,)
                ).fetchone()[0]
            )
            if check != "ok" or actual_cnt != len(chunks_rows):
                raise RuntimeError(f"知识代际构建校验失败：integrity={check}, count={actual_cnt}/{len(chunks_rows)}")

            # Atomically publish new generation in ONE transaction
            conn.execute("BEGIN IMMEDIATE")
            set_meta_tx(conn, "active_generation", str(new_gen))
            set_meta_tx(conn, "building_generation", "")
            _delete_chunks_fts_for_generation(conn, active_gen)
            # Clean any other stale non-active generations
            old_gens = [
                int(r[0])
                for r in conn.execute(
                    "SELECT DISTINCT generation FROM knowledge_chunks WHERE generation != ?",
                    (new_gen,),
                ).fetchall()
            ]
            for og in old_gens:
                _delete_chunks_fts_for_generation(conn, og)
            # Prune vector_state rows for chunks that no longer exist
            conn.execute(
                "DELETE FROM knowledge_vector_state WHERE chunk_id NOT IN (SELECT id FROM knowledge_chunks)"
            )
            conn.commit()
        finally:
            conn.close()
    except BaseException:
        # Clean unfinished new generation; leave active_generation untouched
        try:
            conn = engine.connect(db_path)
            try:
                _delete_chunks_fts_for_generation(conn, new_gen)
                set_meta_tx(conn, "building_generation", "")
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass
        raise

    vector_error: str | None = None
    encoded_n = 0
    if encode_vectors and chunks_rows and is_semantic_user_enabled(db_path):
        encoded_n, vector_error = try_encode_chunks(ctx, chunks_rows, None)

    _publish_kb_event(ctx, "reindexed", {"generation": new_gen, "chunk_count": len(chunks_rows)})
    vclient = getattr(ctx, "_vector_client", None)
    vstatus = vclient.status() if vclient is not None else {"state": "not_installed"}
    return {
        "generation": new_gen,
        "active_generation": new_gen,
        "chunk_count": len(chunks_rows),
        "doc_count": len(docs),
        "encoded_vectors": encoded_n,
        "vector_status": vstatus.get("state"),
        "degradation_reason": vector_error,
    }


def _load_doc_texts(db_path: Path, docs: list[dict]) -> dict[str, str]:
    texts: dict[str, str] = {}
    with engine.connection(db_path, readonly=True) as conn:
        # Documents' full text stored in knowledge_meta key 'doc_text:<id>'? Instead use dedicated doc_text table?
        for d in docs:
            row = conn.execute(
                "SELECT text FROM knowledge_doc_texts WHERE doc_id = ?",
                (d["id"],),
            ).fetchone()
            if row is not None:
                texts[d["id"]] = str(row[0])
                continue
            if d["source_type"] in ("record", "module"):
                texts[d["id"]] = _render_source_text(conn, d["source_ref"]) or ""
            else:
                texts[d["id"]] = ""
    return texts


def _render_source_text(conn: sqlite3.Connection, source_ref: str) -> str | None:
    parsed = parse_entity_ref(source_ref)
    if parsed is None:
        return None
    kind, rid = parsed
    if kind in ("task", "risk", "agenda"):
        d = get_record_detail(conn, kind, int(rid))
        if d is None:
            return None
        lines = [
            str(d.get("title") or ""),
            f"类型：{d.get('kind')} 状态：{d.get('status')}",
        ]
        if d.get("owner"):
            lines.append(f"负责人：{d['owner']}")
        if d.get("due_date"):
            lines.append(f"截止日期：{d['due_date']}")
        for key, label in (("detail", "详情"), ("desc", "风险描述"), ("conclusion", "结论"), ("result", "结果")):
            if d.get(key):
                lines.append(f"{label}：{d[key]}")
        for p in (d.get("progress") or [])[-5:]:
            lines.append(f"进展 {p.get('date', '')}：{p.get('body', '')}")
        return "\n".join(lines)
    if kind == "module":
        row = conn.execute("SELECT name, note, source FROM modules WHERE id = ?", (int(rid),)).fetchone()
        if row is None:
            return None
        return f"模块：{row[0]}\n{row[1] or ''}\n{row[2] or ''}".strip()
    return None


def parse_entity_ref(ref: str) -> tuple[str, Any] | None:
    if not isinstance(ref, str) or ":" not in ref:
        return None
    head, tail = ref.split(":", 1)
    head = head.strip().lower()
    tail = tail.strip()
    if head in ("task", "risk", "agenda", "module", "stage") and tail.isdigit():
        return head, int(tail)
    if head == "requirement" and tail:
        return head, tail
    return None


def add_document(
    ctx: Any,
    title: str,
    text: str,
    source_type: str = "document",
    source_ref: str = "",
    *,
    doc_id: str | None = None,
    build: bool = True,
) -> dict[str, Any]:
    title = str(title or "").strip()
    text = str(text or "").strip()
    if not title:
        raise AppError("validation_error", "文档标题不能为空", 422, {"fields": [{"field": "title", "code": "required", "message": "标题不能为空"}]})
    if not text:
        raise AppError("validation_error", "文档内容不能为空", 422, {"fields": [{"field": "text", "code": "required", "message": "正文不能为空"}]})
    doc_id = doc_id or f"doc_{uuid.uuid4().hex[:20]}"
    sha = sha256_text(text)
    now = utc_now()
    conn = engine.connect(ctx.db_path)
    try:
        conn.execute(
            "INSERT INTO knowledge_docs (id, title, source_type, source_ref, sha256, byte_size, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (doc_id, title, source_type or "document", source_ref or "", sha, len(text.encode("utf-8")), now),
        )
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_doc_texts (doc_id, text) VALUES (?, ?)",
            (doc_id, text),
        )
        conn.commit()
    finally:
        conn.close()

    build_info: dict[str, Any] = {}
    if build:
        build_info = build_full_index(ctx)
    _publish_kb_event(ctx, "doc_added", {"doc_id": doc_id})
    with engine.connection(ctx.db_path, readonly=True) as conn:
        doc_row = dict(conn.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone())
        doc_chunks = int(conn.execute("SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ? AND generation = ?", (doc_id, int(get_meta(conn, 'active_generation', '1')))).fetchone()[0])
        rev = engine.current_revision(conn)
    return {
        "doc": doc_row,
        "id": doc_id,
        "generation": build_info.get("generation"),
        "active_generation": build_info.get("generation"),
        "chunk_count": build_info.get("chunk_count", doc_chunks),
        "doc_chunk_count": doc_chunks,
        "degradation_reason": build_info.get("degradation_reason"),
        "revision": rev,
    }


def delete_document(ctx: Any, doc_id: str) -> dict[str, Any]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        row = conn.execute("SELECT id FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
        if row is None:
            raise AppError("not_found", "知识文档不存在", 404)
        chunk_ids = [r[0] for r in conn.execute("SELECT id FROM knowledge_chunks WHERE doc_id = ?", (doc_id,)).fetchall()]

    conn = engine.connect(ctx.db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for cid in chunk_ids:
            for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (cid,)).fetchall():
                conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
        conn.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
        for cid in chunk_ids:
            conn.execute("DELETE FROM knowledge_vector_state WHERE chunk_id = ?", (cid,))
        conn.commit()
    finally:
        conn.close()
    if chunk_ids:
        vconn = vectors_conn(ctx.db_path)
        try:
            for cid in chunk_ids:
                vconn.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (cid,))
            vconn.commit()
        finally:
            vconn.close()
    _publish_kb_event(ctx, "doc_deleted", {"doc_id": doc_id})
    return {"id": doc_id, "deleted": True, "removed_chunks": len(chunk_ids)}


def _replace_active_doc_chunks(
    db_path: Path, doc_id: str, text: str, *, module_id: int | None = None
) -> list[dict]:
    parts = split_chunks(text, 800)
    conn = engine.connect(db_path)
    new_chunks: list[dict] = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        gen = int(get_meta(conn, "active_generation", "1") or 1)
        old_ids = [
            r[0] for r in conn.execute(
                "SELECT id FROM knowledge_chunks WHERE doc_id = ? AND generation = ?", (doc_id, gen)
            ).fetchall()
        ]
        for oid in old_ids:
            for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (oid,)).fetchall():
                conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
            conn.execute("DELETE FROM knowledge_vector_state WHERE chunk_id = ?", (oid,))
        conn.execute(
            "DELETE FROM knowledge_chunks WHERE doc_id = ? AND generation = ?", (doc_id, gen)
        )
        for seq, part in enumerate(parts):
            cid = f"chk_{uuid.uuid4().hex[:24]}"
            sha = sha256_text(part)
            rec_key = conn.execute("SELECT source_ref FROM knowledge_docs WHERE id=?", (doc_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO knowledge_chunks "
                "(id, doc_id, seq, text, module_id, record_key, sha256, generation) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, doc_id, seq, part, module_id, rec_key, sha, gen),
            )
            conn.execute(
                "INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES (?, ?, ?)",
                (part, cid, gen),
            )
            new_chunks.append({"id": cid, "text": part, "sha256": sha})
        conn.commit()
    finally:
        conn.close()
    return new_chunks


def run_incremental_once(ctx: Any, *, batch_limit: int = 500) -> int:
    """Consume outbox_events after cursor and update active generation chunks + FTS transactionally."""
    db_path = Path(ctx.db_path)
    with engine.connection(db_path, readonly=True) as conn:
        if (get_meta(conn, "index_enabled", "1") or "1") == "0":
            return 0
        if (get_meta(conn, "index_paused", "0") or "0") == "1":
            return 0
        cursor = int(get_meta(conn, "outbox_cursor", "0") or 0)
        rows = conn.execute(
            "SELECT seq, topic, payload_json FROM outbox_events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
            (cursor, batch_limit),
        ).fetchall()

    if not rows:
        return 0

    target_entities: dict[tuple[str, Any], bool] = {}
    req_ids: set[str] = set()
    req_full_resync = False
    lib_version_ids: set[int] = set()
    lib_material_ids: set[int] = set()
    lib_changed = False
    max_seq = cursor
    relevant_events = 0
    for row in rows:
        seq, topic, payload_json = int(row[0]), str(row[1]), str(row[2])
        max_seq = max(max_seq, seq)
        if topic not in ("record.changed", "module.changed", "stage.changed", "requirement.changed", "library.version.changed"):
            continue
        relevant_events += 1
        try:
            payload = json.loads(payload_json)
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            continue
        if topic == "record.changed":
            deleted_payload = payload.get("deleted")
            deleted_iter = deleted_payload if isinstance(deleted_payload, list) else []
            for d in deleted_iter:
                if isinstance(d, dict) and d.get("kind") and d.get("id") is not None:
                    try:
                        target_entities[(str(d["kind"]), int(d["id"]))] = True
                    except (TypeError, ValueError):
                        pass
            kind = payload.get("kind")
            ids: list = []
            if payload.get("id") is not None:
                ids.append(payload["id"])
            for i in payload.get("ids") or []:
                ids.append(i)
            for raw_id in ids:
                if isinstance(raw_id, str) and raw_id.isdigit() and kind in ("task", "risk", "agenda"):
                    raw_id = int(raw_id)
                if kind in ("task", "risk", "agenda") and type(raw_id) is int:
                    target_entities[(kind, raw_id)] = True
                elif kind is None and type(raw_id) is int:
                    with engine.connection(db_path, readonly=True) as conn:
                        krow = conn.execute("SELECT kind FROM records WHERE id = ?", (raw_id,)).fetchone()
                    if krow is not None and krow[0] in ("task", "risk", "agenda"):
                        target_entities[(str(krow[0]), raw_id)] = True
                elif isinstance(raw_id, str) and raw_id.startswith(("task:", "risk:", "agenda:")):
                    p = parse_entity_ref(raw_id)
                    if p:
                        target_entities[p] = True
        elif topic == "module.changed":
            for mid in payload.get("ids") or []:
                if isinstance(mid, str) and mid.isdigit():
                    mid = int(mid)
                if isinstance(mid, int) and not isinstance(mid, bool):
                    target_entities[("module", mid)] = True
        elif topic == "requirement.changed":
            raw_ids = payload.get("ids") or []
            for raw_id in raw_ids:
                if raw_id is not None and str(raw_id).strip():
                    req_ids.add(str(raw_id).strip())
            if not raw_ids and not payload.get("deleted"):
                req_full_resync = True
        elif topic == "library.version.changed":
            lib_changed = True
            for vid in payload.get("version_ids") or []:
                try:
                    lib_version_ids.add(int(vid))
                except (TypeError, ValueError):
                    pass
            for mid in payload.get("material_ids") or []:
                try:
                    lib_material_ids.add(int(mid))
                except (TypeError, ValueError):
                    pass

    import logging

    log = logging.getLogger(__name__)
    if target_entities or req_ids or req_full_resync:
        try:
            if target_entities:
                entity_sync.sync_entities(ctx, list(target_entities.keys()))
            if req_ids:
                entity_sync.sync_entities(ctx, [("requirement", rid) for rid in sorted(req_ids)])
            if req_full_resync:
                entity_sync.sync_all_entities(ctx)
        except Exception:
            log.exception("knowledge entity incremental sync failed")
    if lib_changed:
        try:
            version_index.sync_versions(
                ctx,
                version_ids=sorted(lib_version_ids) or None,
                material_ids=sorted(lib_material_ids) or None,
            )
        except Exception:
            log.exception("knowledge library version incremental sync failed")

    set_meta(db_path, "outbox_cursor", str(max_seq))
    return relevant_events

"""Knowledge base service: docs, atomic generation publish, outbox incremental and RRF search."""

from __future__ import annotations

import array
import json
import math
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.knowledge.infrastructure.vector_client import VectorClient
from app.modules.records.queries import get_record_detail
from app.platform.config import paths_for_db
from app.platform.db import engine

_META_DEFAULTS = {
    "active_generation": "1",
    "building_generation": "",
    "outbox_cursor": "0",
    "index_enabled": "1",
    "index_paused": "0",
    "semantic_user_enabled": "1",
}

_VECTOR_DB_DDL = """
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_SENT_SPLIT_RE = re.compile(r"[^。！？!?\n]+[。！？!?]?")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM knowledge_meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        return _META_DEFAULTS.get(key, default)
    return str(row[0])


def _set_meta_tx(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO knowledge_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def set_meta(db_path: str | Path, key: str, value: str) -> None:
    conn = engine.connect(db_path)
    try:
        _set_meta_tx(conn, key, value)
        conn.commit()
    finally:
        conn.close()


def get_vector_client(ctx: Any) -> VectorClient:
    client = getattr(ctx, "_vector_client", None)
    if client is None:
        client = VectorClient()
        ctx._vector_client = client
        add_cleanup = getattr(ctx, "add_cleanup", None)
        if callable(add_cleanup):
            add_cleanup(client.close)
    return client


def is_semantic_user_enabled(db_path: str | Path) -> bool:
    with engine.connection(db_path, readonly=True) as conn:
        return (get_meta(conn, "semantic_user_enabled", "1") or "1") != "0"


def warm_vector_client(ctx: Any) -> None:
    try:
        if not is_semantic_user_enabled(ctx.db_path):
            return
        vclient = get_vector_client(ctx)
        if not vclient.configured or vclient.status().get("state") == "not_installed":
            return
        vclient.embed(["语义检索向量模型预热"], timeout=60.0)
    except Exception:
        return


def vectors_db_path(db_path: str | Path) -> Path:
    return paths_for_db(db_path).db_dir / "vectors.sqlite3"


def clear_vector_store(db_path: str | Path) -> None:
    conn = engine.connect(db_path)
    try:
        conn.execute("DELETE FROM knowledge_vector_state")
        conn.commit()
    finally:
        conn.close()
    vpath = vectors_db_path(db_path)
    if not vpath.is_file():
        return
    vconn = sqlite3.connect(str(vpath), timeout=5.0)
    try:
        vconn.execute(_VECTOR_DB_DDL)
        vconn.execute("DELETE FROM chunk_vectors")
        vconn.commit()
    finally:
        vconn.close()


def prune_orphan_vectors(db_path: str | Path) -> int:
    vpath = vectors_db_path(db_path)
    if not vpath.is_file():
        return 0
    with engine.connection(db_path, readonly=True) as conn:
        valid_ids = {str(r[0]) for r in conn.execute("SELECT id FROM knowledge_chunks").fetchall()}
    vconn = sqlite3.connect(str(vpath), timeout=5.0)
    removed = 0
    try:
        stale = [
            str(r[0])
            for r in vconn.execute("SELECT chunk_id FROM chunk_vectors").fetchall()
            if str(r[0]) not in valid_ids
        ]
        for cid in stale:
            vconn.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (cid,))
        vconn.commit()
        removed = len(stale)
    finally:
        vconn.close()
    return removed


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


def _vectors_conn(db_path: str | Path) -> sqlite3.Connection:
    p = vectors_db_path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5.0)
    conn.execute(_VECTOR_DB_DDL)
    return conn


def split_chunks(text: str, max_chars: int = 800) -> list[str]:
    text = str(text or "").strip()
    if not text:
        return []
    max_chars = max(80, int(max_chars))
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces: list[str] = []
    for p in paras:
        if len(p) <= max_chars:
            pieces.append(p)
        else:
            buf = ""
            for m in _SENT_SPLIT_RE.finditer(p):
                s = m.group(0)
                if buf and len(buf) + len(s) > max_chars:
                    pieces.append(buf.strip())
                    buf = s
                else:
                    buf += s
            if buf.strip():
                pieces.append(buf.strip())
    chunks: list[str] = []
    cur = ""
    for piece in pieces:
        if cur and len(cur) + len(piece) + 1 > max_chars:
            chunks.append(cur)
            cur = piece
        else:
            cur = (cur + "\n" + piece) if cur else piece
    if cur:
        chunks.append(cur)
    return chunks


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
        _set_meta_tx(conn, "building_generation", "")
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


def _try_encode_chunks(
    ctx: Any, chunks: list[dict[str, Any]], vclient: VectorClient | None
) -> tuple[int, str | None]:
    if not chunks:
        return 0, None
    if not is_semantic_user_enabled(ctx.db_path):
        return 0, None
    if vclient is None:
        try:
            vclient = get_vector_client(ctx)
        except Exception as exc:
            return 0, f"向量服务初始化失败：{type(exc).__name__}"
    st = vclient.status()
    if st.get("state") == "not_installed":
        return 0, "向量语义模型未安装，已使用本地关键词检索"
    if st.get("state") == "circuit_open":
        return 0, "向量服务熔断中，已使用关键词检索"

    conn = engine.connect(ctx.db_path)
    pending: list[dict[str, Any]] = []
    try:
        for c in chunks:
            row = conn.execute(
                "SELECT content_sha256, dirty, model FROM knowledge_vector_state WHERE chunk_id = ?",
                (c["id"],),
            ).fetchone()
            model_name = st.get("model") or getattr(vclient, "model", None) or ""
            if row and not row[1] and row[0] == c["sha256"] and (not model_name or row[2] == model_name):
                continue
            pending.append(c)
    finally:
        conn.close()
    if not pending:
        return 0, None

    encoded = 0
    try:
        texts = [c["text"] for c in pending]
        vectors = vclient.embed(texts, timeout=30.0)
    except Exception as exc:
        return 0, f"向量服务暂不可用（{type(exc).__name__}），已使用本地关键词检索"

    now = _utc_now()
    model_used = getattr(vclient, "model", None) or "vector-worker"
    vconn = _vectors_conn(ctx.db_path)
    try:
        for c, vec in zip(pending, vectors):
            arr = array.array("f", vec)
            vconn.execute(
                "INSERT OR REPLACE INTO chunk_vectors (chunk_id, model, dim, vector, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (c["id"], model_used, len(vec), arr.tobytes(), now),
            )
            encoded += 1
        vconn.commit()
    finally:
        vconn.close()

    mconn = engine.connect(ctx.db_path)
    try:
        for c in pending:
            mconn.execute(
                "INSERT INTO knowledge_vector_state (chunk_id, content_sha256, model, dirty, updated_at) "
                "VALUES (?, ?, ?, 0, ?) ON CONFLICT(chunk_id) DO UPDATE SET "
                "content_sha256 = excluded.content_sha256, model = excluded.model, "
                "dirty = 0, updated_at = excluded.updated_at",
                (c["id"], c["sha256"], model_used, now),
            )
        mconn.commit()
    finally:
        mconn.close()
    return encoded, None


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
            _set_meta_tx(conn, "active_generation", str(new_gen))
            _set_meta_tx(conn, "building_generation", "")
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
                _set_meta_tx(conn, "building_generation", "")
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass
        raise

    vector_error: str | None = None
    encoded_n = 0
    if encode_vectors and chunks_rows and is_semantic_user_enabled(db_path):
        encoded_n, vector_error = _try_encode_chunks(ctx, chunks_rows, None)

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
    now = _utc_now()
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
        vconn = _vectors_conn(ctx.db_path)
        try:
            for cid in chunk_ids:
                vconn.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (cid,))
            vconn.commit()
        finally:
            vconn.close()
    _publish_kb_event(ctx, "doc_deleted", {"doc_id": doc_id})
    return {"id": doc_id, "deleted": True, "removed_chunks": len(chunk_ids)}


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
                _try_encode_chunks(ctx, active_chunks, vclient)

                active_ids_set = {c["id"] for c in active_chunks}
                vconn = _vectors_conn(ctx.db_path)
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
    max_seq = cursor
    relevant_events = 0
    for row in rows:
        seq, topic, payload_json = int(row[0]), str(row[1]), str(row[2])
        max_seq = max(max_seq, seq)
        if topic not in ("record.changed", "module.changed", "stage.changed"):
            continue
        relevant_events += 1
        try:
            payload = json.loads(payload_json)
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            continue
        if topic == "record.changed":
            for d in payload.get("deleted") or []:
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
                if isinstance(raw_id, str) and raw_id.isdigit():
                    raw_id = int(raw_id)
                if kind in ("task", "risk", "agenda") and type(raw_id) is int:
                    target_entities[(kind, raw_id)] = True
                elif isinstance(raw_id, str) and raw_id.startswith(("task:", "risk:", "agenda:")):
                    p = parse_entity_ref(raw_id)
                    if p:
                        target_entities[p] = True
        elif topic == "module.changed":
            for mid in payload.get("ids") or []:
                if isinstance(mid, int) and not isinstance(mid, bool):
                    target_entities[("module", mid)] = True

    updated_or_deleted = 0
    for kind, rid in target_entities:
        source_ref = f"{kind}:{rid}" if kind != "module" else f"module:{rid}"
        doc_id = f"kb-{kind}-{rid}"
        with engine.connection(db_path, readonly=True) as conn:
            text = _render_source_text(conn, source_ref)
        if text is None:
            # Deleted source entity -> remove synthetic doc & chunks & FTS
            with engine.connection(db_path, readonly=True) as conn:
                cids = [r[0] for r in conn.execute("SELECT id FROM knowledge_chunks WHERE doc_id = ?", (doc_id,)).fetchall()]
            conn = engine.connect(db_path)
            try:
                for cid in cids:
                    for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (cid,)).fetchall():
                        conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
                conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
                conn.commit()
            finally:
                conn.close()
            updated_or_deleted += 1
            continue

        content_sha = sha256_text(text)
        title = text.splitlines()[0][:120] or source_ref
        with engine.connection(db_path, readonly=True) as conn:
            existing = conn.execute("SELECT sha256 FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
            active_gen = int(get_meta(conn, "active_generation", "1") or 1)
            active_chunks_cnt = int(conn.execute(
                "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ? AND generation = ?",
                (doc_id, active_gen),
            ).fetchone()[0])

        if existing and existing[0] == content_sha and active_chunks_cnt > 0:
            # Unchanged content hash: skip re-encoding and skip chunk rewrites
            continue

        now = _utc_now()
        module_id = rid if kind == "module" else None
        conn = engine.connect(db_path)
        try:
            conn.execute(
                "INSERT INTO knowledge_docs (id, title, source_type, source_ref, sha256, byte_size, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "title = excluded.title, sha256 = excluded.sha256, byte_size = excluded.byte_size",
                (doc_id, title, "record" if kind != "module" else "module", source_ref, content_sha, len(text.encode("utf-8")), now),
            )
            conn.commit()
        finally:
            conn.close()
        new_chunks = _replace_active_doc_chunks(db_path, doc_id, text, module_id=module_id)
        _try_encode_chunks(ctx, new_chunks, None)
        updated_or_deleted += 1

    set_meta(db_path, "outbox_cursor", str(max_seq))
    return relevant_events

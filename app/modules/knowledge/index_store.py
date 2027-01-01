"""Shared index metadata, chunking and vector storage."""

from __future__ import annotations

import array
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.modules.knowledge.infrastructure.vector_client import VectorClient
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


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM knowledge_meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        return _META_DEFAULTS.get(key, default)
    return str(row[0])


def set_meta_tx(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO knowledge_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def set_meta(db_path: str | Path, key: str, value: str) -> None:
    conn = engine.connect(db_path)
    try:
        set_meta_tx(conn, key, value)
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


def vectors_conn(db_path: str | Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    p = vectors_db_path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=timeout)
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


def try_encode_chunks(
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

    now = utc_now()
    model_used = getattr(vclient, "model", None) or "vector-worker"
    vconn = vectors_conn(ctx.db_path)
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

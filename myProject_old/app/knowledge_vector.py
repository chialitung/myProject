"""Generation-scoped vector storage, chunking and exact NumPy search (M2/R03)."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
import struct
import time

from app import knowledge_index as ki
from app.domain.checks import BoardError, digest, dump
from app.knowledge_chunking import (
    chunk_fragment,
    trim_prefix as _trim_prefix,
    type_label as _type_label,
)

VECTOR_TABLES = (
    """CREATE TABLE IF NOT EXISTS vector_sets(
        signature TEXT PRIMARY KEY, candidate TEXT NOT NULL, family TEXT NOT NULL,
        model_version TEXT NOT NULL, dim INTEGER NOT NULL, quant TEXT NOT NULL,
        pooling TEXT NOT NULL, normalize TEXT NOT NULL, tokenizer_version TEXT NOT NULL,
        chunk_strategy TEXT NOT NULL, doc_template TEXT NOT NULL, chunk_tokens INTEGER NOT NULL,
        overlap_tokens INTEGER NOT NULL, max_tokens INTEGER NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '', generation INTEGER, expected_chunks INTEGER NOT NULL DEFAULT 0,
        valid_chunks INTEGER NOT NULL DEFAULT 0, failed_chunks INTEGER NOT NULL DEFAULT 0,
        failure_reason TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS vectors(
        signature TEXT NOT NULL, fragment_key TEXT NOT NULL, chunk_index INTEGER NOT NULL,
        object_key TEXT NOT NULL, input_digest TEXT NOT NULL, text_digest TEXT NOT NULL,
        dim INTEGER NOT NULL, vector BLOB NOT NULL, tokens INTEGER NOT NULL DEFAULT 0,
        start INTEGER NOT NULL DEFAULT 0, end INTEGER NOT NULL DEFAULT 0,
        meta_json TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(signature, fragment_key, chunk_index))""",
    """CREATE TABLE IF NOT EXISTS vector_failures(
        signature TEXT NOT NULL, fragment_key TEXT NOT NULL, chunk_index INTEGER NOT NULL,
        input_digest TEXT NOT NULL, error TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL, PRIMARY KEY(signature, fragment_key, chunk_index))""",
)


class VectorControl:
    def __init__(self):
        self.cancelled_flag = False
        self.paused = False

    def cancelled(self):
        return self.cancelled_flag

    def paused(self):
        return self.paused


def ensure_schema(conn):
    for statement in VECTOR_TABLES:
        conn.execute(statement)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(vector_sets)")}
    for name, statement in (
        ("generation", "ALTER TABLE vector_sets ADD COLUMN generation INTEGER"),
        ("expected_chunks", "ALTER TABLE vector_sets ADD COLUMN expected_chunks INTEGER NOT NULL DEFAULT 0"),
        ("valid_chunks", "ALTER TABLE vector_sets ADD COLUMN valid_chunks INTEGER NOT NULL DEFAULT 0"),
        ("failed_chunks", "ALTER TABLE vector_sets ADD COLUMN failed_chunks INTEGER NOT NULL DEFAULT 0"),
        ("failure_reason", "ALTER TABLE vector_sets ADD COLUMN failure_reason TEXT NOT NULL DEFAULT ''"),
    ):
        if name not in columns:
            conn.execute(statement)


def _create_staging(conn):
    conn.execute("DROP TABLE IF EXISTS temp.vectors_build")
    conn.execute(
        """CREATE TEMP TABLE vectors_build(
            signature TEXT NOT NULL, fragment_key TEXT NOT NULL, chunk_index INTEGER NOT NULL,
            object_key TEXT NOT NULL, input_digest TEXT NOT NULL, text_digest TEXT NOT NULL,
            dim INTEGER NOT NULL, vector BLOB NOT NULL, tokens INTEGER NOT NULL DEFAULT 0,
            start INTEGER NOT NULL DEFAULT 0, end INTEGER NOT NULL DEFAULT 0,
            meta_json TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY(signature, fragment_key, chunk_index))"""
    )
    conn.execute("DROP TABLE IF EXISTS temp.failures_build")
    conn.execute(
        """CREATE TEMP TABLE failures_build(
            signature TEXT NOT NULL, fragment_key TEXT NOT NULL, chunk_index INTEGER NOT NULL,
            input_digest TEXT NOT NULL, error TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL, PRIMARY KEY(signature, fragment_key, chunk_index))"""
    )


def _drop_staging(conn):
    conn.execute("DROP TABLE IF EXISTS temp.vectors_build")
    conn.execute("DROP TABLE IF EXISTS temp.failures_build")


def vector_signature(encoder, *, chunk_tokens=300, overlap_tokens=40, max_tokens=512):
    if type(chunk_tokens) is not int or chunk_tokens < 16 or chunk_tokens > max_tokens:
        raise BoardError("vector_config", "切分长度须在 16 与最大输入 tokens 之间", 422)
    if type(overlap_tokens) is not int or overlap_tokens < 0 or overlap_tokens >= chunk_tokens:
        raise BoardError("vector_config", "重叠长度须小于切分长度", 422)
    if type(max_tokens) is not int or max_tokens > encoder.max_tokens:
        raise BoardError("vector_config", "最大输入长度超过模型上限", 422)
    spec = encoder.spec
    tokenizer_hash = (spec.get("files") or {}).get(spec["tokenizer_file"], {}).get("sha256", "")
    strategy = f"clause-chunk-v1:{chunk_tokens}:{overlap_tokens}:{max_tokens}"
    payload = [
        ki.STRATEGY,
        encoder.key,
        encoder.model_version,
        encoder.dim,
        encoder.quant,
        encoder.pooling,
        encoder.normalize,
        tokenizer_hash,
        strategy,
        encoder.doc_template,
    ]
    return digest(payload), strategy, tokenizer_hash


def _iter_vector_fragments(conn, generation):
    rows = conn.execute(
        """SELECT f.fragment_key,f.object_key,f.parent_key,f.kind,f.field,f.seq,f.start,f.end,
                  f.date,f.text,f.norm_text,f.content_digest,f.meta_json,
                  o.kind AS object_kind,o.title AS object_title,o.parent_key AS object_parent
           FROM fragments f JOIN objects o
             ON o.generation=f.generation AND o.object_key=f.object_key
           WHERE f.generation=? AND f.kind IN ('title','text','progress')
           ORDER BY f.object_key,f.field,f.seq,f.fragment_key""",
        (generation,),
    ).fetchall()
    for row in rows:
        fragment = dict(row)
        fragment["meta"] = json.loads(fragment.pop("meta_json") or "{}")
        object_row = {
            "key": fragment["object_key"],
            "kind": fragment["object_kind"],
            "title": fragment["object_title"],
            "parent_key": fragment["object_parent"],
        }
        yield fragment, object_row


def _vector_values(value):
    if value is None:
        return None
    if hasattr(value, "tolist"):
        value = value.tolist()
    if not isinstance(value, (list, tuple)):
        try:
            value = list(value)
        except TypeError:
            return None
    if any(isinstance(item, (list, tuple)) for item in value):
        return None
    try:
        return [float(item) for item in value]
    except (TypeError, ValueError):
        return None


def _valid_values(values, dim, tolerance=1e-4):
    if values is None:
        return False, "空向量"
    if len(values) != dim:
        return False, f"维度不符：({len(values)},) != ({dim},)"
    if not all(math.isfinite(item) for item in values):
        return False, "非有限值"
    norm = math.sqrt(math.fsum(item * item for item in values))
    if not math.isfinite(norm) or norm == 0.0:
        return False, "零向量"
    if abs(norm - 1.0) > tolerance:
        return False, f"范数偏差：{norm}"
    return True, ""


def _valid_array(array, dim, tolerance=1e-4):
    if array is None:
        return False, "空向量"
    shape = getattr(array, "shape", None)
    if shape is not None and tuple(shape) != (dim,):
        return False, f"维度不符：{tuple(shape)} != ({dim},)"
    values = _vector_values(array)
    return _valid_values(values, dim, tolerance)


def _decode_blob(blob, dim):
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        return None
    if len(blob) != dim * 4:
        return None
    return struct.unpack(f"<{dim}f", bytes(blob))


def _existing_valid_blob(blob, dim):
    values = _decode_blob(blob, dim)
    if values is None:
        return False, "向量长度或类型不符"
    return _valid_values(values, dim)


def _matrix_rows(array, expected_dim, expected_count=None):
    if hasattr(array, "tolist"):
        array = array.tolist()
    if not isinstance(array, (list, tuple)):
        raise ValueError("批量输出不是矩阵")
    rows = []
    for row in array:
        if hasattr(row, "tolist"):
            row = row.tolist()
        if not isinstance(row, (list, tuple)):
            raise ValueError("批量输出行类型错误")
        try:
            values = [float(item) for item in row]
        except (TypeError, ValueError):
            raise ValueError("批量输出含非数值") from None
        if len(values) != expected_dim:
            raise ValueError(f"批量输出维度错误：({len(values)},) != ({expected_dim},)")
        rows.append(values)
    if expected_count is not None and len(rows) != expected_count:
        raise ValueError(f"批量输出形状错误：({len(rows)},) != ({expected_count},)")
    return rows


FATAL_CODES = {"cancelled", "circuit", "disabled", "unavailable", "timeout", "dependency", "model_missing"}


def _encode_once(encoder, texts, expected_dim, expected_count, cancel):
    if getattr(encoder, "supports_cancel", False) and cancel is not None:
        return encoder.encode_documents(texts, cancel=cancel)
    return encoder.encode_documents(texts)


def _encode_with_isolation(encoder, documents, expected_dim, cancel=None):
    if not documents:
        return [], []
    try:
        rows = _matrix_rows(
            _encode_once(encoder, documents, expected_dim, len(documents), cancel),
            expected_dim,
            len(documents),
        )
        good, bad = [], []
        for index, vector in enumerate(rows):
            ok, reason = _valid_values(vector, expected_dim)
            if ok:
                good.append((index, vector))
            else:
                bad.append((index, reason))
        return good, bad
    except Exception as exc:  # noqa: BLE001 - isolate per-item failure by retrying one by one
        if getattr(exc, "code", "") in FATAL_CODES:
            raise
        good, bad = [], []
        for index, document in enumerate(documents):
            try:
                rows = _matrix_rows(
                    _encode_once(encoder, [document], expected_dim, 1, cancel), expected_dim, 1
                )
                vector = rows[0]
                ok, reason = _valid_values(vector, expected_dim)
            except Exception as single:  # noqa: BLE001
                if getattr(single, "code", "") in FATAL_CODES:
                    raise
                vector = None
                ok, reason = False, str(single)[:200] or "推理失败"
            if ok:
                good.append((index, vector))
            else:
                bad.append((index, reason))
        return good, bad


def build_vectors(
    store,
    encoder,
    *,
    chunk_tokens=300,
    overlap_tokens=40,
    max_tokens=512,
    control=None,
    batch_size=None,
    rebuild=False,
    activate=True,
    batch_fragments=64,
):
    with ki.maintenance_lock(store):
        return _build_vectors(
            store,
            encoder,
            chunk_tokens=chunk_tokens,
            overlap_tokens=overlap_tokens,
            max_tokens=max_tokens,
            control=control,
            batch_size=batch_size,
            rebuild=rebuild,
            activate=activate,
            batch_fragments=batch_fragments,
        )


def _build_vectors(
    store,
    encoder,
    *,
    chunk_tokens=300,
    overlap_tokens=40,
    max_tokens=512,
    control=None,
    batch_size=None,
    rebuild=False,
    activate=True,
    batch_fragments=64,
):
    started = time.perf_counter()
    encoded = reused = failures = total_chunks = fts_batches = 0
    valid = expected = 0
    cancelled = paused = False
    conn = ki._open_existing_rw(store)
    try:
        ensure_schema(conn)
        index_file = ki.index_path(store)
        try:
            disk = shutil.disk_usage(index_file.parent)
            index_size = index_file.stat().st_size if index_file.exists() else 0
            if disk.free < max(16 * 1024 * 1024, index_size // 2):
                raise BoardError("disk_space", "磁盘可用空间不足，无法构建语义向量", 503)
        except OSError:
            pass
        manifest = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
        if manifest is None or manifest["active_generation"] is None:
            raise BoardError("knowledge_unavailable", "索引尚未完成，无法生成向量", 409)
        generation = manifest["active_generation"]
        signature, strategy, tokenizer_hash = vector_signature(
            encoder, chunk_tokens=chunk_tokens, overlap_tokens=overlap_tokens, max_tokens=max_tokens
        )
        now = ki.now()
        was_active_complete = False
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing_set = conn.execute(
                "SELECT * FROM vector_sets WHERE signature=?", (signature,)
            ).fetchone()
            was_active_complete = bool(
                existing_set and existing_set["active"] and existing_set["status"] == "complete"
            )
            if existing_set is None:
                conn.execute(
                    """INSERT INTO vector_sets(
                        signature,candidate,family,model_version,dim,quant,pooling,normalize,
                        tokenizer_version,chunk_strategy,doc_template,chunk_tokens,overlap_tokens,
                        max_tokens,status,created_at,updated_at,active,note,generation,expected_chunks)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,0)""",
                    (
                        signature, encoder.key, encoder.family, encoder.model_version, encoder.dim,
                        encoder.quant, encoder.pooling, encoder.normalize, tokenizer_hash, strategy,
                        encoder.doc_template, chunk_tokens, overlap_tokens, max_tokens, "building",
                        now, now, "", generation,
                    ),
                )
            elif not was_active_complete:
                conn.execute(
                    """UPDATE vector_sets SET status='building', updated_at=?, note='', generation=?
                       WHERE signature=?""",
                    (now, generation, signature),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        _create_staging(conn)
        if not rebuild:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO vectors_build SELECT * FROM vectors WHERE signature=?", (signature,)
                )
                conn.execute(
                    "INSERT INTO failures_build SELECT * FROM vector_failures WHERE signature=?",
                    (signature,),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                _drop_staging(conn)
                raise
        fragment_records = []
        pending_batch = []
        pending_count = 0

        def make_chunks(fragment, object_row):
            if hasattr(encoder, "chunk_fragment"):
                return encoder.chunk_fragment(
                    fragment, object_row, chunk_tokens=chunk_tokens,
                    overlap_tokens=overlap_tokens, max_tokens=max_tokens,
                )
            return chunk_fragment(
                encoder, fragment, object_row, chunk_tokens=chunk_tokens,
                overlap_tokens=overlap_tokens, max_tokens=max_tokens,
            )

        def cancel_requested():
            if control is None:
                return False
            flag = control.cancelled
            return bool(flag() if callable(flag) else flag)

        def fail_chunk(item, error):
            nonlocal failures
            failures += 1
            conn.execute(
                """INSERT INTO failures_build(signature,fragment_key,chunk_index,input_digest,error,attempts,updated_at)
                   VALUES(?,?,?,?,?,1,?)
                   ON CONFLICT(signature,fragment_key,chunk_index) DO UPDATE SET
                     input_digest=excluded.input_digest, error=excluded.error,
                     attempts=attempts+1, updated_at=excluded.updated_at""",
                (signature, item["fragment_key"], item["chunk_index"], item["input_digest"], error[:300], ki.now()),
            )

        def flush_batch():
            nonlocal encoded, reused, pending_batch, pending_count, failures, fts_batches, cancelled
            if not pending_batch:
                return
            documents = [item["document"] for item in pending_batch]
            cancel = cancel_requested if getattr(encoder, "supports_cancel", False) else None
            try:
                good, bad = _encode_with_isolation(encoder, documents, encoder.dim, cancel=cancel)
            except Exception as exc:
                if getattr(exc, "code", "") == "cancelled":
                    cancelled = True
                    pending_batch = []
                    pending_count = 0
                    return
                raise
            good_map = {idx: vec for idx, vec in good}
            bad_map = {idx: reason for idx, reason in bad}
            conn.execute("BEGIN IMMEDIATE")
            try:
                for index, item in enumerate(pending_batch):
                    if index in good_map:
                        vector = good_map[index]
                        ok, reason = _valid_values(vector, encoder.dim)
                        if not ok:
                            fail_chunk(item, reason)
                            continue
                        blob = struct.pack(f"<{encoder.dim}f", *vector)
                        conn.execute(
                            """INSERT OR REPLACE INTO vectors_build(
                                signature,fragment_key,chunk_index,object_key,input_digest,text_digest,
                                dim,vector,tokens,start,end,meta_json)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                signature, item["fragment_key"], item["chunk_index"], item["object_key"],
                                item["input_digest"], item["text_digest"], encoder.dim, blob,
                                item["tokens"], item["start"], item["end"], dump(item["meta"]),
                            ),
                        )
                        conn.execute(
                            """DELETE FROM failures_build WHERE signature=? AND fragment_key=? AND chunk_index=?""",
                            (signature, item["fragment_key"], item["chunk_index"]),
                        )
                        encoded += 1
                    else:
                        fail_chunk(item, bad_map.get(index, "推理失败"))
                if not was_active_complete:
                    conn.execute(
                        """UPDATE vector_sets SET updated_at=?, note=?,
                           valid_chunks=?, failed_chunks=? WHERE signature=?""",
                        (
                            ki.now(),
                            f"encoded={encoded};reused={reused};failed={failures}",
                            encoded + reused, failures, signature,
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            pending_batch = []
            pending_count = 0
            fts_batches += 1

        try:
            for fragment, object_row in _iter_vector_fragments(conn, generation):
                chunks = make_chunks(fragment, object_row)
                if not chunks:
                    continue
                total_chunks += len(chunks)
                # Remove stale extra chunks when text shortened.
                conn.execute(
                    """DELETE FROM vectors_build WHERE signature=? AND fragment_key=? AND chunk_index>=?""",
                    (signature, fragment["fragment_key"], len(chunks)),
                )
                input_digests = []
                for chunk in chunks:
                    chunk["text_digest"] = fragment["content_digest"]
                    chunk["input_digest"] = digest(
                        [signature, chunk["document"], fragment["content_digest"]]
                    )
                    chunk["fragment_key"] = fragment["fragment_key"]
                    chunk["object_key"] = fragment["object_key"]
                    chunk["meta"] = {
                        "parent_key": fragment.get("parent_key", ""),
                        "kind": fragment["kind"],
                        "field": fragment["field"],
                        "seq": fragment["seq"],
                        "local_start": chunk["local_start"],
                        "local_end": chunk["local_end"],
                    }
                    input_digests.append(chunk["input_digest"])
                existing_rows = {
                    row["chunk_index"]: row
                    for row in conn.execute(
                        "SELECT * FROM vectors_build WHERE signature=? AND fragment_key=?",
                        (signature, fragment["fragment_key"]),
                    )
                }
                for chunk in chunks:
                    row = existing_rows.get(chunk["chunk_index"])
                    if (
                        row is not None
                        and row["input_digest"] == chunk["input_digest"]
                        and row["text_digest"] == chunk["text_digest"]
                        and row["dim"] == encoder.dim
                    ):
                        ok, reason = _existing_valid_blob(row["vector"], encoder.dim)
                        if ok:
                            reused += 1
                            continue
                        conn.execute(
                            "DELETE FROM vectors_build WHERE signature=? AND fragment_key=? AND chunk_index=?",
                            (signature, fragment["fragment_key"], chunk["chunk_index"]),
                        )
                        fail_chunk(chunk, "既有向量失效：" + reason)
                    pending_batch.append(chunk)
                    pending_count += chunk["tokens"]
                if len(pending_batch) >= 32 or pending_count >= 4096:
                    flush_batch()
                    if cancelled:
                        break
                fragment_records.append(fragment["fragment_key"])
                if len(fragment_records) % batch_fragments == 0:
                    flush_batch()
                    if control is not None and (
                        (control.cancelled() if callable(control.cancelled) else control.cancelled)
                    ):
                        cancelled = True
                        break
                    if cancelled:
                        break
                    if control is not None and (
                        (control.paused() if callable(control.paused) else control.paused)
                    ):
                        paused = True
                        break
            if not cancelled and not paused:
                flush_batch()
            # Summarize coverage for the active generation.
            expected = 0
            present = 0
            valid = 0
            missing_fragments = []
            for fragment, object_row in _iter_vector_fragments(conn, generation):
                chunks = make_chunks(fragment, object_row)
                if not chunks:
                    continue
                expected += len(chunks)
                rows = {
                    row["chunk_index"]: row
                    for row in conn.execute(
                        "SELECT * FROM vectors_build WHERE signature=? AND fragment_key=?",
                        (signature, fragment["fragment_key"]),
                    )
                }
                present_here = 0
                for chunk in chunks:
                    row = rows.get(chunk["chunk_index"])
                    if row is not None and row["text_digest"] == fragment["content_digest"]:
                        present += 1
                        ok, _ = _existing_valid_blob(row["vector"], encoder.dim)
                        if ok:
                            valid += 1
                            present_here += 1
                if present_here != len(chunks) and len(missing_fragments) < 50:
                    missing_fragments.append(fragment["fragment_key"])
            failure_count = conn.execute(
                """SELECT COUNT(*) FROM failures_build vf
                   JOIN fragments f ON f.generation=? AND f.fragment_key=vf.fragment_key
                   WHERE vf.signature=?""",
                (generation, signature),
            ).fetchone()[0]
            state = "cancelled" if cancelled else ("paused" if paused else None)
            conn.execute("BEGIN IMMEDIATE")
            try:
                now = ki.now()
                if state is None:
                    complete = expected > 0 and valid == expected and failure_count == 0
                    if complete:
                        conn.execute("DELETE FROM vectors WHERE signature=?", (signature,))
                        conn.execute(
                            """INSERT OR REPLACE INTO vectors
                               SELECT * FROM vectors_build WHERE signature=?""",
                            (signature,),
                        )
                        conn.execute(
                            "DELETE FROM vector_failures WHERE signature=?", (signature,)
                        )
                        conn.execute(
                            """INSERT OR REPLACE INTO vector_failures
                               SELECT * FROM failures_build WHERE signature=?""",
                            (signature,),
                        )
                        conn.execute(
                            """UPDATE vector_sets SET status='complete', updated_at=?, note=?,
                               generation=?, expected_chunks=?, valid_chunks=?, failed_chunks=?,
                               failure_reason='' WHERE signature=?""",
                            (
                                now, f"chunks={expected};valid={valid};failed={failure_count}",
                                generation, expected, valid, failure_count, signature,
                            ),
                        )
                        if activate:
                            conn.execute("UPDATE vector_sets SET active=0 WHERE signature<>?", (signature,))
                            conn.execute(
                                "UPDATE vector_sets SET active=1 WHERE signature=?", (signature,)
                            )
                        state = "complete"
                    else:
                        state = "partial"
                        if not was_active_complete:
                            conn.execute("DELETE FROM vectors WHERE signature=?", (signature,))
                            conn.execute(
                                """INSERT OR REPLACE INTO vectors
                                   SELECT * FROM vectors_build WHERE signature=?""",
                                (signature,),
                            )
                            conn.execute(
                                "DELETE FROM vector_failures WHERE signature=?", (signature,)
                            )
                            conn.execute(
                                """INSERT OR REPLACE INTO vector_failures
                                   SELECT * FROM failures_build WHERE signature=?""",
                                (signature,),
                            )
                            conn.execute(
                                """UPDATE vector_sets SET status='partial', updated_at=?, note=?,
                                   generation=?, expected_chunks=?, valid_chunks=?, failed_chunks=?,
                                   failure_reason='' WHERE signature=?""",
                                (
                                    now, f"chunks={expected};valid={valid};failed={failure_count}",
                                    generation, expected, valid, failure_count, signature,
                                ),
                            )
                else:
                    if not was_active_complete:
                        conn.execute("DELETE FROM vectors WHERE signature=?", (signature,))
                        conn.execute(
                            """INSERT OR REPLACE INTO vectors
                               SELECT * FROM vectors_build WHERE signature=?""",
                            (signature,),
                        )
                        conn.execute(
                            "DELETE FROM vector_failures WHERE signature=?", (signature,)
                        )
                        conn.execute(
                            """INSERT OR REPLACE INTO vector_failures
                               SELECT * FROM failures_build WHERE signature=?""",
                            (signature,),
                        )
                        conn.execute(
                            """UPDATE vector_sets SET status=?, updated_at=?, note=?,
                               generation=?, expected_chunks=?, valid_chunks=?, failed_chunks=?,
                               failure_reason='' WHERE signature=?""",
                            (
                                state, now, f"chunks={expected};valid={valid};failed={failure_count}",
                                generation, expected, valid, failure_count, signature,
                            ),
                        )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                _drop_staging(conn)
            active_row = conn.execute(
                "SELECT signature FROM vector_sets WHERE active=1 ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            return {
                "state": state,
                "signature": signature,
                "active_signature": active_row["signature"] if active_row else None,
                "expected_chunks": expected,
                "valid_chunks": valid,
                "present_chunks": present,
                "encoded": encoded,
                "reused": reused,
                "failed": failure_count,
                "missing_fragments": missing_fragments,
                "seconds": time.perf_counter() - started,
                "batches": fts_batches,
            }
        except Exception as exc:
            try:
                _drop_staging(conn)
                if not was_active_complete:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        """UPDATE vector_sets SET status='failed', updated_at=?, note=?,
                           failure_reason=?, failed_chunks=CASE WHEN failed_chunks>0 THEN failed_chunks ELSE ? END
                           WHERE signature=?""",
                        (ki.now(), str(exc)[:300], str(exc)[:300], failures, signature),
                    )
                    conn.execute("COMMIT")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()


def activate_vector_set(store, signature):
    with ki.maintenance_lock(store):
        return _activate_vector_set(store, signature)


def _activate_vector_set(store, signature):
    conn = ki._open_existing_rw(store)
    try:
        ensure_schema(conn)
        manifest = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
        if manifest is None or manifest["active_generation"] is None:
            raise BoardError("knowledge_unavailable", "索引尚未完成", 409)
        row = conn.execute("SELECT * FROM vector_sets WHERE signature=?", (signature,)).fetchone()
        if row is None:
            raise BoardError("vector_missing", "指定的向量代次不存在", 404)
        if row["status"] != "complete":
            raise BoardError("vector_incomplete", "向量代次尚未完整，不能切换", 409)
        if "generation" not in row.keys() or row["generation"] != manifest["active_generation"]:
            raise BoardError("vector_stale", "向量代次不属于当前索引，请重新构建向量", 409)
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("UPDATE vector_sets SET active=0 WHERE signature<>?", (signature,))
            conn.execute("UPDATE vector_sets SET active=1, updated_at=? WHERE signature=?", (ki.now(), signature))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return vector_status(store, signature=signature)
    finally:
        conn.close()


def _active_vector_row(conn, encoder=None, signature=None):
    if signature is not None:
        row = conn.execute("SELECT * FROM vector_sets WHERE signature=?", (signature,)).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM vector_sets WHERE active=1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
    if row is None:
        raise BoardError("vector_missing", "没有可用的向量代次，请先生成向量", 404)
    if encoder is not None and (
        row["dim"] != encoder.dim
        or row["family"] != encoder.family
        or row["model_version"] != encoder.model_version
        or row["candidate"] != encoder.key
    ):
        raise BoardError("vector_incompatible", "查询模型与向量代次不兼容", 409)
    return row


def _local_scan(conn, generation, row, query_vector, dim, limit, block_size):
    scan_started = time.perf_counter()
    read_seconds = 0.0
    dot_seconds = 0.0
    cursor = conn.execute(
        """SELECT v.vector,v.object_key,v.fragment_key,v.chunk_index,v.start,v.end,
                  v.tokens
           FROM vectors v JOIN fragments f
             ON f.generation=? AND f.fragment_key=v.fragment_key AND f.content_digest=v.text_digest
           WHERE v.signature=?""",
        (generation, row["signature"]),
    )
    best = []
    skipped = 0
    valid_count = 0
    while True:
        fetch_started = time.perf_counter()
        block = cursor.fetchmany(block_size)
        read_seconds += time.perf_counter() - fetch_started
        if not block:
            break
        dot_started = time.perf_counter()
        entries = []
        for item in block:
            blob = item[0]
            if not isinstance(blob, (bytes, bytearray, memoryview)) or len(blob) != dim * 4:
                skipped += 1
                continue
            values = struct.unpack(f"<{dim}f", bytes(blob))
            norm = math.sqrt(math.fsum(value * value for value in values))
            if not math.isfinite(norm) or norm <= 0 or abs(norm - 1.0) > 1e-3:
                skipped += 1
                continue
            valid_count += 1
            score = math.fsum(a * b for a, b in zip(values, query_vector))
            entries.append((-score, item[1], item[2], item[3], item[4], item[5], item[6]))
        dot_seconds += time.perf_counter() - dot_started
        entries.sort()
        best.extend(entries[:limit])
    best.sort()
    hits = []
    for rank, entry in enumerate(best[:limit], 1):
        neg_score, object_key, fragment_key, chunk_index, start, end, tokens = entry
        meta_row = conn.execute(
            "SELECT meta_json FROM vectors WHERE signature=? AND fragment_key=? AND chunk_index=?",
            (row["signature"], fragment_key, chunk_index),
        ).fetchone()
        meta = json.loads(meta_row["meta_json"] or "{}") if meta_row else {}
        hits.append(
            {
                "object_key": object_key,
                "fragment_key": fragment_key,
                "chunk_index": chunk_index,
                "score": -neg_score,
                "start": start,
                "end": end,
                "tokens": tokens,
                "meta": meta,
                "rank": rank,
            }
        )
    return hits, skipped, valid_count, time.perf_counter() - scan_started, read_seconds, dot_seconds


def search_vectors(store, encoder, query, *, limit=20, prefix=False, signature=None, block_size=4096):
    if type(limit) is not int or limit < 1:
        raise BoardError("limit", "结果数量须为正整数", 422)
    if hasattr(encoder, "remote_search"):
        return encoder.remote_search(
            store, query, limit=limit, prefix=prefix, signature=signature
        )
    started = time.perf_counter()
    query_array, used_prefix = encoder.encode_queries([query], prefix=prefix)
    query_vector = _vector_values(query_array[0])
    ok, reason = _valid_values(query_vector, encoder.dim)
    if not ok:
        raise BoardError("vector_query_invalid", "查询向量无效：" + reason, 422)
    encode_seconds = time.perf_counter() - started
    conn, st = ki._open_search(store)
    try:
        if st.get("state") != "complete":
            raise BoardError("knowledge_unavailable", st.get("reason") or "知识索引不完整", 409)
        try:
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vector_sets'"
            ).fetchone()
        except sqlite3.Error as exc:
            raise BoardError("knowledge_unavailable", "索引不可用：" + str(exc), 503) from exc
        if table is None:
            raise BoardError("vector_missing", "尚未生成向量", 404)
        generation = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()[0]
        if generation is None:
            raise BoardError("knowledge_unavailable", "索引尚未完成", 409)
        row = _active_vector_row(conn, encoder=encoder, signature=signature)
        if row["status"] != "complete":
            raise BoardError("vector_incomplete", "向量代次尚未完整，不能用于检索", 409)
        if "generation" not in row.keys() or row["generation"] != generation:
            raise BoardError("vector_stale", "向量代次不属于当前索引，请重新构建向量", 409)
        dim = row["dim"]
        hits, skipped, valid_count, scan_seconds, read_seconds, dot_seconds = _local_scan(
            conn, generation, row, query_vector, dim, limit, block_size
        )
        return {
            "signature": row["signature"],
            "hits": hits,
            "skipped_invalid": skipped,
            "encode_seconds": encode_seconds,
            "scan_seconds": scan_seconds,
            "read_seconds": read_seconds,
            "dot_seconds": dot_seconds,
            "query_prefix_used": used_prefix[0],
            "candidates": valid_count,
        }
    finally:
        conn.close()


def _row_value(row, name, default=None):
    try:
        keys = row.keys()
    except AttributeError:
        return default
    return row[name] if name in keys else default


def recover_building(store):
    """Recover vector sets left in building state after a crash (call under maintenance lock)."""
    path = ki.index_path(store)
    if not path.is_file():
        return 0
    try:
        conn = ki._open_existing_rw(store)
    except BoardError:
        return 0
    try:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                "SELECT signature FROM vector_sets WHERE status='building'"
            ).fetchall()
            recovered = 0
            for row in rows:
                signature = row["signature"]
                count = conn.execute(
                    "SELECT COUNT(*) FROM vectors WHERE signature=?", (signature,)
                ).fetchone()[0]
                state = "partial" if count else "failed"
                reason = "上次向量构建中断，请重新构建或继续"
                conn.execute(
                    """UPDATE vector_sets SET status=?, updated_at=?, note=?,
                       failure_reason=?, failed_chunks=CASE WHEN failed_chunks>0 THEN failed_chunks ELSE 1 END
                       WHERE signature=?""",
                    (state, ki.now(), reason, reason, signature),
                )
                recovered += 1
            conn.execute("COMMIT")
            return recovered
        except Exception:
            conn.execute("ROLLBACK")
            raise
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def vector_status(store, *, signature=None):
    path = ki.index_path(store)
    if not path.is_file():
        return {"active_signature": None, "sets": [], "state": "missing"}
    try:
        conn = ki._connect_index(path, readonly=True)
    except sqlite3.Error:
        return {"active_signature": None, "sets": [], "state": "unavailable"}
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vector_sets'"
        ).fetchone()
        if table is None:
            return {"active_signature": None, "sets": [], "state": "missing"}
        current_generation = None
        try:
            manifest = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
            current_generation = manifest["active_generation"] if manifest else None
        except sqlite3.Error:
            current_generation = None
        sets = [
            {
                "signature": row["signature"],
                "candidate": row["candidate"],
                "family": row["family"],
                "model_version": row["model_version"],
                "dim": row["dim"],
                "quant": row["quant"],
                "status": row["status"],
                "active": bool(row["active"]),
                "chunk_tokens": row["chunk_tokens"],
                "overlap_tokens": row["overlap_tokens"],
                "max_tokens": row["max_tokens"],
                "note": row["note"],
                "generation": _row_value(row, "generation"),
                "expected_chunks": _row_value(row, "expected_chunks", 0) or 0,
                "valid_chunks": _row_value(row, "valid_chunks", 0) or 0,
                "failed_chunks": _row_value(row, "failed_chunks", 0) or 0,
                "failure_reason": _row_value(row, "failure_reason", "") or "",
                "matches_generation": (
                    "generation" in row.keys() and row["generation"] == current_generation
                ),
            }
            for row in conn.execute("SELECT * FROM vector_sets ORDER BY created_at,signature")
            if signature is None or row["signature"] == signature
        ]
        active = next((item["signature"] for item in sets if item["active"]), None)
        if signature is not None:
            active = signature
        active_set = next((item for item in sets if item["signature"] == active), None)
        failures = conn.execute(
            "SELECT COUNT(*) FROM vector_failures WHERE signature=?",
            (active,),
        ).fetchone()[0] if active else 0
        vectors = conn.execute(
            "SELECT COUNT(*) FROM vectors WHERE signature=?", (active,)
        ).fetchone()[0] if active else 0
        return {
            "active_signature": active,
            "sets": sets,
            "vectors": vectors,
            "failures": failures,
            "state": active_set["status"] if active_set else "missing",
            "generation": current_generation,
            "matches_generation": bool(active_set and active_set["matches_generation"]),
            "expected_chunks": active_set["expected_chunks"] if active_set else 0,
            "valid_chunks": active_set["valid_chunks"] if active_set else 0,
            "failed_chunks": active_set["failed_chunks"] if active_set else 0,
            "failure_reason": active_set["failure_reason"] if active_set else "",
            "progress": (
                {
                    "valid": active_set["valid_chunks"],
                    "expected": active_set["expected_chunks"],
                    "failed": active_set["failed_chunks"],
                }
                if active_set and active_set["status"] == "building"
                else None
            ),
            "complete": bool(
                active_set
                and active_set["status"] == "complete"
                and active_set["matches_generation"]
            ),
        }
    finally:
        conn.close()

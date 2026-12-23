"""Isolated local vector worker: model loading, encoding, chunking and vector scan.

Runs under a dedicated interpreter that owns NumPy/FastEmbed/ONNX Runtime. The web
process communicates over bounded UTF-8 JSON lines on stdin/stdout.
"""

from __future__ import annotations

import importlib.metadata
import json
import math
import os
import sqlite3
import sys
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import knowledge_chunking  # noqa: E402
from app import knowledge_models as km  # noqa: E402
from app.domain.checks import BoardError  # noqa: E402
from app.knowledge_assets import ASSETS  # noqa: E402

PROTOCOL = 1
MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
MAX_TEXTS = 128
MAX_TEXT_CHARS = 20_000
MAX_TOTAL_CHARS = 2_000_000
REQUIRED_DEPS = ("numpy", "tokenizers", "onnxruntime", "fastembed")

CONFIG = {
    "model_root": "",
    "allow_workspace": False,
    "threads": 4,
    "batch_size": 16,
    "max_batch_tokens": 2048,
    "cache_dir": "",
}
STARTED_AT = datetime.now(UTC).isoformat(timespec="seconds")
LOADED = set()
PRECHECK = {}
STATE_LOCK = threading.Lock()
WRITE_LOCK = threading.Lock()


class Cancelled(Exception):
    pass


class WorkerFailure(Exception):
    def __init__(self, code, message, status=503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def send(message):
    raw = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    with WRITE_LOCK:
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()


def fail(request_id, code, message, status=503):
    send({"id": request_id, "ok": False, "error": {"code": code, "message": message, "status": status}})


def ok(request_id, result):
    send({"id": request_id, "ok": True, "result": result})


def _cancel_predicate(cancel):
    if cancel is None:
        return None
    if hasattr(cancel, "is_set"):
        return cancel.is_set
    if callable(cancel):
        return cancel
    return lambda: bool(cancel)


def _check_cancel(cancel):
    predicate = _cancel_predicate(cancel)
    if predicate is not None and predicate():
        raise Cancelled()


def _model_root():
    override = str(CONFIG.get("model_root") or "").strip()
    if override:
        if CONFIG.get("allow_workspace"):
            os.environ["TM_BOARD_MODEL_ROOT_ALLOW_WORKSPACE"] = "1"
        return Path(override).expanduser().absolute()
    return None


def load_model(name):
    if not isinstance(name, str) or not (1 <= len(name) <= 64):
        raise WorkerFailure("bad_fields", "模型名称无效", 422)
    encoder = km.load_encoder(
        name,
        root=_model_root(),
        threads=int(CONFIG.get("threads") or 4),
        batch_size=int(CONFIG.get("batch_size") or 16),
        max_batch_tokens=int(CONFIG.get("max_batch_tokens") or 2048),
        cache_dir=CONFIG.get("cache_dir") or None,
    )
    with STATE_LOCK:
        LOADED.add(encoder.key)
    return encoder


def _texts(params):
    texts = params.get("texts")
    if not isinstance(texts, list) or not (1 <= len(texts) <= MAX_TEXTS):
        raise WorkerFailure("bad_fields", "文本列表无效或超过上限", 422)
    total = 0
    for text in texts:
        if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
            raise WorkerFailure("bad_fields", "文本内容无效或过长", 422)
        total += len(text)
    if total > MAX_TOTAL_CHARS:
        raise WorkerFailure("vector_limit", "文本总长度超过上限", 413)
    return texts


def _as_rows(value):
    if hasattr(value, "tolist"):
        value = value.tolist()
    return value


def _check_matrix(value, expected_count, expected_dim):
    rows = _as_rows(value)
    if not isinstance(rows, list) or len(rows) != expected_count:
        raise WorkerFailure("worker_error", "语义工作进程输出形状异常", 502)
    result = []
    for row in rows:
        if hasattr(row, "tolist"):
            row = row.tolist()
        if not isinstance(row, list) or len(row) != expected_dim:
            raise WorkerFailure("worker_error", "语义工作进程输出维度异常", 502)
        values = []
        for item in row:
            number = float(item)
            if not math.isfinite(number):
                raise WorkerFailure("worker_error", "语义工作进程输出非法数值", 502)
            values.append(number)
        result.append(values)
    return result


def command_hello(params):
    global CONFIG
    config = params.get("config")
    if isinstance(config, dict):
        for key in CONFIG:
            if key in config:
                CONFIG[key] = config[key]
    if params.get("protocol") != PROTOCOL:
        raise WorkerFailure("vector_protocol", "协议版本不匹配", 422)
    models = {}
    roles = ASSETS.get("model_roles") or {}
    for name in km.retrieval_candidates():
        spec = ASSETS["models"].get(name, {})
        models[name] = {
            "role": roles.get(name, ""),
            "family": spec.get("family", ""),
            "dim": spec.get("dim", 0),
            "quant": spec.get("quant", ""),
            "max_tokens": spec.get("max_tokens", 0),
        }
    deps = {}
    for name in REQUIRED_DEPS:
        try:
            deps[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            deps[name] = ""
    _start_precheck()
    return {
        "protocol": PROTOCOL,
        "manifest": ASSETS.get("strategy", ""),
        "pid": os.getpid(),
        "started_at": STARTED_AT,
        "model_roles": roles,
        "models": models,
        "deps": deps,
        "runtime": list(km.retrieval_candidates()),
    }


def _start_precheck():
    def run():
        root = _model_root()
        for name in km.retrieval_candidates():
            try:
                km.quick_verify(name, root=root)
                km.verify_model(name, root=root)
                with STATE_LOCK:
                    PRECHECK[name] = {"ok": True, "reason": ""}
            except Exception as exc:  # noqa: BLE001 - precheck reports status only
                message = getattr(exc, "message", "") or "模型校验失败"
                with STATE_LOCK:
                    PRECHECK[name] = {"ok": False, "reason": message[:200]}

    threading.Thread(target=run, name="vector-precheck", daemon=True).start()


def command_encode_documents(params, cancel):
    encoder = load_model(params.get("model"))
    texts = _texts(params)
    _check_cancel(cancel)
    batch_size = params.get("batch_size")
    if batch_size is not None and (type(batch_size) is not int or not 1 <= batch_size <= 256):
        raise WorkerFailure("bad_fields", "批量大小无效", 422)
    rows = encoder.encode_documents(
        texts,
        batch_size=batch_size,
        cancel=_cancel_predicate(cancel),
    )
    return {"vectors": _check_matrix(rows, len(texts), encoder.dim)}


def command_encode_queries(params, cancel):
    encoder = load_model(params.get("model"))
    texts = _texts(params)
    _check_cancel(cancel)
    prefix = params.get("prefix") is True
    short_limit = params.get("short_limit_chars", 40)
    if type(short_limit) is not int or not 0 <= short_limit <= 500:
        raise WorkerFailure("bad_fields", "前缀长度上限无效", 422)
    rows, used = encoder.encode_queries(
        texts,
        prefix=prefix,
        short_limit_chars=short_limit,
        cancel=_cancel_predicate(cancel),
    )
    return {
        "vectors": _check_matrix(rows, len(texts), encoder.dim),
        "prefixed": [bool(item) for item in used],
    }


def command_token_count(params, cancel):
    encoder = load_model(params.get("model"))
    texts = _texts(params)
    _check_cancel(cancel)
    return {"counts": [encoder.token_count(text) for text in texts]}


def command_encode_offsets(params, cancel):
    encoder = load_model(params.get("model"))
    text = params.get("text")
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        raise WorkerFailure("bad_fields", "文本内容无效或过长", 422)
    _check_cancel(cancel)
    ids, offsets = encoder.encode_offsets(text)
    return {"ids": list(ids), "offsets": [[int(start), int(end)] for start, end in offsets]}


def command_chunk_fragment(params, cancel):
    encoder = load_model(params.get("model"))
    fragment = params.get("fragment")
    object_row = params.get("object_row")
    if not isinstance(fragment, dict) or not isinstance(object_row, dict):
        raise WorkerFailure("bad_fields", "分块输入无效", 422)
    _check_cancel(cancel)
    chunk_tokens = params.get("chunk_tokens", 300)
    overlap_tokens = params.get("overlap_tokens", 40)
    max_tokens = params.get("max_tokens", 512)
    if not all(type(value) is int for value in (chunk_tokens, overlap_tokens, max_tokens)):
        raise WorkerFailure("bad_fields", "分块参数无效", 422)
    chunks = knowledge_chunking.chunk_fragment(
        encoder,
        fragment,
        object_row,
        chunk_tokens=chunk_tokens,
        overlap_tokens=overlap_tokens,
        max_tokens=max_tokens,
    )
    _check_cancel(cancel)
    return {"chunks": chunks}


def command_search(params, cancel):
    import numpy as np

    encoder = load_model(params.get("model"))
    query = params.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_TEXT_CHARS:
        raise WorkerFailure("bad_fields", "查询内容无效或过长", 422)
    limit = params.get("limit", 20)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise WorkerFailure("limit", "结果数量须为正整数", 422)
    prefix = params.get("prefix") is True
    signature = params.get("signature")
    if signature is not None and not isinstance(signature, str):
        raise WorkerFailure("bad_fields", "向量代次无效", 422)
    index_path = params.get("index_path")
    if not isinstance(index_path, str) or not (1 <= len(index_path) <= 4096):
        raise WorkerFailure("bad_fields", "索引路径无效", 422)
    path = Path(index_path)
    if path.is_symlink() or not path.is_file():
        raise WorkerFailure("vector_missing", "索引文件不存在", 404)
    _check_cancel(cancel)
    started = time.perf_counter()
    query_array, used_prefix = encoder.encode_queries(
        [query], prefix=prefix, cancel=_cancel_predicate(cancel)
    )
    query_vector = np.asarray(query_array[0], dtype=np.float32)
    norm = float(np.linalg.norm(query_vector))
    if (
        query_vector.shape != (encoder.dim,)
        or not np.isfinite(query_vector).all()
        or not math.isfinite(norm)
        or norm == 0.0
        or abs(norm - 1.0) > 1e-4
    ):
        raise WorkerFailure("vector_query_invalid", "查询向量无效", 422)
    encode_seconds = time.perf_counter() - started
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=3000")
        manifest = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
        if manifest is None or manifest["active_generation"] is None:
            raise WorkerFailure("knowledge_unavailable", "索引尚未完成", 409)
        generation = manifest["active_generation"]
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vector_sets'"
        ).fetchone()
        if table is None:
            raise WorkerFailure("vector_missing", "尚未生成向量", 404)
        if signature is not None:
            row = conn.execute("SELECT * FROM vector_sets WHERE signature=?", (signature,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM vector_sets WHERE active=1 ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            raise WorkerFailure("vector_missing", "没有可用的向量代次，请先生成向量", 404)
        if (
            row["dim"] != encoder.dim
            or row["family"] != encoder.family
            or row["model_version"] != encoder.model_version
            or row["candidate"] != encoder.key
        ):
            raise WorkerFailure("vector_incompatible", "查询模型与向量代次不兼容", 409)
        if row["status"] != "complete":
            raise WorkerFailure("vector_incomplete", "向量代次尚未完整，不能用于检索", 409)
        keys = row.keys()
        if "generation" not in keys or row["generation"] != generation:
            raise WorkerFailure("vector_stale", "向量代次不属于当前索引，请重新构建向量", 409)
        dim = row["dim"]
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
        block_size = 4096
        while True:
            _check_cancel(cancel)
            fetch_started = time.perf_counter()
            block = cursor.fetchmany(block_size)
            read_seconds += time.perf_counter() - fetch_started
            if not block:
                break
            dot_started = time.perf_counter()
            keep = [
                item for item in block
                if isinstance(item[0], (bytes, bytearray, memoryview)) and len(item[0]) == dim * 4
            ]
            skipped += len(block) - len(keep)
            if not keep:
                dot_seconds += time.perf_counter() - dot_started
                continue
            matrix = np.frombuffer(
                b"".join(item[0] for item in keep), dtype="<f4"
            ).reshape(len(keep), dim).astype(np.float32, copy=False)
            norms = np.linalg.norm(matrix, axis=1)
            valid = (
                np.isfinite(matrix).all(axis=1)
                & np.isfinite(norms)
                & (norms > 0)
                & (np.abs(norms - 1.0) <= 1e-3)
            )
            if not valid.any():
                skipped += len(keep)
                dot_seconds += time.perf_counter() - dot_started
                continue
            if not valid.all():
                skipped += int((~valid).sum())
                keep = [item for item, ok in zip(keep, valid) if ok]
                matrix = matrix[valid]
            valid_count += len(keep)
            block_scores = matrix @ query_vector
            dot_seconds += time.perf_counter() - dot_started
            entries = [
                (-float(block_scores[index]), item[1], item[2], item[3], item[4], item[5], item[6])
                for index, item in enumerate(keep)
            ]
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
        return {
            "signature": row["signature"],
            "hits": hits,
            "skipped_invalid": skipped,
            "encode_seconds": encode_seconds,
            "scan_seconds": time.perf_counter() - scan_started,
            "read_seconds": read_seconds,
            "dot_seconds": dot_seconds,
            "query_prefix_used": bool(used_prefix[0]),
            "candidates": valid_count,
        }
    finally:
        conn.close()


def command_health(params):
    with STATE_LOCK:
        return {
            "pid": os.getpid(),
            "started_at": STARTED_AT,
            "loaded": sorted(LOADED),
            "precheck": dict(PRECHECK),
        }


def command_release_models(params):
    km.clear_encoder_cache()
    with STATE_LOCK:
        LOADED.clear()
    return {"released": True}


COMMANDS = {
    "hello": lambda params, cancel: command_hello(params),
    "encode_documents": command_encode_documents,
    "encode_queries": command_encode_queries,
    "token_count": command_token_count,
    "encode_offsets": command_encode_offsets,
    "chunk_fragment": command_chunk_fragment,
    "search": command_search,
    "health": lambda params, cancel: command_health(params),
    "release_models": lambda params, cancel: command_release_models(params),
}


def process(job):
    request_id = job["id"]
    params = job["params"]
    cancel = job["cancel"]
    cmd = params.get("cmd")
    if cmd not in COMMANDS:
        fail(request_id, "bad_command", "未知语义工作进程命令", 422)
        return
    try:
        predicate = _cancel_predicate(cancel)
        if predicate is not None and predicate():
            raise Cancelled()
        result = COMMANDS[cmd](params, cancel)
        if predicate is not None and predicate() and cmd not in ("hello", "health", "release_models"):
            raise Cancelled()
        ok(request_id, result)
    except Cancelled:
        fail(request_id, "cancelled", "已取消", 409)
    except WorkerFailure as exc:
        fail(request_id, exc.code, exc.message, exc.status)
    except km.ModelError as exc:
        fail(request_id, exc.code, exc.message, exc.status)
    except BoardError as exc:
        fail(request_id, exc.code, exc.message, exc.status)
    except Exception as exc:  # noqa: BLE001 - never leak paths or payloads
        fail(request_id, "worker_error", "语义工作进程内部错误：" + type(exc).__name__, 500)


def main():
    queue = deque()
    lock = threading.Lock()
    state = {"current": None, "running": False}

    def runner():
        while True:
            with lock:
                if not queue:
                    state["current"] = None
                    state["running"] = False
                    return
                job = queue.popleft()
                state["current"] = job
            process(job)

    while True:
        line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST:
            break
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if not isinstance(message, dict):
            continue
        cmd = message.get("cmd")
        request_id = message.get("id")
        if cmd == "cancel":
            target = message.get("target")
            with lock:
                current = state.get("current")
                if current is not None and current["id"] == target:
                    current["cancel"].set()
                for job in queue:
                    if job["id"] == target:
                        job["cancel"].set()
            if request_id is not None:
                ok(request_id, {"cancelled": target})
            continue
        if cmd == "exit":
            if request_id is not None:
                ok(request_id, {"exiting": True})
            break
        job = {"id": request_id, "params": message, "cancel": threading.Event()}
        with lock:
            queue.append(job)
            if not state["running"]:
                state["running"] = True
                threading.Thread(target=runner, name="vector-job", daemon=True).start()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

"""Offline model verification, on-demand encoders and isolation helpers (M2)."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from app.domain.checks import BoardError
from app.knowledge_assets import ASSETS as ASSET_MANIFEST
from app.platform_fs import PROTECTED_TREE, WINDOWS, reject_windows_links, require_private

_ASSETS = None
_CACHE = {}
_CACHE_LOCK = threading.Lock()
_MAX_ENCODERS = 2
_VERIFIED = set()
_REQUIRED_DEPS = ("numpy", "tokenizers", "onnxruntime", "fastembed")


class ModelError(BoardError):
    def __init__(self, code, message, status=503):
        super().__init__(code, message, status)


def assets():
    global _ASSETS
    if _ASSETS is None:
        _ASSETS = ASSET_MANIFEST
    return _ASSETS


def _state_root(create=False):
    if WINDOWS:
        state = Path(os.environ.get("LOCALAPPDATA", ""))
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    folder = state / "tm-board"
    if not folder.is_absolute() or ".." in folder.parts or folder.is_relative_to(PROTECTED_TREE):
        raise ModelError("model_path", "模型目录须位于用户私有状态目录，不能位于项目目录")
    reject_windows_links(folder)
    if not WINDOWS and any(part.is_symlink() for part in (*folder.parents, folder)):
        raise ModelError("model_path", "模型目录不能使用符号链接")
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        folder.lstat()
    except FileNotFoundError:
        if create:
            raise
    else:
        try:
            require_private(folder, directory=True)
        except PermissionError as exc:
            raise ModelError("model_path", str(exc) or "模型目录权限不安全") from None
    return folder


def model_root(create=False):
    override = os.environ.get("TM_BOARD_MODEL_ROOT", "").strip()
    if override:
        root = Path(override).expanduser().absolute()
        if ".." in root.parts or (
            root.is_relative_to(PROTECTED_TREE)
            and not os.environ.get("TM_BOARD_MODEL_ROOT_ALLOW_WORKSPACE")
        ):
            raise ModelError("model_path", "模型目录不能位于项目目录")
        reject_windows_links(root)
        if not WINDOWS and any(part.is_symlink() for part in (*root.parents, root)):
            raise ModelError("model_path", "模型目录不能使用符号链接")
        if create:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.exists():
            try:
                require_private(root, directory=True)
            except PermissionError as exc:
                raise ModelError("model_path", str(exc) or "模型目录权限不安全") from None
        return root
    return _state_root(create=create) / "models"


def resolve_spec(name):
    data = assets()
    key = data["runtime"].get(name, data["references"].get(name, name))
    if key not in data["models"]:
        raise ModelError("model_unknown", f"未知模型：{name}", 422)
    return key, data["models"][key]


def model_directory(name, root=None):
    key, spec = resolve_spec(name)
    base = Path(root) if root is not None else model_root()
    return base / spec["directory"]


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _check_directory(path):
    if path.is_symlink():
        raise ModelError("model_path", "模型目录不能使用符号链接")
    reject_windows_links(path)
    if not path.is_dir():
        raise ModelError("model_missing", "模型目录不存在，请按离线资源清单准备文件")
    info = path.lstat()
    if WINDOWS:
        require_private(path, directory=True)
    elif info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ModelError("model_path", "模型目录权限须为当前用户私有且不可被组或其他用户写入")
    for parent in path.parents:
        if parent.is_symlink():
            raise ModelError("model_path", "模型目录上级不能使用符号链接")


def verify_model(name, root=None, *, files=True):
    key, spec = resolve_spec(name)
    directory = model_directory(key, root)
    _check_directory(directory)
    checked = []
    if files:
        for relative, expected in spec["files"].items():
            path = directory / relative
            if path.is_symlink():
                raise ModelError("model_corrupt", f"{key} 文件不能是链接：{relative}")
            if not path.is_file():
                raise ModelError("model_missing", f"{key} 缺少文件：{relative}")
            info = path.lstat()
            if info.st_size != expected["size"]:
                raise ModelError("model_corrupt", f"{key} 文件大小不符：{relative}")
            if _sha256(path) != expected["sha256"]:
                raise ModelError("model_corrupt", f"{key} 文件校验值不符：{relative}")
            checked.append(relative)
    return {"key": key, "directory": str(directory), "spec": spec, "files": checked}


def dependency_status():
    missing = [name for name in _REQUIRED_DEPS if importlib.util.find_spec(name) is None]
    return {"ok": not missing, "missing": missing}


def quick_verify(name, root=None):
    key, spec = resolve_spec(name)
    directory = model_directory(key, root)
    _check_directory(directory)
    for relative, expected in spec["files"].items():
        path = directory / relative
        if path.is_symlink() or not path.is_file() or path.stat().st_size != expected["size"]:
            raise ModelError("model_missing", f"{key} 缺少或不完整：{relative}")
    return True


def retrieval_candidates():
    order = assets().get("retrieval_order") or ["small-int8", "small-qdrant"]
    return [name for name in order if name in assets()["models"]]


def _worker_status():
    try:
        from app import vector_client

        return vector_client.status()
    except Exception:  # noqa: BLE001 - worker status is optional
        return {"state": "unavailable", "available": False, "reason": "向量工作进程状态不可用"}


def component_status(root=None):
    disabled = os.environ.get("TM_BOARD_KNOWLEDGE_SEMANTIC", "1").strip() == "0"
    local_deps = dependency_status()
    worker = _worker_status()
    deps = dict(local_deps)
    if worker.get("available"):
        deps = {"ok": True, "missing": [], "source": "worker"}
    elif local_deps.get("ok"):
        deps["source"] = "local"
    roles = assets().get("model_roles") or {}
    if disabled:
        return {
            "enabled": False, "available": False, "reason": "本地语义检索组件已停用",
            "dependencies": deps, "models": {}, "model_roles": roles, "worker": worker,
        }
    if not deps["ok"]:
        return {
            "enabled": True, "available": False,
            "reason": "未安装本地语义检索组件：" + "、".join(local_deps["missing"]),
            "dependencies": deps, "models": {}, "model_roles": roles, "worker": worker,
        }
    models = {}
    for name in retrieval_candidates():
        try:
            quick_verify(name, root=root)
            models[name] = {"ok": True, "reason": "", "role": roles.get(name, "")}
        except ModelError as exc:
            models[name] = {"ok": False, "reason": exc.message, "role": roles.get(name, "")}
    available = any(item["ok"] for item in models.values())
    reason = "" if available else "缺少本地语义模型文件，请按离线资源清单准备"
    return {
        "enabled": True, "available": available, "reason": reason,
        "dependencies": deps, "models": models, "model_roles": roles, "worker": worker,
    }


@contextmanager
def offline_environment():
    keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")
    saved = {key: os.environ.get(key) for key in keys}
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class BaseEncoder:
    family = ""
    key = ""
    dim = 0
    max_tokens = 512
    pooling = "cls"
    normalize = "l2"
    quant = "fp32"
    doc_template = ""

    def __init__(self, key, spec, directory, *, threads=4, batch_size=16, max_batch_tokens=2048, cache_dir=None):
        import tokenizers

        self.key = key
        self.spec = spec
        self.directory = Path(directory)
        self.family = spec["family"]
        self.dim = spec["dim"]
        self.max_tokens = spec["max_tokens"]
        self.pooling = spec["pooling"]
        self.normalize = spec["normalize"]
        self.quant = spec.get("quant", "fp32")
        self.model_version = f"{spec['repo']}@{spec['revision']}"
        self.doc_template = assets()["doc_template"]
        self.threads = threads
        self.batch_size = batch_size
        self.max_batch_tokens = max_batch_tokens
        self.cache_dir = cache_dir
        self.load_seconds = 0.0
        self.last_stats = {}
        self._tokenizer = tokenizers.Tokenizer.from_file(str(self.directory / spec["tokenizer_file"]))
        self._tokenizer.no_padding()
        self._tokenizer.no_truncation()
        self._loaded = False
        self._lock = threading.RLock()

    @property
    def tokenizer(self):
        return self._tokenizer

    def token_ids(self, text, *, add_special_tokens=True):
        return self._tokenizer.encode(text, add_special_tokens=add_special_tokens).ids

    def token_count(self, text):
        return len(self.token_ids(text, add_special_tokens=True))

    def encode_offsets(self, text):
        encoding = self._tokenizer.encode(text, add_special_tokens=False)
        return encoding.ids, encoding.offsets

    def _check_texts(self, texts):
        values = list(texts)
        for index, text in enumerate(values):
            if not isinstance(text, str) or not text.strip():
                raise ModelError("model_invalid_input", f"第 {index + 1} 条文本为空", 422)
            count = self.token_count(text)
            if count > self.max_tokens:
                raise ModelError(
                    "model_too_long",
                    f"第 {index + 1} 条输入 {count} tokens，超过 {self.max_tokens}，请先切分",
                    422,
                )
        return values

    def load(self):
        raise NotImplementedError

    def _encode_documents(self, texts, batch_size, cancel=None):
        raise NotImplementedError

    def encode_documents(self, texts, batch_size=None, cancel=None):
        import numpy as np

        values = self._check_texts(texts)
        if not values:
            return np.zeros((0, self.dim), dtype=np.float32)
        size = int(batch_size or self.batch_size)
        started = time.perf_counter()
        with self._lock:
            self.load()
            if cancel is not None and cancel():
                raise ModelError("cancelled", "已取消", 409)
            vectors = self._encode_documents(values, size, cancel=cancel)
        elapsed = time.perf_counter() - started
        array = np.asarray(vectors, dtype=np.float32)
        if array.ndim != 2 or array.shape != (len(values), self.dim):
            raise ModelError("model_invalid_output", f"输出维度不符：{array.shape}")
        if not np.isfinite(array).all():
            raise ModelError("model_invalid_output", "输出含非法数值")
        self.last_stats = {
            "count": len(values),
            "batch_size": size,
            "max_batch_tokens": self.max_batch_tokens,
            "seconds": elapsed,
        }
        return array

    def encode_queries(self, texts, *, prefix=False, short_limit_chars=40, batch_size=None, cancel=None):
        values = list(texts)
        prefix_text = assets()["query_prefix"]
        used_prefix = []
        prepared = []
        for text in values:
            apply_prefix = bool(prefix) and len(str(text).strip()) <= short_limit_chars
            used_prefix.append(apply_prefix)
            prepared.append(prefix_text + text if apply_prefix else text)
        array = self.encode_documents(prepared, batch_size=batch_size, cancel=cancel)
        self.last_stats = {**self.last_stats, "query_prefix": bool(prefix), "prefixed": sum(used_prefix)}
        return array, used_prefix

    def query_prefix(self):
        return assets()["query_prefix"]


class FastEmbedEncoder(BaseEncoder):
    def __init__(self, key, spec, directory, **kwargs):
        super().__init__(key, spec, directory, **kwargs)
        self._model = None

    def load(self):
        if self._loaded:
            return self
        started = time.perf_counter()
        from fastembed import TextEmbedding

        with offline_environment():
            self._model = TextEmbedding(
                model_name=self.spec["model_name"],
                cache_dir=str(self.cache_dir) if self.cache_dir else None,
                threads=self.threads,
                providers=["CPUExecutionProvider"],
                local_files_only=True,
                specific_model_path=str(self.directory),
                max_batch_tokens=self.max_batch_tokens,
            )
        self.load_seconds = time.perf_counter() - started
        self._loaded = True
        return self

    def _encode_documents(self, texts, batch_size, cancel=None):
        if self._model is None:
            raise ModelError("model_unavailable", "模型尚未加载")
        rows = []
        with offline_environment():
            for row in self._model.embed(texts, batch_size=batch_size):
                if cancel is not None and cancel():
                    raise ModelError("cancelled", "已取消", 409)
                rows.append(row)
        return rows


class OnnxEncoder(BaseEncoder):
    def __init__(self, key, spec, directory, **kwargs):
        super().__init__(key, spec, directory, **kwargs)
        self._session = None
        self._input_names = []
        self._output_name = None
        self._pad_id = 0
        self._output_rank = 3

    def load(self):
        if self._loaded:
            return self
        started = time.perf_counter()
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = int(self.threads)
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        with offline_environment():
            self._session = ort.InferenceSession(
                str(self.directory / self.spec["model_file"]),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        self._input_names = [item.name for item in self._session.get_inputs()]
        if "input_ids" not in self._input_names:
            raise ModelError("model_invalid", "ONNX 模型缺少 input_ids 输入")
        outputs = self._session.get_outputs()
        preferred = next((item for item in outputs if item.name == "last_hidden_state"), None)
        if preferred is None:
            preferred = next((item for item in outputs if len(item.shape) == 3), outputs[0])
        self._output_name = preferred.name
        self._output_rank = len(preferred.shape) if preferred.shape else 3
        self._pad_id = int(self._tokenizer.token_to_id("[PAD]") or 0)
        self.load_seconds = time.perf_counter() - started
        self._loaded = True
        return self

    def _run_batch(self, batch):
        import numpy as np

        encodings = self._tokenizer.encode_batch(batch)
        width = max(len(item.ids) for item in encodings)
        input_ids = np.zeros((len(batch), width), dtype=np.int64)
        attention = np.zeros((len(batch), width), dtype=np.int64)
        for row, item in enumerate(encodings):
            length = len(item.ids)
            input_ids[row, :length] = item.ids
            attention[row, :length] = 1
        feed = {"input_ids": input_ids}
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids)
        output = self._session.run([self._output_name], feed)[0]
        array = np.asarray(output, dtype=np.float32)
        if array.ndim == 3:
            pooled = array[:, 0, :]
        elif array.ndim == 2:
            pooled = array
        else:
            raise ModelError("model_invalid_output", f"ONNX 输出形状异常：{array.shape}")
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return pooled / norms, width

    def _encode_documents(self, texts, batch_size, cancel=None):
        import numpy as np

        lengths = [self.token_count(text) for text in texts]
        order = sorted(range(len(texts)), key=lambda i: (-lengths[i], i))
        result = np.zeros((len(texts), self.dim), dtype=np.float32)
        batches = []
        current = []
        current_width = 0
        for index in order:
            length = lengths[index]
            width = max(current_width, length)
            if current and (
                len(current) >= batch_size or (len(current) + 1) * width > self.max_batch_tokens
            ):
                batches.append(current)
                current = []
                current_width = 0
                width = length
            current.append(index)
            current_width = width
        if current:
            batches.append(current)
        padded = 0
        for batch in batches:
            if cancel is not None and cancel():
                raise ModelError("cancelled", "已取消", 409)
            vectors, width = self._run_batch([texts[i] for i in batch])
            padded += width * len(batch)
            for row, index in enumerate(batch):
                result[index] = vectors[row]
        self.last_stats = {**self.last_stats, "batches": len(batches), "padded_tokens": padded}
        return result


class WorkerEncoder:
    """Proxy exposing the encoder interface through the isolated vector worker."""

    supports_cancel = True

    def __init__(self, key, spec, client):
        self.key = key
        self.spec = spec
        self.family = spec["family"]
        self.dim = spec["dim"]
        self.max_tokens = spec["max_tokens"]
        self.pooling = spec["pooling"]
        self.normalize = spec["normalize"]
        self.quant = spec.get("quant", "fp32")
        self.model_version = f"{spec['repo']}@{spec['revision']}"
        self.doc_template = assets()["doc_template"]
        self._client = client
        self.batch_size = 16
        self.max_batch_tokens = 2048

    def _request(self, cmd, params=None, *, timeout=30.0, cancel=None):
        from app import vector_client

        try:
            return self._client.request(
                cmd, {"model": self.key, **(params or {})}, timeout=timeout, cancel=cancel
            )
        except vector_client.VectorError as exc:
            raise ModelError(exc.code, exc.message, exc.status) from None

    def token_count(self, text):
        result = self._request("token_count", {"texts": [str(text)]})
        counts = result.get("counts") if isinstance(result, dict) else None
        if not isinstance(counts, list) or len(counts) != 1 or type(counts[0]) is not int:
            raise ModelError("model_invalid_output", "工作进程返回的计数无效")
        return counts[0]

    def encode_offsets(self, text):
        result = self._request("encode_offsets", {"text": str(text)})
        if not isinstance(result, dict):
            raise ModelError("model_invalid_output", "工作进程返回的分词无效")
        ids = result.get("ids")
        offsets = result.get("offsets")
        if not isinstance(ids, list) or not isinstance(offsets, list) or len(ids) != len(offsets):
            raise ModelError("model_invalid_output", "工作进程返回的分词无效")
        return ids, [(int(item[0]), int(item[1])) for item in offsets]

    def _matrix(self, result, count):
        rows = result.get("vectors") if isinstance(result, dict) else None
        if not isinstance(rows, list) or len(rows) != count:
            raise ModelError("model_invalid_output", "工作进程返回的向量形状错误")
        matrix = []
        for row in rows:
            if not isinstance(row, list) or len(row) != self.dim:
                raise ModelError("model_invalid_output", "工作进程返回的向量维度错误")
            matrix.append([float(item) for item in row])
        return matrix

    def encode_documents(self, texts, batch_size=None, cancel=None):
        values = list(texts)
        if not values:
            return []
        params = {"texts": values}
        if batch_size is not None:
            params["batch_size"] = int(batch_size)
        return self._matrix(self._request("encode_documents", params, cancel=cancel), len(values))

    def encode_queries(self, texts, *, prefix=False, short_limit_chars=40, batch_size=None, cancel=None):
        values = list(texts)
        if not values:
            return [], []
        result = self._request(
            "encode_queries",
            {
                "texts": values,
                "prefix": bool(prefix),
                "short_limit_chars": int(short_limit_chars),
            },
            cancel=cancel,
        )
        matrix = self._matrix(result, len(values))
        prefixed = result.get("prefixed") if isinstance(result, dict) else None
        if not isinstance(prefixed, list) or len(prefixed) != len(values):
            raise ModelError("model_invalid_output", "工作进程返回的前缀状态无效")
        return matrix, [bool(item) for item in prefixed]

    def chunk_fragment(self, fragment, object_row, *, chunk_tokens=300, overlap_tokens=40, max_tokens=512):
        result = self._request(
            "chunk_fragment",
            {
                "fragment": fragment,
                "object_row": object_row,
                "chunk_tokens": int(chunk_tokens),
                "overlap_tokens": int(overlap_tokens),
                "max_tokens": int(max_tokens),
            },
        )
        chunks = result.get("chunks") if isinstance(result, dict) else None
        if not isinstance(chunks, list):
            raise ModelError("model_invalid_output", "工作进程返回的分块无效")
        for chunk in chunks:
            if not isinstance(chunk, dict):
                raise ModelError("model_invalid_output", "工作进程返回的分块无效")
            for field in ("chunk_index", "start", "end", "local_start", "local_end", "tokens"):
                if type(chunk.get(field)) is not int:
                    raise ModelError("model_invalid_output", "工作进程返回的分块字段无效")
            if not isinstance(chunk.get("text"), str) or not isinstance(chunk.get("document"), str):
                raise ModelError("model_invalid_output", "工作进程返回的分块文本无效")
        return chunks

    def remote_search(self, store, query, *, limit=20, prefix=False, signature=None):
        from app import knowledge_index as ki

        path = ki.index_path(store)
        result = self._request(
            "search",
            {
                "index_path": str(path),
                "query": query,
                "limit": int(limit),
                "prefix": bool(prefix),
                "signature": signature,
            },
        )
        if not isinstance(result, dict) or not isinstance(result.get("hits"), list):
            raise ModelError("model_invalid_output", "工作进程返回的检索结果无效")
        hits = result["hits"]
        if len(hits) > limit:
            raise ModelError("model_invalid_output", "工作进程返回的结果数量越界")
        for hit in hits:
            if not isinstance(hit, dict):
                raise ModelError("model_invalid_output", "工作进程返回的结果条目无效")
            for field in ("object_key", "fragment_key"):
                value = hit.get(field)
                if not isinstance(value, str) or not (0 < len(value) <= 512):
                    raise ModelError("model_invalid_output", "工作进程返回的结果标识无效")
            score = hit.get("score")
            if not isinstance(score, (int, float)) or isinstance(score, bool) or not (-1e9 <= score <= 1e9):
                raise ModelError("model_invalid_output", "工作进程返回的结果分数无效")
            if not isinstance(hit.get("meta", {}), dict):
                raise ModelError("model_invalid_output", "工作进程返回的结果元数据无效")
        return result


def _remote_encoder(name, root=None):
    from app import vector_client

    client = vector_client.get_client()
    try:
        client.ensure_ready()
    except vector_client.VectorError as exc:
        return None, exc.message
    key, spec = resolve_spec(name)
    try:
        quick_verify(key, root=root)
    except ModelError as exc:
        return None, exc.message
    return WorkerEncoder(key, spec, client), ""


def load_encoder(name, *, root=None, threads=4, batch_size=16, max_batch_tokens=2048, cache_dir=None):
    if os.environ.get("TM_BOARD_KNOWLEDGE_SEMANTIC", "1").strip() == "0":
        raise ModelError("semantic_disabled", "本地语义检索组件已停用")
    deps = dependency_status()
    if not deps["ok"]:
        raise ModelError(
            "model_dependency", "未安装本地语义检索组件：" + "、".join(deps["missing"])
        )
    key, spec = resolve_spec(name)
    cache_key = (
        key, str(model_directory(key, root)), int(threads), int(max_batch_tokens),
        str(cache_dir) if cache_dir else "",
    )
    with _CACHE_LOCK:
        encoder = _CACHE.get(cache_key)
        if encoder is not None:
            _CACHE.pop(cache_key, None)
            _CACHE[cache_key] = encoder
            encoder.batch_size = int(batch_size)
            return encoder
    verified_key = (key, str(model_directory(key, root)))
    with _CACHE_LOCK:
        if verified_key in _VERIFIED:
            verified = {
                "key": key,
                "directory": str(model_directory(key, root)),
                "spec": spec,
                "files": [],
            }
        else:
            verified = None
    if verified is None:
        verified = verify_model(key, root=root)
        with _CACHE_LOCK:
            _VERIFIED.add(verified_key)
    directory = verified["directory"]
    with _CACHE_LOCK:
        encoder = _CACHE.get(cache_key)
        if encoder is not None:
            _CACHE.pop(cache_key, None)
            _CACHE[cache_key] = encoder
            encoder.batch_size = int(batch_size)
            return encoder
    if spec["format"] == "fastembed":
        encoder = FastEmbedEncoder(
            key, spec, directory, threads=threads, batch_size=batch_size,
            max_batch_tokens=max_batch_tokens, cache_dir=cache_dir,
        )
    elif spec["format"] == "onnx":
        encoder = OnnxEncoder(
            key, spec, directory, threads=threads, batch_size=batch_size,
            max_batch_tokens=max_batch_tokens, cache_dir=cache_dir,
        )
    else:
        raise ModelError("model_format", f"不支持的模型格式：{spec['format']}")
    with _CACHE_LOCK:
        existing = _CACHE.get(cache_key)
        if existing is not None:
            existing.batch_size = int(batch_size)
            return existing
        while len(_CACHE) >= _MAX_ENCODERS:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[cache_key] = encoder
    return encoder


def clear_encoder_cache():
    with _CACHE_LOCK:
        _CACHE.clear()
        _VERIFIED.clear()


def load_build_encoder(root=None, *, threads=4, batch_size=16, max_batch_tokens=2048, cache_dir=None):
    status = component_status(root=root)
    if not status.get("enabled"):
        raise ModelError("semantic_disabled", status.get("reason") or "本地语义检索组件已停用")
    if not status.get("available"):
        raise ModelError("model_missing", status.get("reason") or "缺少本地语义模型文件")
    errors = []
    local_ok = dependency_status()["ok"]
    for name in retrieval_candidates():
        if not status.get("models", {}).get(name, {}).get("ok"):
            continue
        remote, error = _remote_encoder(name, root=root)
        if remote is not None:
            return remote
        if error:
            errors.append(f"{name}: {error}")
        if local_ok:
            try:
                return load_encoder(
                    name, root=root, threads=threads, batch_size=batch_size,
                    max_batch_tokens=max_batch_tokens, cache_dir=cache_dir,
                )
            except ModelError as exc:
                errors.append(f"{name}: {exc.message}")
    raise ModelError(
        "model_invalid", "没有可用的本地语义模型" + ("：" + "；".join(errors) if errors else "")
    )


def load_retrieval_encoder(store, *, root=None, threads=4, batch_size=16, max_batch_tokens=2048, cache_dir=None):
    """Load the first installed retrieval model compatible with the active vector set."""
    status = component_status(root=root)
    if not status.get("enabled"):
        raise ModelError("semantic_disabled", status.get("reason") or "本地语义检索组件已停用")
    if not status.get("available"):
        raise ModelError("model_missing", status.get("reason") or "缺少本地语义模型文件")
    from app import knowledge_vector as kv

    vector = kv.vector_status(store)
    active = vector.get("active_signature")
    active_info = next((item for item in vector.get("sets", []) if item.get("active")), None)
    if active is None:
        raise ModelError("vector_missing", "尚未生成语义向量，请先在数据管理构建向量")
    if not vector.get("complete"):
        raise ModelError("vector_stale", "语义向量不完整或已过期，请先在数据管理更新向量")
    errors = []
    local_ok = dependency_status()["ok"]
    for name in retrieval_candidates():
        if not status.get("models", {}).get(name, {}).get("ok"):
            continue
        encoder = None
        remote, error = _remote_encoder(name, root=root)
        if remote is not None:
            encoder = remote
        elif error:
            errors.append(f"{name}: {error}")
        if encoder is None and local_ok:
            try:
                encoder = load_encoder(
                    name, root=root, threads=threads, batch_size=batch_size,
                    max_batch_tokens=max_batch_tokens, cache_dir=cache_dir,
                )
            except ModelError as exc:
                errors.append(f"{name}: {exc.message}")
                continue
        if encoder is None:
            continue
        if active_info and (
            active_info.get("dim") != encoder.dim
            or active_info.get("candidate") != encoder.key
            or active_info.get("model_version") != encoder.model_version
        ):
            errors.append(f"{name}: 与当前向量代次不兼容")
            continue
        return encoder
    raise ModelError(
        "vector_incompatible",
        "当前向量代次与可用模型不兼容" + ("：" + "；".join(errors) if errors else ""),
    )

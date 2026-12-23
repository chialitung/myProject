#!/usr/bin/env python3
"""Standalone JSONL vector worker using local ONNX Runtime + tokenizers model.

Protocol over stdin/stdout (one JSON object per line):
  -> {"type":"hello","request_id":"..."}
  <- {"type":"hello","request_id":"...","model":"...","dim":512}
  -> {"type":"embed","request_id":"...","texts":["..."]}
  <- {"type":"result","request_id":"...","vectors":[[...]]}

Runs in a dedicated interpreter with numpy/onnxruntime/tokenizers. Never imported
by the web process. Set TM_BOARD2_VECTOR_HASH=1 only for protocol unit tests.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

MAX_TEXT_CHARS = 20_000


def hash_embed(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    s = str(text or "").strip()
    grams: list[str] = []
    if s:
        grams.extend(s[i : i + 2] for i in range(max(1, len(s) - 1)))
        grams.extend(s[i : i + 3] for i in range(max(0, len(s) - 2)))
        for token in s.replace("\n", " ").split():
            if token:
                grams.append("t:" + token)
    for gram in grams:
        h = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        n = int.from_bytes(h[:4], "big")
        sign = 1.0 if (h[4] & 1) else -1.0
        weight = 2.0 if gram.startswith("t:") else 1.0
        vec[n % dim] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 8) for v in vec]
    return vec


def find_model_file(directory: Path) -> Path:
    explicit = os.environ.get("TM_BOARD2_VECTOR_MODEL_FILE", "").strip()
    candidates = [Path(explicit).expanduser()] if explicit else [
        directory / "model_optimized.onnx",
        directory / "onnx" / "model_quantized.onnx",
        directory / "onnx" / "model.onnx",
        directory / "model.onnx",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError("模型目录缺少 ONNX 模型文件")


class OnnxEmbedder:
    def __init__(self) -> None:
        import numpy as np
        import onnxruntime as ort
        import tokenizers

        self._np = np
        model_dir_raw = os.environ.get("TM_BOARD2_VECTOR_MODEL_DIR", "").strip()
        if not model_dir_raw:
            raise FileNotFoundError("未配置 TM_BOARD2_VECTOR_MODEL_DIR")
        directory = Path(model_dir_raw).expanduser()
        model_file = find_model_file(directory)
        tokenizer_file = directory / "tokenizer.json"
        if not tokenizer_file.is_file():
            raise FileNotFoundError("模型目录缺少 tokenizer.json")

        max_tokens = int(os.environ.get("TM_BOARD2_VECTOR_MAX_TOKENS", "512"))
        threads = int(os.environ.get("TM_BOARD2_VECTOR_THREADS", "4"))
        self.batch_size = max(1, int(os.environ.get("TM_BOARD2_VECTOR_BATCH", "16")))
        self.model = os.environ.get("TM_BOARD2_VECTOR_MODEL") or directory.name

        self._tokenizer = tokenizers.Tokenizer.from_file(str(tokenizer_file))
        self._tokenizer.no_padding()
        self._tokenizer.enable_truncation(max_length=max_tokens)
        self._pad_id = int(self._tokenizer.token_to_id("[PAD]") or 0)

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(model_file), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._input_names = [item.name for item in self._session.get_inputs()]
        if "input_ids" not in self._input_names:
            raise RuntimeError("ONNX 模型缺少 input_ids 输入")
        outputs = self._session.get_outputs()
        preferred = next((item for item in outputs if item.name == "last_hidden_state"), None)
        if preferred is None:
            preferred = next((item for item in outputs if len(item.shape or []) == 3), outputs[0])
        self._output_name = preferred.name

        warm = self.encode(["warmup"])[0]
        self.dim = len(warm)

    def _run_batch(self, texts: list[str]) -> list[list[float]]:
        np = self._np
        values = [str(t or "").strip()[:MAX_TEXT_CHARS] or " " for t in texts]
        encodings = self._tokenizer.encode_batch(values)
        width = max(len(item.ids) for item in encodings)
        input_ids = np.zeros((len(values), width), dtype=np.int64)
        attention = np.zeros((len(values), width), dtype=np.int64)
        for row, item in enumerate(encodings):
            length = len(item.ids)
            input_ids[row, :length] = item.ids
            attention[row, :length] = 1
        feed = {"input_ids": input_ids}
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids)
        output = np.asarray(self._session.run([self._output_name], feed)[0], dtype=np.float32)
        pooled = output[:, 0, :] if output.ndim == 3 else output
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (pooled / norms).astype(np.float32).tolist()

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            vectors.extend(self._run_batch(texts[start : start + self.batch_size]))
        return vectors


def send(resp: dict) -> None:
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    hash_mode = os.environ.get("TM_BOARD2_VECTOR_HASH", "").strip() == "1"
    embedder = None
    dim = int(os.environ.get("TM_BOARD2_VECTOR_DIM", "128"))
    model = os.environ.get("TM_BOARD2_VECTOR_MODEL", "local-hash-embed-v1")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        mtype = msg.get("type")
        rid = msg.get("request_id")
        if mtype == "hello":
            if hash_mode:
                send({"type": "hello", "request_id": rid, "model": model, "dim": dim})
                continue
            try:
                if embedder is None:
                    embedder = OnnxEmbedder()
                model = embedder.model
                dim = embedder.dim
            except Exception as exc:
                send({"type": "error", "request_id": rid, "error": f"向量模型加载失败：{type(exc).__name__}: {exc}"[:300]})
                return 1
            send({"type": "hello", "request_id": rid, "model": model, "dim": dim})
        elif mtype == "embed":
            texts = msg.get("texts")
            if not isinstance(texts, list):
                send({"type": "error", "request_id": rid, "error": "texts must be list"})
                continue
            try:
                if hash_mode:
                    vecs = [hash_embed(str(t), dim) for t in texts]
                else:
                    if embedder is None:
                        embedder = OnnxEmbedder()
                    vecs = embedder.encode([str(t) for t in texts])
                send({"type": "result", "request_id": rid, "vectors": vecs})
            except Exception as exc:
                send({"type": "error", "request_id": rid, "error": f"向量编码失败：{type(exc).__name__}"[:300]})
        elif mtype == "ping":
            send({"type": "pong", "request_id": rid})
        elif mtype in ("close", "quit"):
            break
        else:
            send({"type": "error", "request_id": rid, "error": f"unsupported type {mtype}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

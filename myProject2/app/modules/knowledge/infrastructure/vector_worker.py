#!/usr/bin/env python3
"""Standalone JSONL vector worker (pure stdlib deterministic hashing embedder).

Protocol over stdin/stdout (one JSON object per line):
  -> {"type":"hello","request_id":"..."}
  <- {"type":"hello","request_id":"...","model":"...","dim":128}
  -> {"type":"embed","request_id":"...","texts":["..."]}
  <- {"type":"result","request_id":"...","vectors":[[...]]}

Intended to be spawned by vector_client.py, never imported by the main process.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys

DIM = int(os.environ.get("TM_BOARD2_VECTOR_DIM", "128"))


def embed_text(text: str, dim: int = DIM) -> list[float]:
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


def main() -> int:
    dim = DIM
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
            resp = {"type": "hello", "request_id": rid, "model": model, "dim": dim}
        elif mtype == "embed":
            texts = msg.get("texts") or []
            if not isinstance(texts, list):
                resp = {"type": "error", "request_id": rid, "error": "texts must be list"}
            else:
                resp = {
                    "type": "result",
                    "request_id": rid,
                    "vectors": [embed_text(str(t), dim) for t in texts],
                }
        elif mtype in ("ping", "close", "quit"):
            if mtype != "ping":
                break
            resp = {"type": "pong", "request_id": rid}
        else:
            resp = {"type": "error", "request_id": rid, "error": f"unsupported type {mtype}"}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

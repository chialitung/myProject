"""Subprocess supervisor for isolated vector worker: JSONL, timeout kill, backoff & breaker."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.config import VECTOR_PYTHON_ENV

DEFAULT_WORKER_SCRIPT = Path(__file__).resolve().parent / "vector_worker.py"
_EOF = object()


class VectorUnavailable(RuntimeError):
    pass


class VectorClient:
    def __init__(
        self,
        python_path: str | None = None,
        worker_script: str | Path | None = None,
        *,
        worker_cmd: list[str] | None = None,
        model_name: str | None = None,
        request_timeout: float = 30.0,
        embed_timeout: float = 3.0,
        backoff_base: float = 1.0,
        max_failures: int = 5,
        circuit_breaker_seconds: float = 60.0,
        sleep_fn: Callable[[float], None] | None = None,
        hello_timeout: float = 30.0,
    ) -> None:
        self.worker_script = Path(worker_script) if worker_script is not None else None
        explicit_python = python_path is not None
        env_python = os.environ.get(VECTOR_PYTHON_ENV)
        if worker_cmd is not None:
            self.python_path = python_path or sys.executable
        elif explicit_python:
            self.python_path = python_path
        elif self.worker_script is not None:
            self.python_path = sys.executable
        else:
            self.python_path = env_python  # None -> not_installed per plan section 10

        self.worker_cmd = list(worker_cmd) if worker_cmd is not None else None
        self.model_name = model_name
        self.request_timeout = float(request_timeout)
        self.embed_timeout = float(embed_timeout)
        self.hello_timeout = float(hello_timeout)
        self.backoff_base = float(backoff_base)
        self.max_failures = int(max_failures)
        self.circuit_breaker_seconds = float(circuit_breaker_seconds)
        self._sleep = sleep_fn if sleep_fn is not None else time.sleep

        self.backoff_delays: list[float] = []
        self.backoff_history = self.backoff_delays
        self.consecutive_failures = 0
        self.circuit_open_until = 0.0
        self.state = self._initial_state()

        self._proc: subprocess.Popen | None = None
        self._q: queue.Queue | None = None
        self._lock = threading.RLock()
        self._closed = False
        self.dim: int | None = None
        self.model: str | None = None

    def _initial_state(self) -> str:
        if self.worker_cmd is None and not self.python_path:
            return "not_installed"
        if self.worker_script is not None and not self.worker_script.exists() and self.worker_cmd is None:
            return "not_installed"
        return "idle"

    @property
    def configured(self) -> bool:
        return self.worker_cmd is not None or bool(self.python_path)

    def _command(self) -> list[str]:
        if self.worker_cmd is not None:
            return list(self.worker_cmd)
        script = str(self.worker_script or DEFAULT_WORKER_SCRIPT)
        return [str(self.python_path), script]

    def _kill_proc(self) -> None:
        proc = self._proc
        self._proc = None
        self._q = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def _start_process(self) -> None:
        self._kill_proc()
        cmd = self._command()
        env = os.environ.copy()
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
            bufsize=1,
            encoding="utf-8",
        )
        q: queue.Queue = queue.Queue()

        def reader() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    q.put(obj)
            except Exception:
                pass
            finally:
                q.put(_EOF)

        t = threading.Thread(target=reader, name="tm2-vector-reader", daemon=True)
        t.start()
        self._proc = proc
        self._q = q
        try:
            rid = uuid.uuid4().hex
            self._send({"type": "hello", "request_id": rid})
            resp = self._wait_response(rid, self.hello_timeout)
            self.model = str(resp.get("model") or self.model_name or "vector-worker")
            self.dim = int(resp.get("dim") or 0) or None
            self.state = "ready"
        except Exception as exc:
            self._kill_proc()
            raise VectorUnavailable(f"向量 worker 握手失败：{type(exc).__name__}") from exc

    def _send(self, obj: dict) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.poll() is not None:
            raise BrokenPipeError("向量 worker 未运行")
        try:
            self._send_to(self._proc, obj)
        except (BrokenPipeError, OSError) as exc:
            raise BrokenPipeError("向量 worker 管道断开") from exc

    @staticmethod
    def _send_to(proc: subprocess.Popen, obj: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _wait_response(self, rid: str, timeout: float) -> dict:
        q = self._q
        if q is None:
            raise BrokenPipeError("向量 worker 响应队列不存在")
        deadline = time.monotonic() + max(0.01, float(timeout))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("向量 worker 响应超时")
            try:
                item = q.get(timeout=min(remaining, 0.2))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None:
                    raise BrokenPipeError("向量 worker 进程已退出")
                continue
            if item is _EOF:
                raise BrokenPipeError("向量 worker 输出流关闭")
            if isinstance(item, dict) and item.get("request_id") == rid:
                if item.get("type") == "error":
                    raise VectorUnavailable(str(item.get("error") or "worker error"))
                return item

    def _record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.max_failures:
            self.circuit_open_until = time.monotonic() + self.circuit_breaker_seconds
            self.state = "circuit_open"
            self._kill_proc()
            return
        delay = self.backoff_base * (2 ** (self.consecutive_failures - 1))
        self.backoff_delays.append(delay)
        self.state = "degraded"
        self._kill_proc()
        self._sleep(delay)

    def _check_circuit(self) -> None:
        if self.state == "circuit_open" or self.circuit_open_until > time.monotonic():
            if time.monotonic() < self.circuit_open_until:
                self.state = "circuit_open"
                raise VectorUnavailable("向量服务熔断中（连续失败），暂用关键词检索")
            self.circuit_open_until = 0.0

    def _ensure_ready(self) -> None:
        if self._closed:
            raise VectorUnavailable("向量客户端已关闭")
        self._check_circuit()
        if self._proc is not None and self._proc.poll() is None:
            return
        self._start_process()

    def embed(self, texts: list[str], timeout: float | None = None) -> list[list[float]]:
        if not isinstance(texts, list):
            raise VectorUnavailable("texts 须为数组")
        if not texts:
            return []
        with self._lock:
            if not self.configured or self.state == "not_installed":
                raise VectorUnavailable("向量模型未安装或未配置向量解释器")
            self._ensure_ready()
            timeout_s = float(timeout) if timeout is not None else self.embed_timeout
            all_vectors: list[list[float]] = []
            try:
                for start in range(0, len(texts), 32):
                    batch = [str(t) for t in texts[start : start + 32]]
                    rid = uuid.uuid4().hex
                    self._send({"type": "embed", "request_id": rid, "texts": batch})
                    resp = self._wait_response(rid, timeout_s)
                    vecs = resp.get("vectors")
                    if not isinstance(vecs, list) or len(vecs) != len(batch):
                        raise VectorUnavailable("向量 worker 返回向量数量不匹配")
                    parsed_vecs = [[float(x) for x in v] for v in vecs]
                    all_vectors.extend(parsed_vecs)
            except VectorUnavailable as exc:
                self._record_failure()
                if self.state == "circuit_open":
                    raise VectorUnavailable("向量服务熔断中（连续失败）") from exc
                raise
            except (TimeoutError, BrokenPipeError, OSError, ValueError, TypeError) as exc:
                self._record_failure()
                if self.state == "circuit_open":
                    raise VectorUnavailable("向量服务熔断中（连续失败）") from exc
                raise VectorUnavailable(f"向量编码失败：{type(exc).__name__}") from exc

            self.consecutive_failures = 0
            if self._proc is not None and self._proc.poll() is None:
                self.state = "ready"
            return all_vectors

    def status(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            remaining = max(0.0, self.circuit_open_until - now) if self.circuit_open_until else 0.0
            state = self.state
            if state == "circuit_open" and remaining <= 0:
                state = "idle"
            return {
                "state": state,
                "status": state,
                "configured": self.configured and state != "not_installed",
                "available": state in ("ready", "idle") and self.configured,
                "healthy": state in ("ready", "idle") and self.configured and remaining <= 0,
                "model": self.model or self.model_name,
                "dim": self.dim,
                "consecutive_failures": self.consecutive_failures,
                "circuit_open_remaining_s": round(remaining, 3),
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._kill_proc()

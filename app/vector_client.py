"""Local process client for the optional semantic vector worker.

The web process never imports NumPy, FastEmbed, ONNX Runtime or tokenizers.
All model work is sent to a separate local interpreter over a bounded JSON-line
protocol with handshake, timeout, cancellation, backoff and circuit breaking.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import random
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from app.platform_fs import WINDOWS

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "app" / "vector_worker.py"
PROTOCOL = 1
REQUIRED_DEPS = ("numpy", "tokenizers", "onnxruntime", "fastembed")
MAX_REQUEST = 4 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
HANDSHAKE_TIMEOUT = 10.0
BACKOFF_BASE = 0.5
BACKOFF_CAP = 30.0
CIRCUIT_THRESHOLD = 5
CIRCUIT_COOLDOWN = 60.0
CANCEL_GRACE = 2.0


class VectorError(Exception):
    def __init__(self, code, message, status=503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _data_home():
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", ""))
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def _launcher_vector_python():
    version = f"py{sys.version_info.major}.{sys.version_info.minor}"
    base = _data_home() / "tm-board" / "launcher" / f"vector-{version}"
    return base / ("Scripts/python.exe" if WINDOWS else "bin/python")


def _safe_env():
    keep = {
        "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP",
        "LOCALAPPDATA", "APPDATA", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    }
    env = {key: value for key, value in os.environ.items() if key in keep}
    if WINDOWS:
        for key in ("USERNAME", "COMSPEC", "WINDIR", "PROGRAMDATA"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _deps_missing(python):
    if python == sys.executable:
        return [name for name in REQUIRED_DEPS if importlib.util.find_spec(name) is None]
    probe = (
        "import importlib.util,json,sys;"
        "print(json.dumps([n for n in sys.argv[1:] if importlib.util.find_spec(n) is None]))"
    )
    try:
        done = subprocess.run(
            [str(python), "-I", "-B", "-c", probe, *REQUIRED_DEPS],
            capture_output=True,
            timeout=5,
            check=False,
            env=_safe_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if done.returncode != 0:
            return list(REQUIRED_DEPS)
        missing = json.loads(done.stdout.decode("utf-8", "replace") or "[]")
        if not isinstance(missing, list):
            return list(REQUIRED_DEPS)
        return [str(item) for item in missing]
    except (OSError, subprocess.SubprocessError, ValueError):
        return list(REQUIRED_DEPS)


def probe_environment():
    """Locate an optional vector interpreter without starting the worker."""
    if os.environ.get("TM_BOARD_KNOWLEDGE_SEMANTIC", "1").strip() == "0":
        return {
            "available": False, "disabled": True, "source": "disabled", "python": None,
            "missing": [], "reason": "本地语义检索组件已停用",
        }
    explicit = os.environ.get("TM_BOARD_VECTOR_PYTHON", "").strip()
    candidates = []
    if explicit:
        candidates.append(("explicit", Path(explicit).expanduser()))
    candidates.append(("launcher", _launcher_vector_python()))
    candidates.append(("current", Path(sys.executable)))
    seen = set()
    fallback_missing = list(REQUIRED_DEPS)
    for source, path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if source != "current":
            try:
                info = path.stat()
            except OSError:
                continue
            if not path.is_file() or (WINDOWS and not str(path).lower().endswith(".exe")):
                continue
            if source == "explicit" and info.st_size <= 0:
                continue
        elif explicit:
            # Explicit configuration wins; do not silently fall back to this interpreter.
            continue
        missing = _deps_missing(path)
        if not missing:
            return {
                "available": True, "disabled": False, "source": source, "python": str(path),
                "missing": [], "reason": "",
            }
        if source == "explicit":
            fallback_missing = missing
    missing = fallback_missing
    if explicit:
        reason = "向量工作进程缺少组件：" + "、".join(missing) if missing else "向量工作进程不可用"
    else:
        reason = "未安装本地语义检索组件：" + "、".join(missing)
    return {
        "available": False, "disabled": False, "source": "none", "python": None,
        "missing": missing, "reason": reason,
    }


def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


class VectorClient:
    def __init__(self):
        self._lock = threading.RLock()
        self._req_lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._proc = None
        self._reader = None
        self._pending = {}
        self._next_id = 0
        self._spawns = 0
        self.restarts = 0
        self.consecutive_failures = 0
        self.last_error = ""
        self.last_failure_at = 0.0
        self.circuit_open_until = 0.0
        self.started_at = ""
        self.handshake = {}
        self.requests = 0
        self.timeouts = 0
        self.cancelled = 0
        self._stopping = False
        self._probe_cache = None
        self._probe_key = None

    def _probe(self):
        key = (
            os.environ.get("TM_BOARD_KNOWLEDGE_SEMANTIC", "1"),
            os.environ.get("TM_BOARD_VECTOR_PYTHON", ""),
            sys.executable,
        )
        with self._lock:
            if self._probe_cache is not None and self._probe_key == key:
                return dict(self._probe_cache)
        value = probe_environment()
        with self._lock:
            self._probe_cache = dict(value)
            self._probe_key = key
        return value

    def status(self):
        with self._lock:
            probe = self._probe()
            proc_alive = self._proc is not None and self._proc.poll() is None
            now = time.monotonic()
            if probe.get("disabled"):
                state = "disabled"
            elif not probe.get("available"):
                state = "unavailable"
            elif now < self.circuit_open_until:
                state = "circuit_open"
            elif proc_alive:
                state = "ready"
            elif self.consecutive_failures:
                state = "degraded"
            else:
                state = "stopped"
            return {
                "state": state,
                "available": bool(probe.get("available")),
                "disabled": bool(probe.get("disabled")),
                "reason": probe.get("reason", ""),
                "interpreter": probe.get("source", "none"),
                "missing": list(probe.get("missing", [])),
                "pid": self._proc.pid if proc_alive else None,
                "started_at": self.started_at if proc_alive else "",
                "restarts": self.restarts,
                "consecutive_failures": self.consecutive_failures,
                "circuit_open": now < self.circuit_open_until,
                "circuit_open_seconds": max(0, int(self.circuit_open_until - now))
                if now < self.circuit_open_until else 0,
                "last_error": self.last_error,
                "handshake": {
                    key: self.handshake.get(key)
                    for key in ("protocol", "manifest", "model_roles", "models", "deps")
                } if self.handshake else {},
                "requests": self.requests,
                "timeouts": self.timeouts,
                "cancelled": self.cancelled,
            }

    def _backoff_remaining(self):
        if self.consecutive_failures <= 0:
            return 0.0
        delay = min(BACKOFF_CAP, BACKOFF_BASE * (2 ** (self.consecutive_failures - 1)))
        delay += random.uniform(0, min(0.2, delay * 0.1))
        return max(0.0, delay - (time.monotonic() - self.last_failure_at))

    def _mark_failed(self, message, *, count=True):
        with self._lock:
            if self._stopping:
                return
            self.last_error = message
            if count:
                self.consecutive_failures += 1
                self.last_failure_at = time.monotonic()
                if self.consecutive_failures >= CIRCUIT_THRESHOLD:
                    self.circuit_open_until = time.monotonic() + CIRCUIT_COOLDOWN
                    self.last_error = "语义组件连续失败，已暂停并回退规则检索"

    def _fail_pending(self, proc, reason):
        with self._lock:
            for pending in self._pending.values():
                if pending.get("proc") is proc and pending.get("response") is None and pending.get("error") is None:
                    pending["error"] = {"code": "vector_exit", "message": reason, "status": 503}
                    pending["event"].set()

    def _dead(self, proc, reason="语义工作进程意外退出", *, count=True):
        with self._lock:
            if self._proc is not proc:
                return
            self._proc = None
            self._reader = None
            self.started_at = ""
        self._mark_failed(reason, count=count)
        self._fail_pending(proc, "语义工作进程已退出")
        self._close(proc)

    @staticmethod
    def _close(proc):
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        except OSError:
            pass

    def _kill(self, proc, reason):
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass
        self._dead(proc, reason)

    def _read_loop(self, proc, stream):
        try:
            while True:
                line = stream.readline(MAX_RESPONSE + 1)
                if not line:
                    break
                if len(line) > MAX_RESPONSE:
                    self._mark_failed("语义工作进程响应超过上限")
                    self._kill(proc, "语义工作进程响应超过上限")
                    return
                try:
                    message = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    self._mark_failed("语义工作进程协议错误")
                    self._kill(proc, "语义工作进程协议错误")
                    return
                if not isinstance(message, dict):
                    continue
                target = message.get("id")
                with self._lock:
                    pending = self._pending.get(target)
                if pending is None:
                    continue
                pending["response"] = message
                pending["event"].set()
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
            if not self._stopping:
                self._dead(proc, "语义工作进程意外退出")

    def _send_raw(self, proc, payload):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(raw) > MAX_REQUEST:
            raise VectorError("vector_limit", "语义工作进程请求超过大小上限", 413)
        with self._write_lock:
            stream = proc.stdin
            if stream is None or proc.poll() is not None:
                raise VectorError("vector_exit", "语义工作进程已退出", 503)
            try:
                stream.write(raw)
                stream.flush()
            except OSError as exc:
                raise VectorError("vector_exit", "语义工作进程写入失败", 503) from exc

    def _start_worker(self):
        probe = self._probe()
        if probe.get("disabled"):
            raise VectorError("semantic_disabled", "本地语义检索组件已停用", 503)
        if not probe.get("available") or not probe.get("python"):
            raise VectorError("model_dependency", probe.get("reason") or "未安装本地语义检索组件", 503)
        with self._lock:
            now = time.monotonic()
            if now < self.circuit_open_until:
                raise VectorError("circuit", "语义组件连续失败，已暂停并回退规则检索", 503)
            remaining = self._backoff_remaining()
            if remaining > 0:
                raise VectorError("vector_backoff", "语义工作进程等待重启，暂回退规则检索", 503)
        handshake = self._spawn_and_handshake(probe["python"])
        with self._lock:
            self._spawns += 1
            if self._spawns > 1:
                self.restarts += 1
            self.handshake = handshake
            self.started_at = handshake.get("started_at") or _now_iso()
        return handshake

    def _spawn_and_handshake(self, python):
        config = {
            "model_root": os.environ.get("TM_BOARD_MODEL_ROOT", "").strip(),
            "allow_workspace": bool(os.environ.get("TM_BOARD_MODEL_ROOT_ALLOW_WORKSPACE")),
            "threads": 4,
            "batch_size": 16,
            "max_batch_tokens": 2048,
            "cache_dir": os.environ.get("TM_BOARD_MODEL_CACHE", "").strip(),
        }
        try:
            proc = subprocess.Popen(
                [str(python), "-I", "-B", "-X", "utf8", str(WORKER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=_safe_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self._mark_failed("语义工作进程启动失败")
            raise VectorError("vector_start", "语义工作进程启动失败，已回退规则检索", 503) from exc
        with self._lock:
            self._proc = proc
        reader = threading.Thread(
            target=self._read_loop, args=(proc, proc.stdout), name="vector-worker-reader", daemon=True
        )
        reader.start()
        with self._lock:
            self._reader = reader
        try:
            result = self._request_locked(
                proc,
                {"cmd": "hello", "protocol": PROTOCOL, "config": config},
                timeout=HANDSHAKE_TIMEOUT,
            )
            if not isinstance(result, dict) or result.get("protocol") != PROTOCOL:
                raise VectorError("vector_protocol", "语义工作进程协议版本不符", 503)
        except VectorError:
            self._kill(proc, "语义工作进程握手失败")
            raise VectorError("vector_start", "语义工作进程启动或握手失败，已回退规则检索", 503)
        return result

    def ensure_ready(self):
        with self._req_lock:
            with self._lock:
                probe = self._probe()
                if probe.get("disabled"):
                    raise VectorError("semantic_disabled", "本地语义检索组件已停用", 503)
                if not probe.get("available"):
                    raise VectorError("model_dependency", probe.get("reason") or "未安装本地语义检索组件", 503)
                if time.monotonic() < self.circuit_open_until:
                    raise VectorError("circuit", "语义组件连续失败，已暂停并回退规则检索", 503)
                proc = self._proc
                if proc is not None and proc.poll() is None:
                    return self.handshake
            if proc is not None:
                self._dead(proc, "语义工作进程意外退出")
            return self._start_worker()

    def _request_locked(self, proc, params, *, timeout, cancel=None):
        request_id = None
        pending = None
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            payload = {"id": request_id, **params}
            pending = {
                "event": threading.Event(),
                "response": None,
                "error": None,
                "proc": proc,
            }
            self._pending[request_id] = pending
            self.requests += 1
        try:
            self._send_raw(proc, payload)
        except VectorError:
            with self._lock:
                self._pending.pop(request_id, None)
            raise
        deadline = time.monotonic() + timeout
        cancel_deadline = None
        cancelled_sent = False
        try:
            while True:
                if pending["event"].wait(0.05):
                    break
                now = time.monotonic()
                if cancel is not None and cancel():
                    if not cancelled_sent:
                        cancelled_sent = True
                        cancel_deadline = now + CANCEL_GRACE
                        with self._lock:
                            self.cancelled += 1
                            self._next_id += 1
                            cancel_id = self._next_id
                        try:
                            self._send_raw(
                                proc,
                                {"id": cancel_id, "cmd": "cancel", "target": request_id},
                            )
                        except VectorError:
                            pass
                    if cancel_deadline is not None and now >= cancel_deadline:
                        self._kill(proc, "语义请求已取消")
                        raise VectorError("cancelled", "已取消", 409)
                if now > deadline:
                    with self._lock:
                        self.timeouts += 1
                    self._kill(proc, "语义工作进程响应超时")
                    raise VectorError("vector_timeout", "语义工作进程响应超时，已回退规则检索", 503)
            if pending["error"] is not None:
                error = pending["error"]
                raise VectorError(
                    error.get("code", "vector_error"),
                    error.get("message", "语义工作进程不可用"),
                    int(error.get("status", 503)),
                )
            response = pending["response"] or {}
            if not response.get("ok"):
                error = response.get("error") or {}
                code = error.get("code", "vector_error")
                message = error.get("message", "语义工作进程处理失败")
                status = error.get("status", 503)
                if code == "cancelled":
                    raise VectorError("cancelled", "已取消", 409)
                if code in ("model_missing", "model_corrupt", "model_invalid", "model_path", "model_unknown"):
                    raise VectorError(code, message, status)
                raise VectorError(code, message, status)
            if params.get("cmd") not in ("hello",):
                with self._lock:
                    self.consecutive_failures = 0
                    self.circuit_open_until = 0.0
                    self.last_error = ""
            return response.get("result")
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def request(self, cmd, params=None, *, timeout=30.0, cancel=None):
        if cancel is not None and cancel():
            raise VectorError("cancelled", "已取消", 409)
        with self._req_lock:
            if self._proc is None or self._proc.poll() is not None:
                proc = self._proc
                if proc is not None:
                    self._dead(proc, "语义工作进程意外退出")
                self._start_worker()
            with self._lock:
                proc = self._proc
            if proc is None or proc.poll() is not None:
                raise VectorError("vector_exit", "语义工作进程已退出", 503)
            payload = {"cmd": cmd, **(params or {})}
            return self._request_locked(proc, payload, timeout=timeout, cancel=cancel)

    def release_models(self):
        try:
            self.request("release_models", timeout=10)
            return True
        except VectorError:
            return False

    def shutdown(self):
        with self._lock:
            self._stopping = True
            proc = self._proc
            self._proc = None
            self._reader = None
            self.started_at = ""
        if proc is not None:
            self._fail_pending(proc, "语义工作进程已停止")
            self._close(proc)
        with self._lock:
            self._stopping = False

    def reset_for_tests(self):
        self.shutdown()
        with self._lock:
            self.restarts = 0
            self.consecutive_failures = 0
            self.last_error = ""
            self.last_failure_at = 0.0
            self.circuit_open_until = 0.0
            self.handshake = {}
            self.requests = self.timeouts = self.cancelled = 0
            self._spawns = 0
            self._probe_cache = None
            self._probe_key = None


_CLIENT = VectorClient()
_CLIENT_LOCK = threading.Lock()


def get_client():
    return _CLIENT


def status():
    return _CLIENT.status()


def shutdown():
    _CLIENT.shutdown()


def reset_for_tests():
    _CLIENT.reset_for_tests()

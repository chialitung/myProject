"""Companion Ollama process supervisor (stdlib only; never imports app.modules or app.api)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 11434
ENV_AUTOSTART = "TM_BOARD2_OLLAMA_AUTOSTART"
ENV_BIN = "TM_BOARD2_OLLAMA_BIN"
ENV_MODELS = "TM_BOARD2_OLLAMA_MODELS"
ENV_BASE_URL = "TM_BOARD2_OLLAMA_BASE_URL"

ReadyFn = Callable[[str, float], bool]
PopenFn = Callable[..., Any]


def ollama_base_url(env: dict[str, str] | None = None, port: int | None = None) -> str:
    src = os.environ if env is None else env
    explicit = str(src.get(ENV_BASE_URL) or "").strip().rstrip("/")
    if explicit:
        return explicit
    p = int(port or DEFAULT_PORT)
    return f"http://{DEFAULT_HOST}:{p}"


def is_ollama_ready(base_url: str, timeout: float = 0.6) -> bool:
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/api/tags", headers={"User-Agent": "tm-board2-supervisor"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if int(resp.status) != 200:
                return False
            import json

            data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
            return isinstance(data, dict) and isinstance(data.get("models"), list)
    except (OSError, ValueError, urllib.error.URLError):
        return False


def resolve_ollama_binary(
    env: dict[str, str] | None = None,
    *,
    home: Path | None = None,
    platform_name: str | None = None,
) -> Path | None:
    src = os.environ if env is None else env
    plat = platform_name or sys.platform
    h = Path(home) if home is not None else Path.home()

    candidates: list[Path] = []
    explicit = str(src.get(ENV_BIN) or "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    which = shutil.which("ollama", path=src.get("PATH"))
    if which:
        candidates.append(Path(which))
    if plat.startswith("win"):
        local = src.get("LOCALAPPDATA") or str(h / "AppData" / "Local")
        candidates.extend([
            h / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe",
            Path(local) / "Programs" / "Ollama" / "ollama.exe",
            h / ".local" / "share" / "tm-board2-ollama" / "bin" / "ollama.exe",
        ])
    else:
        candidates.extend([
            h / ".local" / "share" / "tm-board2-ollama" / "bin" / "ollama",
            Path("/usr/local/bin/ollama"),
            Path("/usr/bin/ollama"),
        ])

    seen: set[str] = set()
    for c in candidates:
        key = str(c)
        if key in seen:
            continue
        seen.add(key)
        try:
            if c.is_file() and (plat.startswith("win") or os.access(c, os.X_OK)):
                return c
        except OSError:
            continue
    return None


def resolve_models_dir(env: dict[str, str] | None = None, *, home: Path | None = None) -> Path | None:
    src = os.environ if env is None else env
    h = Path(home) if home is not None else Path.home()
    explicit = str(src.get(ENV_MODELS) or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    managed = h / ".local" / "share" / "tm-board2-ollama" / "models"
    try:
        if managed.is_dir():
            return managed
    except OSError:
        pass
    return None


def _terminate_proc(proc: Any, grace: float = 5.0) -> None:
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    try:
        if sys.platform == "win32":
            proc.terminate()
        else:
            try:
                os.killpg(int(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
    except Exception:
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        try:
            if proc.poll() is not None:
                return
        except Exception:
            return
        time.sleep(0.05)
    try:
        if sys.platform == "win32":
            proc.kill()
        else:
            try:
                os.killpg(int(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()
    except Exception:
        pass


class OllamaSupervisor:
    def __init__(
        self,
        *,
        log_path: str | Path | None = None,
        enabled: bool | None = None,
        base_url: str | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        startup_timeout: float = 15.0,
        check_interval: float = 3.0,
        restart_backoff: float = 15.0,
        env: dict[str, str] | None = None,
        binary: str | Path | None = None,
        models_dir: str | Path | None = None,
        ready_fn: ReadyFn | None = None,
        popen_factory: PopenFn | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.env = dict(os.environ if env is None else env)
        if enabled is None:
            enabled = str(self.env.get(ENV_AUTOSTART, "1")).strip() not in ("0", "false", "False")
        self.enabled = bool(enabled)
        self.host = str(self.env.get("OLLAMA_SUPERVISOR_HOST") or host)
        self.port = int(port)
        self.base_url = (base_url or ollama_base_url(self.env, self.port)).rstrip("/")
        self.log_path = Path(log_path) if log_path is not None else None
        self.startup_timeout = float(startup_timeout)
        self.check_interval = float(check_interval)
        self.restart_backoff = float(restart_backoff)
        self.binary_override = Path(binary).expanduser() if binary is not None else None
        self.models_dir = Path(models_dir).expanduser() if models_dir is not None else resolve_models_dir(self.env)
        self._ready_fn: ReadyFn = ready_fn or is_ollama_ready
        self._popen: PopenFn = popen_factory or subprocess.Popen
        self._monotonic = monotonic_fn

        self.proc: Any | None = None
        self.owned = False
        self.last_error = ""
        self.last_state = "idle"
        self._log_handle = None
        self._next_check_ts = 0.0
        self._next_retry_ts = 0.0
        self._lock = threading.RLock()

    def _check(self, timeout: float = 0.6) -> bool:
        try:
            return bool(self._ready_fn(self.base_url, timeout))
        except Exception:
            return False

    def status(self) -> dict[str, Any]:
        with self._lock:
            pid = None
            try:
                if self.proc is not None and self.proc.poll() is None:
                    pid = int(self.proc.pid)
            except Exception:
                pid = None
            return {
                "enabled": self.enabled,
                "state": self.last_state,
                "owned": self.owned,
                "pid": pid,
                "base_url": self.base_url,
                "error": self.last_error or None,
            }

    def _spawn(self) -> tuple[bool, str]:
        binary = self.binary_override or resolve_ollama_binary(self.env)
        if binary is None:
            self.last_error = "未找到 Ollama 可执行文件（可通过 TM_BOARD2_OLLAMA_BIN 指定）"
            return False, self.last_error
        if not binary.is_file():
            self.last_error = f"Ollama 可执行文件不存在：{binary}"
            return False, self.last_error

        env = dict(self.env)
        env["OLLAMA_HOST"] = self.base_url.replace("http://", "").replace("https://", "").split("/")[0]
        env["OLLAMA_NUM_PARALLEL"] = env.get("OLLAMA_NUM_PARALLEL") or "1"
        env["LLAMA_ARG_CACHE_RAM"] = "512"
        env["OLLAMA_CONTEXT_LENGTH"] = str(env.get("OLLAMA_CONTEXT_LENGTH") or "32768")
        env["OLLAMA_MAX_LOADED_MODELS"] = "1"
        if self.models_dir is not None:
            env["OLLAMA_MODELS"] = str(self.models_dir)
            try:
                self.models_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

        self._close_log()
        try:
            if self.log_path is not None:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._log_handle = open(self.log_path, "ab", buffering=0)
            out: Any = self._log_handle if self._log_handle is not None else subprocess.DEVNULL
            kwargs: dict[str, Any] = {}
            if sys.platform == "win32":
                kwargs["creationflags"] = (
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                    | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
            else:
                kwargs["start_new_session"] = True
            self.proc = self._popen([str(binary), "serve"], env=env, stdout=out, stderr=subprocess.STDOUT, **kwargs)
            self.owned = True
            return True, ""
        except Exception as exc:
            self._close_log()
            self.proc = None
            self.owned = False
            self.last_error = f"Ollama 启动失败：{type(exc).__name__}: {str(exc)[:120]}"
            return False, self.last_error

    def _close_log(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    def start(self) -> dict[str, Any]:
        with self._lock:
            if not self.enabled:
                self.last_state = "disabled"
                return self.status()
            now = self._monotonic()
            if self._check():
                self.owned = False
                self.proc = None
                self.last_state = "ready"
                self.last_error = ""
                self._next_retry_ts = 0.0
                return self.status()
            if now < self._next_retry_ts and self.last_state == "unavailable":
                return self.status()

            ok, err = self._spawn()
            if not ok:
                self.last_state = "unavailable"
                self._next_retry_ts = now + self.restart_backoff
                return self.status()

            started_at = now
            while self._monotonic() - started_at < self.startup_timeout:
                if self._check():
                    self.last_state = "ready"
                    self.last_error = ""
                    self._next_retry_ts = 0.0
                    return self.status()
                try:
                    exited = self.proc is not None and self.proc.poll() is not None
                except Exception:
                    exited = True
                if exited:
                    # Another starter may have won the port race.
                    if self._check():
                        self.proc = None
                        self.owned = False
                        self._close_log()
                        self.last_state = "ready"
                        self.last_error = ""
                        self._next_retry_ts = 0.0
                        return self.status()
                    break
                time.sleep(0.2)

            self._close_log()
            _terminate_proc(self.proc)
            self.proc = None
            self.owned = False
            if not self.last_error:
                self.last_error = "Ollama 在超时内未就绪（后台服务继续启动，将自动重试）"
            self.last_state = "unavailable"
            self._next_retry_ts = self._monotonic() + self.restart_backoff
            return self.status()

    def tick(self, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not self.enabled:
                self.last_state = "disabled"
                return self.status()
            now = self._monotonic()
            if not force and now < self._next_check_ts:
                return self.status()
            self._next_check_ts = now + self.check_interval

            alive = False
            if self.owned and self.proc is not None:
                try:
                    alive = self.proc.poll() is None
                except Exception:
                    alive = False

            if alive and self._check():
                if self.last_state != "ready":
                    self.last_state = "ready"
                    self.last_error = ""
                return self.status()
            if not alive and self._check():
                self.owned = False
                self.proc = None
                self.last_state = "ready"
                self.last_error = ""
                return self.status()
            if now < self._next_retry_ts:
                return self.status()

            if self.owned and self.proc is not None and alive:
                _terminate_proc(self.proc)
            self.proc = None
            self.owned = False
            self._close_log()
            self._next_retry_ts = 0.0
            return self.start()

    def run_monitor(self, stop_event: threading.Event, interval: float = 2.0) -> None:
        while not stop_event.wait(interval):
            try:
                self.tick()
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            proc = self.proc if self.owned else None
            self.proc = None
            self.owned = False
            if proc is not None:
                _terminate_proc(proc)
            self._close_log()

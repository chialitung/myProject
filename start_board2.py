#!/usr/bin/env python3
"""Stdlib-only sandboxed launcher and supervisor for tm-board 2.0."""

from __future__ import annotations

import argparse
import ipaddress
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

if sys.platform != "win32":
    import fcntl

ROOT = Path(__file__).resolve().parent
DEFAULT_VENV = Path("/home/chialitung/.local/share/tm-board2-dev/venv")
FORBIDDEN_PORT = 8765
DEFAULT_PORT = 18765


def clean_env(runtime_dir: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    src = dict(os.environ if base is None else base)
    env: dict[str, str] = {}
    for k, v in src.items():
        if k.startswith("TM_SMTP_") or k == "DEEPSEEK_API_KEY":
            continue
        if k.startswith("TM_BOARD_") and not k.startswith("TM_BOARD2_"):
            continue
        env[k] = v
    for sub, var in (("state", "XDG_STATE_HOME"), ("config", "XDG_CONFIG_HOME"), ("cache", "XDG_CACHE_HOME")):
        p = runtime_dir / "xdg" / sub
        p.mkdir(parents=True, exist_ok=True)
        env[var] = str(p)
    tmp = runtime_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    for var in ("TMPDIR", "TMP", "TEMP"):
        env[var] = str(tmp)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TM_BOARD2_ROOT"] = str(ROOT)
    env["TM_BOARD2_UPDATE_ENABLED"] = "false"
    _apply_default_vector_env(env, src)
    return env


def _find_local_vector_model(models_root: Path) -> Path | None:
    if not models_root.is_dir():
        return None
    candidates = sorted(models_root.glob("small-qdrant/*/model_optimized.onnx"))
    if not candidates:
        candidates = sorted(models_root.glob("*/*/model_optimized.onnx"))
    for onnx_file in candidates:
        if (onnx_file.parent / "tokenizer.json").is_file():
            return onnx_file.parent
    return None


def _vector_venv_ready(python: Path) -> bool:
    if not python.is_file() or not os.access(python, os.X_OK):
        return False
    lib_dir = python.parent.parent / "lib"
    return any(
        (sp / "onnxruntime").is_dir() and (sp / "tokenizers").is_dir()
        for sp in lib_dir.glob("python*/site-packages")
    )


def _apply_default_vector_env(env: dict[str, str], src: dict[str, str]) -> None:
    if src.get("TM_BOARD2_VECTOR_PYTHON", "").strip():
        env["TM_BOARD2_VECTOR_PYTHON"] = src["TM_BOARD2_VECTOR_PYTHON"].strip()
    if src.get("TM_BOARD2_VECTOR_MODEL_DIR", "").strip():
        env["TM_BOARD2_VECTOR_MODEL_DIR"] = src["TM_BOARD2_VECTOR_MODEL_DIR"].strip()
    if "TM_BOARD2_VECTOR_PYTHON" in src and not src["TM_BOARD2_VECTOR_PYTHON"].strip():
        return

    model_dir_raw = env.get("TM_BOARD2_VECTOR_MODEL_DIR", "").strip()
    model_dir = Path(model_dir_raw).expanduser() if model_dir_raw else _find_local_vector_model(
        Path.home() / ".local/state/tm-board/models"
    ) or _find_local_vector_model(ROOT / ".runtime" / "models")
    if model_dir is None or not (model_dir / "tokenizer.json").is_file():
        return

    py_raw = env.get("TM_BOARD2_VECTOR_PYTHON", "").strip()
    py_candidates = [Path(py_raw).expanduser()] if py_raw else []
    if not py_candidates:
        launcher = Path.home() / ".local/share/tm-board/launcher"
        py_candidates.extend(sorted(launcher.glob("vector-py3.*/bin/python"), reverse=True))
    python = next((p for p in py_candidates if _vector_venv_ready(p)), None)
    if python is None:
        return

    env["TM_BOARD2_VECTOR_PYTHON"] = str(python)
    env["TM_BOARD2_VECTOR_MODEL_DIR"] = str(model_dir)
    env.setdefault("TM_BOARD2_VECTOR_MODEL", "BAAI/bge-small-zh-v1.5" if "small-qdrant" in model_dir.parts else model_dir.name)


def _check_bind(host: str, port: int) -> None:
    if port == FORBIDDEN_PORT:
        raise ValueError("禁止使用 1.0 端口 8765")
    if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("只允许绑定回环地址")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="tm-board 2.0 launcher")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=int(os.environ.get("TM_BOARD2_PORT", DEFAULT_PORT)))
    p.add_argument("--db", type=Path, default=Path(os.environ.get("TM_BOARD2_DB", str(ROOT / ".runtime/db/board.sqlite3"))))
    default_py_rel = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    p.add_argument("--python", default=str(Path(os.environ.get("TM_BOARD2_VENV", str(DEFAULT_VENV))) / default_py_rel))
    p.add_argument("--runtime-dir", type=Path, default=ROOT / ".runtime")
    p.add_argument("--lock-file", type=Path, default=None)
    p.add_argument("--log-file", type=Path, default=None)
    p.add_argument("--log-max-bytes", type=int, default=int(os.environ.get("TM_BOARD2_LOG_MAX_BYTES", str(5 * 1024 * 1024))))
    p.add_argument("--log-backups", type=int, default=int(os.environ.get("TM_BOARD2_LOG_BACKUPS", "3")))
    p.add_argument("--ready-timeout", type=float, default=25.0)
    p.add_argument("--max-restarts", type=int, default=int(os.environ.get("TM_BOARD2_MAX_RESTARTS", "10")))
    p.add_argument("--backoff-base", type=float, default=float(os.environ.get("TM_BOARD2_BACKOFF_BASE", "1.0")))
    p.add_argument("--max-backoff", type=float, default=15.0)
    p.add_argument("--stop-grace", type=float, default=8.0)
    p.add_argument("--once", action="store_true", help="只运行一个子进程，异常退出不重启")
    p.add_argument("--no-ollama", action="store_true", help="不随后台自动启动和托管本地 Ollama")
    return p


class Supervisor:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.runtime_dir: Path = args.runtime_dir
        self.lock_path: Path = args.lock_file or (self.runtime_dir / "locks" / "service.lock")
        if args.log_file:
            self.log_path: Path = args.log_file
        else:
            from app.platform.config import paths_for_db

            self.log_path = paths_for_db(args.db).logs_dir / "service.log"
        self.stop_event = __import__("threading").Event()
        self.proc: subprocess.Popen | None = None
        self.lock_fd: int | None = None
        self.log_handle = None
        self.ollama = None

    def acquire_lock(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self.lock_fd = fd
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        return True

    def release_lock(self) -> None:
        if self.lock_fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(self.lock_fd, 0, os.SEEK_SET)
                    msvcrt.locking(self.lock_fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self.lock_fd)
                self.lock_fd = None

    def _rotate_log(self) -> None:
        max_bytes = getattr(self.args, "log_max_bytes", 5 * 1024 * 1024)
        backups = max(1, int(getattr(self.args, "log_backups", 3)))
        if not self.log_path.exists() or self.log_path.stat().st_size < max_bytes:
            return
        oldest = self.log_path.with_name(f"{self.log_path.name}.{backups}")
        oldest.unlink(missing_ok=True)
        for i in range(backups - 1, 0, -1):
            src = self.log_path.with_name(f"{self.log_path.name}.{i}")
            if src.exists():
                dst = self.log_path.with_name(f"{self.log_path.name}.{i + 1}")
                os.replace(src, dst)
        os.replace(self.log_path, self.log_path.with_name(f"{self.log_path.name}.1"))

    def _open_log(self):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._rotate_log()
        self.log_handle = open(self.log_path, "ab", buffering=0)
        return self.log_handle

    def spawn(self) -> subprocess.Popen:
        env = clean_env(self.runtime_dir)
        cmd = [
            self.args.python, "-m", "app", "--db", str(self.args.db),
            "serve", "--host", self.args.host, "--port", str(self.args.port),
            "--env-managed",
        ]
        self._open_log()
        popen_kwargs = (
            {"creationflags": (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )}
            if sys.platform == "win32" else {"start_new_session": True}
        )
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env, stdout=self.log_handle, stderr=subprocess.STDOUT,
            **popen_kwargs,
        )
        self.proc = proc
        print(f"started child pid={proc.pid} port={self.args.port}", flush=True)
        return proc

    def ready_url(self) -> str:
        return f"http://{self.args.host}:{self.args.port}/readyz"

    def wait_ready(self, proc: subprocess.Popen, timeout: float | None = None) -> bool:
        deadline = time.monotonic() + (self.args.ready_timeout if timeout is None else timeout)
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(self.ready_url(), timeout=0.5) as resp:
                    if resp.status == 200:
                        return True
            except (urllib.error.URLError, OSError, ValueError):
                pass
            self.stop_event.wait(0.1)
        return False

    def terminate_child(self, proc: subprocess.Popen | None = None) -> None:
        proc = proc or self.proc
        if proc is None:
            return
        if proc.poll() is None:
            if sys.platform == "win32":
                proc.terminate()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    proc.terminate()
            deadline = time.monotonic() + self.args.stop_grace
            while time.monotonic() < deadline and proc.poll() is None:
                time.sleep(0.05)
        if proc.poll() is None:
            if sys.platform == "win32":
                proc.kill()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None

    def _on_signal(self, signum, _frame) -> None:
        self.stop_event.set()

    def run(self) -> int:
        _check_bind(self.args.host, self.args.port)
        if not self.acquire_lock():
            print(f"已有 2.0 实例持有锁: {self.lock_path}", file=sys.stderr, flush=True)
            return 9
        old_handlers = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.signal(sig, self._on_signal)
        restarts = 0
        rc = 0
        try:
            from app.platform.ollama_runtime import OllamaSupervisor

            self.ollama = OllamaSupervisor(
                log_path=self.log_path.parent / "ollama.log",
                enabled=not getattr(self.args, "no_ollama", False),
            )
            ost = self.ollama.start()
            print(f"ollama companion state={ost['state']} owned={ost['owned']} base_url={ost['base_url']}", flush=True)
            while True:
                proc = self.spawn()
                ready = self.wait_ready(proc)
                if self.stop_event.is_set():
                    self.terminate_child(proc)
                    return 0
                if not ready:
                    print(f"探活失败（{self.ready_url()} 未在超时内返回 200）", file=sys.stderr, flush=True)
                    self.terminate_child(proc)
                    return 2
                ready_at = time.monotonic()
                while proc.poll() is None and not self.stop_event.is_set():
                    if self.ollama is not None:
                        self.ollama.tick()
                    self.stop_event.wait(0.2)
                if self.stop_event.is_set():
                    self.terminate_child(proc)
                    return 0
                if self.args.once:
                    rc = proc.returncode if proc.returncode is not None else 1
                    if self.log_handle is not None:
                        self.log_handle.close()
                        self.log_handle = None
                    return rc if rc != 0 else 1
                if time.monotonic() - ready_at > 60.0:
                    restarts = 0
                restarts += 1
                if restarts > self.args.max_restarts:
                    print("子进程异常退出超过最大重启次数", file=sys.stderr, flush=True)
                    return 3
                delay = min(self.args.max_backoff, self.args.backoff_base * (2 ** (restarts - 1)))
                print(f"子进程退出码 {proc.returncode}，{delay:.2f}s 后第 {restarts} 次重启", flush=True)
                self.stop_event.wait(delay)
        finally:
            self.terminate_child()
            if self.ollama is not None:
                self.ollama.stop()
            self.release_lock()
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
        return rc


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    py_path = Path(args.python)
    if not py_path.is_absolute():
        default_py = DEFAULT_VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        args.python = str(default_py) if default_py.exists() else sys.executable
    try:
        return Supervisor(args).run()
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

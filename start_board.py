"""Shared entry point for start-linux.sh and start-windows.bat (stdlib only)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import venv
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCK = ROOT / "requirements.lock"
HOST = "127.0.0.1"
WIN = os.name == "nt"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
READY_TIMEOUT = 45
TICKET = "TM_BOARD_LAUNCH_TICKET"


def check_port(port):
    """Never terminate or reuse an unknown listener, even on the loopback interface."""
    with socket.socket() as sock:
        if WIN:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
            return True
        except OSError:
            pass

    def read(path, limit):
        conn = HTTPConnection(HOST, port, timeout=1)
        try:
            conn.request("GET", path)
            res = conn.getresponse()
            return res.read(limit) if res.status == 200 else b""
        finally:
            conn.close()

    try:
        if (json.loads(read("/readyz", 512)) == {"status": "ready"}
                and b'/static/js/board.js' in read("/", 131072)):
            print(f"检测到运行中的看板：http://{HOST}:{port}/ ，未另开服务。请核对项目。")
            return False
    except (OSError, HTTPException, ValueError):
        pass
    raise RuntimeError(f"不能监听 {HOST}:{port}。请检查端口占用，或改用 TM_BOARD_PORT。")


def _lock(f):
    if WIN:
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def setup_lock(directory):
    """Serialize setup only. OS releases the advisory lock even on abrupt exit."""
    with (directory / ".setup.lock").open("a+b") as f:
        try:
            _lock(f)
        except OSError as e:
            raise RuntimeError("另一个启动器正在准备依赖，或目录不可写。请稍后再试。") from e
        yield


def _launcher_home():
    # Keep environments outside the delivery directory and away from the user's main venv.
    if WIN:
        if not os.getenv("LOCALAPPDATA"):
            raise RuntimeError("缺少 LOCALAPPDATA，无法定位用户目录。")
        home = Path(os.environ["LOCALAPPDATA"])
    else:
        home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not home.is_absolute():
        raise RuntimeError("请使用绝对路径作为用户数据目录。")
    base = home / "tm-board" / "launcher"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    return base


class ServiceBusy(RuntimeError):
    pass


@contextmanager
def service_lock(*, launcher=False):
    """Exclude other ports too. Direct 'serve' must prove a launcher handoff or lock itself."""
    root_id = hashlib.sha256(os.fsencode(os.path.normcase(ROOT))).hexdigest()[:24]
    path = _launcher_home() / f".service-{root_id}.lock"
    if path.is_symlink() or (WIN and path.is_junction()):
        raise ServiceBusy("服务锁不能是链接。")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "r+b") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ServiceBusy("服务锁必须是单一普通文件。")
        ticket = os.environ.pop(TICKET, "")
        try:
            _lock(f)
        except OSError as exc:
            # Windows locks byte zero. The digest, not the ticket, starts at byte one.
            f.seek(1)
            if not launcher and ticket and secrets.compare_digest(
                f.read(32), hashlib.sha256(ticket.encode()).digest()
            ):
                yield
                return
            raise ServiceBusy("此目录的看板已在运行或正在更新，请先停止原服务。") from exc
        ticket = secrets.token_hex(32)
        f.seek(1)
        f.write(hashlib.sha256(ticket.encode()).digest())
        f.flush()
        if not launcher and os.path.lexists(ROOT / ".tm-board-update" / "transaction.json"):
            raise ServiceBusy("检测到尚未完成的更新，请改用启动脚本启动看板。")
        yield f.fileno(), ticket


def setup():
    base = _launcher_home()
    directory = base / f"py{sys.version_info.major}.{sys.version_info.minor}"
    exe = directory / ("Scripts/python.exe" if WIN else "bin/python")
    stamp = directory / ".tm-board-lock"
    digest = hashlib.sha256(LOCK.read_bytes()).hexdigest()
    if directory.is_symlink() or (WIN and directory.is_junction()):
        raise RuntimeError("启动环境目录不能是链接。")
    with setup_lock(base):
        if directory.exists() and not (directory / "pyvenv.cfg").is_file():
            raise RuntimeError(f"已有目录不是启动环境，请先检查：{directory}")
        if not exe.is_file():
            print("正在创建项目专用 Python 环境…", flush=True)
            venv.EnvBuilder(with_pip=False, symlinks=not WIN).create(directory)

        probe = [str(exe), "-I", "-B", "-X", "utf8"]
        verify = (
            "import importlib.metadata as m,sys,zoneinfo;"
            "zoneinfo.ZoneInfo('UTC');"
            "sys.exit(any(m.version(name)!=version for name,version in zip("
            "sys.argv[1::2],sys.argv[2::2])))"
        )
        deps = re.findall(r"^([a-zA-Z0-9._-]+)==([^\s;]+)", LOCK.read_text("utf-8"), re.M)
        if not deps:
            raise RuntimeError("requirements.lock 为空或格式错误，请核对交付包。")
        check = probe + ["-c", verify] + [v for item in deps for v in item]
        if stamp.is_file() and stamp.read_text("ascii").strip() == digest:
            if subprocess.run(check, stderr=subprocess.DEVNULL).returncode == 0:
                return exe
        print("首次启动或依赖有变化，按 requirements.lock 安装并校验…", flush=True)
        wheel_dir = os.getenv("TM_BOARD_WHEELHOUSE")
        options = ["--require-hashes", "--only-binary=:all:", "-r", str(LOCK)]
        if wheel_dir:
            wheels = Path(wheel_dir).expanduser().resolve()
            if not wheels.is_dir():
                raise RuntimeError(f"离线依赖目录不存在：{wheels}")
            options += ["--no-index", "--find-links", str(wheels)]

        if importlib.util.find_spec("ensurepip"):
            subprocess.run(probe + ["-m", "ensurepip", "--upgrade"], check=True)
            installer = probe + ["-m", "pip", "--isolated", "--disable-pip-version-check", "install"]
        elif shutil.which("uv"):
            installer = [shutil.which("uv"), "--no-config", "--no-python-downloads"]
            if wheel_dir:
                installer.append("--offline")
            installer += ["pip", "install", "--python", str(exe)]
        elif importlib.util.find_spec("pip"):
            installer = PY + ["-m", "pip", "--isolated", "--disable-pip-version-check",
                              "--python", str(exe), "install"]
        else:
            raise RuntimeError("请先安装对应 Python 的 venv/ensurepip、uv 或 pip 22.3 以上。")
        subprocess.run(installer + options, check=True)
        subprocess.run(check, check=True)
        stamp.write_text(digest, "ascii")
    return exe


def _engine():
    # The shell and batch files use -I. Never add cwd to the launcher's import path.
    path = ROOT / "update_core.py"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("交付包缺少可信的更新组件，请完整解压。")
    spec = importlib.util.spec_from_file_location("update_core", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.UpdateEngine(ROOT)


def _backup_existing(command, env):
    """Run the old CLI's read-only SQLite backup and restore check, never a raw copy."""
    try:
        state = (Path(env["LOCALAPPDATA"]) if WIN else
                 Path(env.get("XDG_STATE_HOME") or Path.home() / ".local/state"))
        db = Path(env.get("TM_BOARD_DB") or state / "tm-board" / "board.sqlite3").expanduser().absolute()
        if any(p.is_symlink() or (WIN and p.is_junction()) for p in db.parents):
            raise ValueError
        try:
            info = db.lstat()
        except FileNotFoundError:
            return True  # A new installation has nothing to back up.
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError
        result = subprocess.run(command + ["backup"], env=env, capture_output=True, check=True, timeout=120)
        report = json.loads(result.stdout)
        if not isinstance(report, dict) or report.get("integrity_check") != "ok" or not report.get("path"):
            raise ValueError
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        print("数据库备份未通过，已暂缓更新。将启动原版本，请检查数据库权限和可用空间。", flush=True)
        return False
    print("已在数据库旁的 backups 目录创建并校验升级前备份。", flush=True)
    return True


def _ready(child, port, nonce):
    deadline = time.monotonic() + READY_TIMEOUT
    while child.poll() is None and time.monotonic() < deadline:
        conn = HTTPConnection(HOST, port, timeout=0.5)
        try:
            conn.request("GET", "/readyz")
            response = conn.getresponse()
            if (response.status == 200 and response.getheader("X-TM-Board-Startup") == nonce
                    and json.loads(response.read(512)) == {"status": "ready"}):
                return child.poll() is None
        except (OSError, HTTPException, ValueError):
            pass
        finally:
            conn.close()
        time.sleep(0.1)
    return False


def _stop_child(child):
    """Only signal the child we started; never discover or kill a process by port."""
    if child.poll() is None:
        try:
            child.send_signal(signal.CTRL_BREAK_EVENT if WIN else signal.SIGTERM)
            child.wait(timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            child.kill()
            child.wait(timeout=5)


def _supervise(engine, args, env, port, fd):
    """A failed candidate must stop before file recovery. None means retry the old service."""
    def interrupt(*_):
        raise KeyboardInterrupt

    signals = (signal.SIGTERM,) if WIN else (signal.SIGTERM, signal.SIGHUP)
    previous = {sig: signal.signal(sig, interrupt) for sig in signals}
    child = None
    rollback = True
    try:
        nonce = secrets.token_hex(32)
        options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WIN
                   else {"pass_fds": (fd,)})
        print("正在验证增量更新后的看板…", flush=True)
        try:
            child = subprocess.Popen(args, env=dict(env, TM_BOARD_STARTUP_NONCE=nonce), **options)
        except OSError:
            return None
        if not _ready(child, port, nonce):
            return None
        # finish_pending owns commit failures and always releases the update lock.
        rollback = False
        engine.finish_pending()
        print("更新已生效，服务已就绪。", flush=True)
        return child.wait()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if child is not None:
            _stop_child(child)
        if rollback:
            engine.rollback_pending()
            print("新版未通过启动验证，已恢复上一个版本。", flush=True)


def main():
    if sys.version_info[:2] not in ((3, 12), (3, 13)):
        raise RuntimeError("需要 Python 3.12 或 3.13。")
    os.chdir(ROOT)
    if not WIN:
        os.umask(0o077)
    for filename in ("app/__main__.py", "app/static/board.html", "migrations/env.py",
                     "requirements.lock"):
        if not (ROOT / filename).is_file():
            raise RuntimeError(f"交付包缺少 {filename}，请完整解压。")
    port = int(os.getenv("TM_BOARD_PORT") or 8765)
    if not 1 <= port <= 65535:
        raise ValueError
    if not check_port(port):
        return 0
    exe = setup()
    with service_lock(launcher=True) as (fd, ticket):
        if not check_port(port):
            return 0
        env = dict(os.environ, TM_BOARD_MAIL_SEND="0", TM_BOARD_DEEPSEEK_ENABLED="0")
        env.pop("TM_BOARD_STARTUP_NONCE", None)
        command = [str(exe), "-E", "-s", "-B", "-X", "utf8", "-m", "app"]
        args = command + ["serve", "--port", str(port)]
        print(f"准备启动。服务就绪后请打开 http://{HOST}:{port}/ ，按 Ctrl+C 停止。", flush=True)
        engine = _engine()
        pending = engine.apply_pending(before_apply=lambda: _backup_existing(command, env))
        # The web process only submits mail from explicit weekly-report confirmations.
        if os.getenv("TM_BOARD_MAIL_SEND") == "1":
            env["TM_BOARD_MAIL_SEND"] = "1"
        env[TICKET] = ticket
        if pending:
            status = _supervise(engine, args, env, port, fd)
            if status is not None:
                return status
            if not check_port(port):
                return 0
        if not WIN:
            os.set_inheritable(fd, True)
            os.execve(str(exe), args, env)
        return subprocess.call(args, env=env)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except subprocess.CalledProcessError:
        sys.exit("准备启动失败。请检查 Python、联网权限或 TM_BOARD_WHEELHOUSE 的平台和版本。")
    except ValueError:
        sys.exit("请检查 TM_BOARD_PORT（1 至 65535）及交付包配置。")
    except (OSError, RuntimeError, ImportError) as exc:
        sys.exit(f"启动失败：{exc}")

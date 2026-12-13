"""Shared entry point for start-linux.sh and start-windows.bat (stdlib only)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import venv
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCK = ROOT / "requirements.lock"
HOST = "127.0.0.1"
WIN = os.name == "nt"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]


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


@contextmanager
def setup_lock(directory):
    """Serialize setup only. OS releases the advisory lock even on abrupt exit."""
    with (directory / ".setup.lock").open("a+b") as f:
        try:
            if WIN:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError("另一个启动器正在准备依赖，或目录不可写。请稍后再试。") from e
        yield


def setup():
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
    if not check_port(port):
        return 0
    os.environ.update(TM_BOARD_MAIL_SEND="0", TM_BOARD_DEEPSEEK_ENABLED="0")
    args = [str(exe), "-E", "-s", "-B", "-X", "utf8", "-m", "app", "serve", "--port", str(port)]
    print(f"准备启动。服务就绪后请打开 http://{HOST}:{port}/ ，按 Ctrl+C 停止。", flush=True)
    if not WIN:
        os.execv(str(exe), args)
    return subprocess.call(args)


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

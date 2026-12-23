from __future__ import annotations

import builtins
import io
import os
import socket
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from hypothesis import settings
from hypothesis.database import DirectoryBasedExampleDatabase

from app.platform import sandbox
from app.platform.db.migrate import migrate
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = Path("/home/chialitung/.local/share/tm-board2-dev/venv")

settings.register_profile(
    "sandbox",
    database=DirectoryBasedExampleDatabase(str(ROOT / ".runtime" / "hypothesis")),
)
settings.load_profile("sandbox")


def _assert_write_allowed(target) -> None:
    if isinstance(target, int):
        return
    p = Path(os.fspath(target))
    resolved = p.resolve(strict=False)
    if str(resolved) == "/dev/null":
        return
    if resolved.is_relative_to(ROOT) or resolved.is_relative_to(VENV_DIR):
        return
    raise AssertionError(f"禁止写入沙箱外路径: {resolved}")


def _assert_db_allowed(database) -> None:
    if not isinstance(database, (str, Path)) or str(database) == ":memory:":
        return
    raw = str(database)
    if raw.startswith("file:"):
        parsed = urlsplit(raw)
        if parsed.scheme == "file":
            path = Path(parsed.path)
        else:
            return
    else:
        path = Path(raw)
    if sandbox.is_blacklisted(path):
        raise AssertionError(f"测试禁止连接 1.0 SQLite 路径: {path}")


@pytest.fixture(autouse=True)
def isolation_guard(monkeypatch):
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _loopback_addr(address) -> bool:
        if isinstance(address, tuple) and address:
            return str(address[0]).split("%")[0] in ("127.0.0.1", "::1", "localhost")
        return False

    def guarded_connect(self, address):
        if not _loopback_addr(address):
            raise AssertionError(f"测试禁止非回环网络外连: {address}")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        if not _loopback_addr(address):
            raise AssertionError(f"测试禁止非回环网络外连: {address}")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)

    real_sqlite_connect = sqlite3.connect

    def guarded_sqlite_connect(*args, **kwargs):
        database = kwargs.get("database", args[0] if args else None)
        _assert_db_allowed(database)
        return real_sqlite_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", guarded_sqlite_connect)

    real_b_open = builtins.open
    real_io_open = io.open
    real_os_open = os.open

    def guarded_b_open(file, mode="r", *args, **kwargs):
        if any(ch in mode for ch in "wxa+"):
            _assert_write_allowed(file)
        return real_b_open(file, mode, *args, **kwargs)

    def guarded_io_open(file, mode="r", *args, **kwargs):
        if any(ch in mode for ch in "wxa+"):
            _assert_write_allowed(file)
        return real_io_open(file, mode, *args, **kwargs)

    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def guarded_os_open(file, flags, *args, **kwargs):
        if flags & write_flags:
            _assert_write_allowed(file)
        return real_os_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_b_open)
    monkeypatch.setattr(io, "open", guarded_io_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    yield


@pytest.fixture
def db_path(tmp_path) -> Path:
    p = tmp_path / "db" / "board.sqlite3"
    migrate(p)
    return p


@pytest.fixture
def app(db_path: Path):
    return create_app(db_path, sse_heartbeat_seconds=0.25)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_headers(client):
    resp = client.get("/api/v2/session")
    assert resp.status_code == 200
    token = resp.json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}

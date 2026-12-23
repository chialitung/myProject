from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True)
def non_loopback_guard(monkeypatch):
    violations = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def is_loopback(address) -> bool:
        return isinstance(address, tuple) and bool(address) and str(address[0]).split("%")[0] in (
            "127.0.0.1", "::1", "localhost",
        )

    def guarded_connect(self, address):
        if not is_loopback(address):
            violations.append(address)
            raise AssertionError(f"非回环 socket 连接被禁止: {address}")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        if not is_loopback(address):
            violations.append(address)
            raise AssertionError(f"非回环 socket connect_ex 被禁止: {address}")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    yield violations
    assert violations == []

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

from app.api.ai import get_ai_gateway_dep, router as ai_router
from app.api.knowledge import router as knowledge_router
from app.api.settings_ai import router as settings_ai_router
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.integration import register_ai_jobs
from app.platform.config import paths_for_db
from tests.router_test_utils import build_test_app


@pytest.fixture
def app(db_path):
    application = build_test_app(
        db_path,
        [ai_router, knowledge_router, settings_ai_router],
        start_background=False,
        enable_jobs=True,
        sse_heartbeat_seconds=0.5,
        outbox_poll_seconds=0.05,
    )
    register_ai_jobs(application.state.ctx)
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        session = c.get("/api/v2/session")
        assert session.status_code == 200
        token = session.json()["data"]["csrf_token"]
        c.headers.update({"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"})
        yield c


@pytest.fixture
def fake_gateway(app):
    fp = FakeProvider(by_purpose={"material_extract": {"items": []}})
    gw = AiGateway(app.state.ctx.db_path, paths_for_db(app.state.ctx.db_path).config_dir, provider=fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    yield fp, gw
    app.dependency_overrides.pop(get_ai_gateway_dep, None)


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
            raise AssertionError(f"契约测试禁止非回环连接: {address}")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        if not is_loopback(address):
            violations.append(address)
            raise AssertionError(f"契约测试禁止非回环 connect_ex: {address}")
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    yield violations
    assert violations == []

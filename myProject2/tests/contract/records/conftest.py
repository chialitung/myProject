from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.records import router
from app.main import create_app
from app.platform.db import engine


@pytest.fixture
def app(db_path: Path):
    app = create_app(db_path, start_background=False, enable_jobs=False)
    app.include_router(router)
    catchalls = [r for r in app.router.routes if getattr(r, "path", "") == "/{full_path:path}"]
    rest = [r for r in app.router.routes if getattr(r, "path", "") != "/{full_path:path}"]
    app.router.routes[:] = rest + catchalls
    return app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_headers(client):
    resp = client.get("/api/v2/session")
    return {
        "X-CSRF-Token": resp.json()["data"]["csrf_token"],
        "X-Requested-With": "XMLHttpRequest",
    }


@pytest.fixture
def stage_env(client):
    conn = engine.connect(client.app.state.db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '契约模块')")
        conn.execute("INSERT INTO stages (id, module_id, stage_key, name) VALUES (11, 1, 'dev', '开发')")
    finally:
        conn.close()
    return 11

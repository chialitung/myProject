from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.records import router
from app.main import create_app
from app.platform.db import engine


def mount_records_app(db_path: Path):
    app = create_app(db_path, start_background=False, enable_jobs=False)
    app.include_router(router)
    catchalls = [r for r in app.router.routes if getattr(r, "path", "") == "/{full_path:path}"]
    rest = [r for r in app.router.routes if getattr(r, "path", "") != "/{full_path:path}"]
    app.router.routes[:] = rest + catchalls
    return app


@pytest.fixture
def app(db_path: Path):
    return mount_records_app(db_path)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_headers(client):
    resp = client.get("/api/v2/session")
    assert resp.status_code == 200
    return {
        "X-CSRF-Token": resp.json()["data"]["csrf_token"],
        "X-Requested-With": "XMLHttpRequest",
    }


@pytest.fixture
def seeded(client, csrf_headers):
    conn = engine.connect(client.app.state.db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '模块一'), (2, '模块二')")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name) VALUES "
            "(11, 1, 'dev', '开发'), (12, 1, 'st', '测试'), (21, 2, 'dev', '二组开发')"
        )
    finally:
        conn.close()
    return client, csrf_headers

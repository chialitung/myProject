from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.requirements import router as requirements_router
from app.api.views import router as views_router
from app.api.workspace import router as workspace_router
from app.main import create_app
from app.platform.db.migrate import migrate
from app.platform.sandbox import RUNTIME_DIR


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    migrate(db_path)
    app = create_app(db_path, start_background=False)
    app.include_router(workspace_router)
    app.include_router(requirements_router)
    app.include_router(views_router)
    routes = app.router.routes
    catch_all = [r for r in routes if getattr(r, "path", "") == "/{full_path:path}"]
    app.router.routes[:] = [r for r in routes if getattr(r, "path", "") != "/{full_path:path}"] + catch_all
    return app


@pytest.fixture
def client(app):
    before = set((RUNTIME_DIR / "exports").glob("*")) if (RUNTIME_DIR / "exports").exists() else set()
    with TestClient(app) as c:
        yield c
    exports = RUNTIME_DIR / "exports"
    if exports.exists():
        for f in exports.iterdir():
            if f not in before and f.is_file():
                try:
                    f.unlink()
                except OSError:
                    pass


@pytest.fixture
def csrf_headers(client):
    token = client.get("/api/v2/session").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}

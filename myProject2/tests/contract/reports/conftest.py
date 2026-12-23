from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.diagnostics import router as diagnostics_router
from app.api.reminders import router as reminders_router
from app.api.reports import router as reports_router
from app.api.settings_smtp import router as settings_smtp_router
from app.platform.mail.mailer import clear_mailer_factory
from tests.router_test_utils import build_test_app

ROUTERS = [reports_router, reminders_router, settings_smtp_router, diagnostics_router]


@pytest.fixture
def app_instance(db_path: Path):
    return build_test_app(
        db_path,
        ROUTERS,
        start_background=False,
        enable_jobs=False,
    )


@pytest.fixture
def client(app_instance):
    with TestClient(app_instance) as c:
        yield c
    clear_mailer_factory(app_instance.state.ctx.db_path)


@pytest.fixture
def h(client) -> dict[str, str]:
    resp = client.get("/api/v2/session")
    assert resp.status_code == 200
    return {
        "X-CSRF-Token": resp.json()["data"]["csrf_token"],
        "X-Requested-With": "XMLHttpRequest",
    }

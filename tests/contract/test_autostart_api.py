from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.board_extras import router as board_extras_router
from app.errors import AppError
from tests.router_test_utils import build_test_app


@pytest.fixture
def aclient(db_path, monkeypatch):
    state = {"enabled": False}
    calls: list[bool] = []

    def fake_get():
        return {"enabled": state["enabled"], "supported": True, "platform": "linux", "method": "systemd"}

    def fake_set(enabled: bool):
        calls.append(enabled)
        state["enabled"] = enabled
        return fake_get()

    monkeypatch.setattr("app.api.board_extras.get_autostart", fake_get)
    monkeypatch.setattr("app.api.board_extras.set_autostart", fake_set)
    app = build_test_app(db_path, [board_extras_router], start_background=False, enable_jobs=False)
    with TestClient(app) as client:
        client.autostart_calls = calls  # type: ignore[attr-defined]
        yield client


@pytest.fixture
def ah(aclient):
    resp = aclient.get("/api/v2/session")
    token = resp.json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


def test_autostart_get_and_put_without_if_match(aclient, ah):
    r = aclient.get("/api/v2/settings/autostart")
    assert r.status_code == 200
    assert r.json()["data"] == {"enabled": False, "supported": True, "platform": "linux", "method": "systemd"}

    put = aclient.put("/api/v2/settings/autostart", json={"enabled": True}, headers=ah)
    assert put.status_code == 200, put.text
    assert put.json()["data"]["enabled"] is True
    assert aclient.autostart_calls == [True]


def test_autostart_put_rejects_non_bool_and_extra_fields(aclient, ah):
    for bad in ({}, {"enabled": "true"}, {"enabled": 1}, {"enabled": None}, {"enabled": True, "x": 1}, [True]):
        r = aclient.put("/api/v2/settings/autostart", json=bad, headers=ah)
        assert r.status_code == 422, (bad, r.text)
    assert aclient.autostart_calls == []


def test_autostart_failure_returns_app_error(aclient, ah, monkeypatch):
    def fail(enabled: bool):
        raise AppError("autostart_failed", "启用开机自启动失败：请检查 systemd 用户服务状态后重试", 500)

    monkeypatch.setattr("app.api.board_extras.set_autostart", fail)
    r = aclient.put("/api/v2/settings/autostart", json={"enabled": True}, headers=ah)
    assert r.status_code == 500
    assert "systemd" in r.json()["error"]["message"]

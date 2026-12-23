"""Contract tests for board preferences and report context settings APIs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.board_extras import router as board_extras_router
from app.modules.reports.application.facts import build_facts
from app.modules.reports.domain.facts import find_ungrounded_numbers
from app.platform.db import engine
from tests.router_test_utils import build_test_app


@pytest.fixture
def bclient(db_path):
    app = build_test_app(db_path, [board_extras_router], start_background=False, enable_jobs=False)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def bh(bclient):
    resp = bclient.get("/api/v2/session")
    assert resp.status_code == 200
    token = resp.json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


def test_board_preferences_defaults_and_persistence(bclient, bh):
    r = bclient.get("/api/v2/settings/board-preferences")
    assert r.status_code == 200
    body = r.json()
    assert body["revision"] == 0
    data = body["data"]
    assert data["workScope"] == "all" and data["agendaOrder"] == "new"
    assert data["revision"] == 0 and data["reporter_stakeholder_id"] is None
    assert data["timezone"] == "Asia/Shanghai" and data["business_date"]

    put = bclient.put(
        "/api/v2/settings/board-preferences",
        json={"workScope": "week", "agendaOrder": "due", "revision": 0},
        headers=bh,
    )
    assert put.status_code == 200, put.text
    assert put.json()["data"]["revision"] == 1 and put.json()["revision"] == 1
    assert put.headers.get("etag") == '"rev-1"'

    again = bclient.get("/api/v2/settings/board-preferences")
    assert again.json()["data"]["workScope"] == "week"
    assert again.json()["data"]["agendaOrder"] == "due"
    assert again.json()["revision"] == 1


def test_board_preferences_validation_and_optimistic_lock(bclient, bh):
    for bad in ({"workScope": "bad"}, {"workScope": 123}, {"agendaOrder": "old"}, {"agendaOrder": None}):
        r = bclient.put("/api/v2/settings/board-preferences", json=bad, headers=bh)
        assert r.status_code == 422, r.text
        assert r.json()["error"]["code"] == "field_error"

    for bad_id in (0, -2, True, "12"):
        r = bclient.put(
            "/api/v2/settings/board-preferences", json={"reporter_stakeholder_id": bad_id}, headers=bh
        )
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "field_error"

    stale_body = bclient.put(
        "/api/v2/settings/board-preferences", json={"workScope": "late", "revision": 9}, headers=bh
    )
    assert stale_body.status_code == 412

    stale_etag = bclient.put(
        "/api/v2/settings/board-preferences",
        json={"workScope": "late"},
        headers={**bh, "If-Match": '"rev-9"'},
    )
    assert stale_etag.status_code == 412

    ok_etag = bclient.put(
        "/api/v2/settings/board-preferences",
        json={"workScope": "late", "reporter_stakeholder_id": 7},
        headers={**bh, "If-Match": '"rev-0"'},
    )
    assert ok_etag.status_code == 200
    assert ok_etag.json()["data"]["reporter_stakeholder_id"] == 7

    no_rev = bclient.put("/api/v2/settings/board-preferences", json={"workScope": "next"}, headers=bh)
    assert no_rev.status_code == 200

    only_rid = bclient.put(
        "/api/v2/settings/board-preferences", json={"reporter_stakeholder_id": None}, headers=bh
    )
    assert only_rid.status_code == 200
    data = only_rid.json()["data"]
    assert data["reporter_stakeholder_id"] is None and data["workScope"] == "next"


def test_report_context_api_and_facts_integration(bclient, bh, db_path):
    default = bclient.get("/api/v2/settings/report-context")
    assert default.status_code == 200
    assert default.json()["data"] == {
        "purpose": "", "scope": "", "focus": "", "revision": 0, "updated_at": "",
    }

    conn = engine.connect(db_path)
    try:
        before = build_facts(conn, "2026-12-22", "2026-12-22")["report_context"]
        assert before == {"purpose": "", "scope": "", "focus": ""}
    finally:
        conn.close()

    payload = {"purpose": "服务 99731 台设备的数字工厂", "scope": "一期交付范围", "focus": "按期上线", "revision": 0}
    saved = bclient.put("/api/v2/settings/report-context", json=payload, headers=bh)
    assert saved.status_code == 200, saved.text
    sdata = saved.json()["data"]
    assert sdata["purpose"] == payload["purpose"] and sdata["revision"] == 1 and sdata["updated_at"]
    assert saved.json()["revision"] == 1

    got = bclient.get("/api/v2/settings/report-context")
    assert got.json()["data"]["scope"] == "一期交付范围" and got.json()["data"]["revision"] == 1

    for bad in ({"purpose": "x" * 4001}, {"scope": 123}, {"focus": None}):
        r = bclient.put("/api/v2/settings/report-context", json=bad, headers=bh)
        assert r.status_code == 422 and r.json()["error"]["code"] == "field_error"

    assert bclient.put("/api/v2/settings/report-context", json={**payload, "revision": 0}, headers=bh).status_code == 412
    conflict_h = bclient.put(
        "/api/v2/settings/report-context", json=payload, headers={**bh, "If-Match": '"rev-0"'}
    )
    assert conflict_h.status_code == 412

    ok_h = bclient.put(
        "/api/v2/settings/report-context",
        json=payload,
        headers={**bh, "If-Match": '"rev-1"'},
    )
    assert ok_h.status_code == 200 and ok_h.json()["data"]["revision"] == 2

    conn = engine.connect(db_path)
    try:
        facts = build_facts(conn, "2026-12-22", "2026-12-22")
        assert facts["report_context"] == {
            "purpose": payload["purpose"], "scope": payload["scope"], "focus": payload["focus"],
        }
        assert find_ungrounded_numbers("背景提到服务 99731 台设备", facts) == []
    finally:
        conn.close()

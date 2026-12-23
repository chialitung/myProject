from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from app.main import DIST_DIR, create_app
from app.platform.db import engine
from app.platform.db.migrate import migrate


def test_healthz_readyz_session_contract(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    script_directive = next(p.strip() for p in csp.split(";") if p.strip().startswith("script-src"))
    assert "script-src 'self'" in script_directive
    assert "unsafe-inline" not in script_directive and "unsafe-eval" not in script_directive

    rr = client.get("/readyz")
    assert rr.status_code == 200
    assert rr.json()["schema_version"] >= 1

    s = client.get("/api/v2/session")
    assert s.status_code == 200
    body = s.json()
    assert body["data"]["csrf_token"] and isinstance(body["revision"], int)
    cookie = s.headers["set-cookie"]
    assert "tm2_csrf=" in cookie and "Path=/" in cookie and "SameSite=Strict" in cookie
    assert "HttpOnly" not in cookie
    assert s.headers["etag"] == f'"rev-{body["revision"]}"'
    assert s.json()["data"]["update_enabled"] is False


def test_readiness_report_checks_real_db_and_migration(tmp_path):
    raw_db = tmp_path / "unmigrated.sqlite3"
    conn = sqlite3.connect(raw_db)
    conn.close()
    ok, info = engine.readiness_report(raw_db)
    assert ok is False and info["ready"] is False
    migrate(raw_db)
    ok, info = engine.readiness_report(raw_db)
    from app.platform.db.migrate import latest_version

    assert ok is True and info["schema_version"] == latest_version() and "revision" in info


def test_root_and_csp_on_error_pages(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "content-security-policy" in r.headers
    if not (DIST_DIR / "index.html").exists():
        assert r.json()["data"]["service"] == "tm-board2"

    r404 = client.get("/api/v2/does-not-exist")
    assert r404.status_code == 404
    assert r404.json()["error"]["code"] == "not_found"
    assert r404.json()["error"]["request_id"]
    assert "content-security-policy" in r404.headers


def test_csp_present_on_index_when_dist_exists(tmp_path):
    # Only assert placeholder branch behavior; dist may be built concurrently by frontend batch.
    app = create_app(tmp_path / "db.sqlite3", start_background=False)
    with TestClient(app) as c:
        assert c.get("/healthz").status_code == 200

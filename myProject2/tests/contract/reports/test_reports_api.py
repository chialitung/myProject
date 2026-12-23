"""Contract tests for /api/v2/reports routes, ETag, hand-edit guard and offline HTML."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.api.reports import router as reports_router
from app.modules.reports.application import service as report_service
from tests.router_test_utils import build_test_app

REPORT_DATE = "2026-12-22"


def create_run(client, h, *, key="rk-1", report_date=REPORT_DATE) -> tuple[str, dict]:
    r = client.post(
        "/api/v2/reports/runs",
        json={"report_date": report_date},
        headers={**h, "Idempotency-Key": key},
    )
    assert r.status_code == 201, r.text
    assert r.headers.get("etag") == '"rev-1"'
    data = r.json()["data"]
    assert data["status"] == "draft"
    assert data["quality_review"] == "passed"
    assert data["model"] == ""
    assert len(data["slots"]) == 4
    return data["id"], r.json()


def test_create_idempotency_and_list_get_contract(client, h):
    r_no_key = client.post("/api/v2/reports/runs", json={"report_date": REPORT_DATE}, headers=h)
    assert r_no_key.status_code == 422

    run_id, body = create_run(client, h, key="same-key")
    replay = client.post(
        "/api/v2/reports/runs", json={"report_date": REPORT_DATE}, headers={**h, "Idempotency-Key": "same-key"}
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["id"] == run_id
    reused = client.post(
        "/api/v2/reports/runs", json={"report_date": "2026-12-23"}, headers={**h, "Idempotency-Key": "same-key"}
    )
    assert reused.status_code == 409 and reused.json()["error"]["code"] == "idempotency_key_reused"

    lst = client.get("/api/v2/reports/runs")
    assert lst.status_code == 200 and lst.json()["data"]["items"][0]["id"] == run_id
    detail = client.get(f"/api/v2/reports/runs/{run_id}")
    assert detail.status_code == 200
    assert detail.headers["etag"] == '"rev-1"' and detail.json()["revision"] == 1
    assert len(detail.json()["data"]["slots"]) == 4
    missing = client.get("/api/v2/reports/runs/nope")
    assert missing.status_code == 404

    bad_date = client.post(
        "/api/v2/reports/runs", json={"report_date": "2026-02-30"}, headers={**h, "Idempotency-Key": "bad-date"}
    )
    assert bad_date.status_code == 422


def test_independent_run_revisions_and_if_match(client, h):
    run_a, _ = create_run(client, h, key="a")
    run_b, _ = create_run(client, h, key="b")

    # Advance global workspace revision via unrelated write.
    client.post(
        "/api/v2/reminders/plans",
        json={
            "name": "干扰计划",
            "schedule": {"kind": "daily", "time": "09:00"},
            "scope": {"recipients": ["a@example.com"]},
        },
        headers={**h, "Idempotency-Key": "noise"},
    )

    missing = client.patch(f"/api/v2/reports/runs/{run_a}/slots/overview", json={"narrative_md": "x"}, headers=h)
    assert missing.status_code == 428 and missing.json()["error"]["code"] == "precondition_required"
    stale = client.patch(
        f"/api/v2/reports/runs/{run_a}/slots/overview",
        json={"narrative_md": "x"},
        headers={**h, "If-Match": '"rev-99"'},
    )
    assert stale.status_code == 412 and stale.json()["error"]["code"] == "revision_conflict"
    assert stale.json()["error"]["details"]["current_revision"] == 1

    # Run A uses rev-1 -> rev-2.
    ra = client.patch(
        f"/api/v2/reports/runs/{run_a}/slots/overview",
        json={"narrative_md": "A 的手改内容 42"},
        headers={**h, "If-Match": '"rev-1"'},
    )
    assert ra.status_code == 200 and ra.headers["etag"] == '"rev-2"'
    assert ra.json()["data"]["edited_by_user"] == 1 and ra.json()["data"]["version"] == 2

    # Run B still uses its own rev-1 without conflict.
    rb = client.patch(
        f"/api/v2/reports/runs/{run_b}/slots/risks",
        json={"narrative_md": "B 独立修改"},
        headers={**h, "If-Match": '"rev-1"'},
    )
    assert rb.status_code == 200 and rb.headers["etag"] == '"rev-2"'
    ga = client.get(f"/api/v2/reports/runs/{run_a}").json()["data"]
    assert next(s for s in ga["slots"] if s["slot_key"] == "overview")["narrative_md"] == "A 的手改内容 42"
    detail_b = client.get(f"/api/v2/reports/runs/{run_b}").json()["data"]
    assert next(s for s in detail_b["slots"] if s["slot_key"] == "risks")["narrative_md"] == "B 独立修改"


def test_hand_edit_preserved_and_ai_consent_and_scope_changed(client, h, db_path, monkeypatch):
    run_id, _ = create_run(client, h, key="gen")
    patch = client.patch(
        f"/api/v2/reports/runs/{run_id}/slots/overview",
        json={"narrative_md": "手改锁定文本 77"},
        headers={**h, "If-Match": '"rev-1"'},
    )
    assert patch.status_code == 200

    # use_ai=True without approve_external -> 409 and no changes.
    denied = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": True},
        headers={**h, "If-Match": '"rev-2"'},
    )
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "external_consent_required"
    assert client.get(f"/api/v2/reports/runs/{run_id}").json()["revision"] == 2

    # Local template generate (quick refresh) skips hand-edited slot.
    g_local = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": False},
        headers={**h, "If-Match": '"rev-2"'},
    )
    assert g_local.status_code == 200
    assert g_local.json()["revision"] == 3 and g_local.json()["data"]["model"] == ""
    overview = next(s for s in g_local.json()["data"]["slots"] if s["slot_key"] == "overview")
    assert overview["narrative_md"] == "手改锁定文本 77" and overview["edited_by_user"] == 1

    # AI generate with approve_external=True using stubbed llm_call (no gateway import needed).
    def fake_llm(system, payload, schema):
        return {
            "slots": [
                {"slot_key": s["slot_key"], "narrative_md": "AI 改写文本，不涉及具体数字", "cited_fact_ids": []}
                for s in payload["slots"]
            ]
        }

    monkeypatch.setattr(report_service, "build_llm_call", lambda ctx, allow_external: fake_llm)
    g_ai = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": True, "approve_external": True},
        headers={**h, "If-Match": '"rev-3"'},
    )
    assert g_ai.status_code == 200
    assert g_ai.json()["data"]["quality_review"] == "passed" and g_ai.json()["data"]["model"] != ""
    overview = next(s for s in g_ai.json()["data"]["slots"] if s["slot_key"] == "overview")
    assert overview["narrative_md"] == "手改锁定文本 77"

    # Workspace facts change -> AI scope_hash changes -> finalize rejects with 409 scope_changed.
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("INSERT INTO modules (id, project_id, name, order_no) VALUES (901, 1, '范围变更模块', 999)")
        conn.commit()
    finally:
        conn.close()
    blocked = client.post(
        f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-4"'}
    )
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "scope_changed"

    # Re-generate to re-bind scope, then finalize succeeds.
    regen = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": True, "approve_external": True},
        headers={**h, "If-Match": '"rev-4"'},
    )
    assert regen.status_code == 200
    fin = client.post(
        f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-5"'}
    )
    assert fin.status_code == 200 and fin.json()["data"]["status"] == "finalized"


def test_lazy_gateway_llm_call_integration(client, h, monkeypatch):
    from types import SimpleNamespace

    from app.modules.ai import gateway as m3_gateway

    class FakeGw:
        def __init__(self):
            self.requests = []

        def complete_structured(self, req):
            self.requests.append(req)
            assert req.purpose == "narrative" and req.allow_external is True
            slots = [
                {"slot_key": s["slot_key"], "narrative_md": f"AI 撰写 {s['title']} 摘要，无新增数字", "cited_fact_ids": []}
                for s in req.user_payload["slots"]
            ]
            return SimpleNamespace(data={"slots": slots}, model="fake-model")

    fake_gw = FakeGw()
    monkeypatch.setattr(m3_gateway, "get_ai_gateway", lambda ctx: fake_gw)
    run_id, _ = create_run(client, h, key="lazy-gw")
    r = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": True, "approve_external": True},
        headers={**h, "If-Match": '"rev-1"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["quality_review"] == "passed"
    assert len(fake_gw.requests) == 1


def test_review_required_blocks_finalize(client, h, monkeypatch):
    run_id, _ = create_run(client, h, key="rev-req")

    def bad_llm(system, payload, schema):
        return {"slots": [{"slot_key": s["slot_key"], "narrative_md": "数字 888888"} for s in payload["slots"]]}

    monkeypatch.setattr(report_service, "build_llm_call", lambda ctx, allow_external: bad_llm)
    g = client.post(
        f"/api/v2/reports/runs/{run_id}/generate",
        json={"use_ai": True, "approve_external": True},
        headers={**h, "If-Match": '"rev-1"'},
    )
    assert g.status_code == 200 and g.json()["data"]["quality_review"] == "review_required"
    fin = client.post(
        f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": f'"rev-{g.json()["revision"]}"'}
    )
    assert fin.status_code == 409 and fin.json()["error"]["code"] == "quality_review_required"


def test_finalize_immutable_artifacts_and_download(client, h, db_path):
    run_id, _ = create_run(client, h, key="fin")
    fin = client.post(
        f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-1"'}
    )
    assert fin.status_code == 200
    data = fin.json()["data"]
    art = data["artifact"]
    assert art["send_status"] == "not_sent"
    fpath = Path(art["file_path"])
    assert fpath.is_file()
    assert hashlib.sha256(fpath.read_bytes()).hexdigest() == art["artifact_sha"]

    conn = sqlite3.connect(str(db_path))
    try:
        db_sha = conn.execute("SELECT artifact_sha FROM report_artifacts WHERE id = ?", (art["id"],)).fetchone()[0]
    finally:
        conn.close()
    assert db_sha == art["artifact_sha"]

    # PATCH after finalize returns 409 report_finalized.
    after = client.patch(
        f"/api/v2/reports/runs/{run_id}/slots/overview",
        json={"narrative_md": "试图改定稿"},
        headers={**h, "If-Match": f'"rev-{data["revision"]}"'},
    )
    assert after.status_code == 409 and after.json()["error"]["code"] == "report_finalized"

    arts = client.get(f"/api/v2/reports/runs/{run_id}/artifacts")
    assert arts.status_code == 200 and len(arts.json()["data"]["items"]) == 1
    dl = client.get(f"/api/v2/reports/artifacts/{art['id']}/download")
    assert dl.status_code == 200
    assert dl.content == fpath.read_bytes()
    assert "attachment" in dl.headers.get("content-disposition", "")
    assert "default-src 'none'" in dl.text
    assert "style-src 'unsafe-inline'" in dl.text

    html_view = client.get(f"/api/v2/reports/runs/{run_id}/html")
    assert html_view.status_code == 200 and "项目进展周报" in html_view.text


def test_offline_html_zero_external_requests_in_browser(client, h):
    run_id, _ = create_run(client, h, key="html")
    client.patch(
        f"/api/v2/reports/runs/{run_id}/slots/overview",
        json={"narrative_md": "概览 <script>alert(1)</script> 纯文本展示"},
        headers={**h, "If-Match": '"rev-1"'},
    )
    fin = client.post(
        f"/api/v2/reports/runs/{run_id}/finalize", json={}, headers={**h, "If-Match": '"rev-2"'}
    )
    assert fin.status_code == 200
    art = fin.json()["data"]["artifact"]
    html_text = Path(art["file_path"]).read_text(encoding="utf-8")
    assert "<script" not in html_text.lower()
    assert "&lt;script&gt;" in html_text  # escaped user input, no XSS
    assert 'http-equiv="Content-Security-Policy"' in html_text

    # Launch local Chrome with profile on native /tmp (Chrome crashes on FUSE profile dirs).
    from playwright.sync_api import sync_playwright

    prev_tmpdir = os.environ.get("TMPDIR")
    old_tempdir = tempfile.tempdir
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"
    browser = None
    try:
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.launch(
                executable_path="/usr/bin/google-chrome",
                headless=True,
                args=["--no-sandbox", "--disable-gpu"],
            )
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            seen_urls: list[str] = []
            external_urls: list[str] = []

            def handler(route):
                url = route.request.url
                seen_urls.append(url)
                if url.startswith(("http://", "https://")):
                    external_urls.append(url)
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handler)
            page.goto(Path(art["file_path"]).as_uri(), wait_until="load")
            assert external_urls == []
            meta = page.get_attribute('meta[http-equiv="Content-Security-Policy"]', "content")
            assert meta and "default-src 'none'" in meta and "script-src 'none'" in meta
            assert page.locator("script").count() == 0
            assert page.locator(".kpi").count() >= 1
            assert page.title().startswith("项目周报")
        finally:
            if browser is not None:
                browser.close()
            pw.stop()
    finally:
        if prev_tmpdir is not None:
            os.environ["TMPDIR"] = prev_tmpdir
        tempfile.tempdir = old_tempdir


def test_cross_db_isolation(client, h, tmp_path):
    run_id, _ = create_run(client, h, key="iso")
    other_db = tmp_path / "other" / "board.sqlite3"
    app2 = build_test_app(other_db, [reports_router], start_background=False, enable_jobs=False)
    from fastapi.testclient import TestClient

    with TestClient(app2) as c2:
        assert c2.get(f"/api/v2/reports/runs/{run_id}").status_code == 404
        assert c2.get("/api/v2/reports/runs").json()["data"]["items"] == []

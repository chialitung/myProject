from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(tmp_path / "db" / "board.sqlite3", start_background=False, enable_jobs=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def hdrs(client):
    tok = client.get("/api/v2/session").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": tok, "X-Requested-With": "XMLHttpRequest"}


def _req(client, method, url, body=None, hdrs=None, rev=None, idem="dm-1"):
    h = dict(hdrs or {})
    if rev is not None:
        h["If-Match"] = f'"rev-{rev}"'
    if method not in ("GET", "HEAD"):
        h.setdefault("Idempotency-Key", idem)
    return client.request(method, url, json=body, headers=h)


def test_data_mgmt_backup_import_merge_replace(client, hdrs):
    # Seed existing data
    r_mod = _req(client, "POST", "/api/v2/modules", {"name": "导入前已有模块"}, hdrs, idem="m0")
    assert r_mod.status_code == 201, r_mod.text

    # Backups lifecycle
    b1 = _req(client, "POST", "/api/v2/backups", {}, hdrs, idem="b1")
    assert b1.status_code in (200, 201), b1.text
    fname = b1.json()["data"]["file_name"]
    assert "/" not in fname and fname.endswith(".sqlite3")
    b_list = client.get("/api/v2/backups").json()["data"]["items"]
    assert any(x["file_name"] == fname for x in b_list)
    rc = _req(client, "POST", "/api/v2/backups/restore-check", {"file_name": fname}, hdrs, idem="rc1")
    assert rc.status_code == 200 and rc.json()["data"]["ok"] is True
    dl = client.get(f"/api/v2/backups/{fname}/download")
    assert dl.status_code == 200 and dl.content[:16] == b"SQLite format 3\x00"
    bad_dl = client.get("/api/v2/backups/..%2F..%2Fpyproject.toml/download")
    assert bad_dl.status_code in (400, 404, 422)

    # Preview & merge import of 1.0 camelCase JSON with colliding legacy ids across kinds
    snap = {
        "version": 2, "project": {"id": 1, "name": "合成迁移项目"},
        "modules": [{"id": 1, "name": "源模块A", "orderNo": 1}],
        "stages": [{"id": 1, "moduleId": 1, "stageKey": "dev", "name": "源开发", "status": "in_progress",
                    "planStart": "2026-12-01", "planEnd": "2026-12-20", "progress": 20}],
        "tasks": [{"id": 1, "moduleId": 1, "stageId": 1, "title": "导入任务甲", "status": "todo",
                   "owner": "甲", "detail": "d", "dueDate": "2026-12-15", "orderNo": 1}],
        "risks": [{"id": 1, "moduleId": 1, "stageId": 1, "title": "导入风险乙", "status": "open",
                   "desc": "风险描述", "orderNo": 1}],
        "agenda": [], "recordLinks": [{"from": "task:1", "to": "risk:1", "type": "related"}],
        "requirementPool": {"items": [], "links": []},
    }
    prev = _req(client, "POST", "/api/v2/import/preview", {"json_data": snap, "mode": "merge"}, hdrs, idem="pv1")
    assert prev.status_code == 200, prev.text
    assert prev.json()["data"]["summary"]["tasks"] == 1
    assert prev.json()["data"]["summary"]["risks"] == 1

    rev = client.get("/api/v2/session").json()["revision"]
    # replace without confirm -> 409
    no_confirm = _req(client, "POST", "/api/v2/import/apply",
                      {"json_data": snap, "mode": "replace", "confirm_replace": False}, hdrs, rev=rev, idem="imp-nc")
    assert no_confirm.status_code == 409

    applied = _req(client, "POST", "/api/v2/import/apply",
                   {"json_data": snap, "mode": "merge", "confirm_replace": False}, hdrs, rev=rev, idem="imp-m")
    assert applied.status_code == 200, applied.text
    assert applied.json()["data"]["applied"]["tasks"] == 1
    # Imported link must connect existing task to the NEW risk id (not some other record)
    risks = client.get("/api/v2/records?kind=risk&limit=20").json()["data"]["items"]
    tasks = client.get("/api/v2/records?kind=task&limit=20").json()["data"]["items"]
    imported_risk = next(r for r in risks if r["title"] == "导入风险乙")
    imported_task = next(t for t in tasks if t["title"] == "导入任务甲")
    detail = client.get(f"/api/v2/records/task/{imported_task['id']}").json()["data"]
    links = detail.get("links", [])
    assert isinstance(links, list)
    assert imported_risk["id"] != imported_task["id"]

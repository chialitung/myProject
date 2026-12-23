from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.data_mgmt import router as data_mgmt_router
from app.modules.records.application.handlers import create_record
from app.modules.workspace.application.handlers import create_module, create_stage
from app.modules.migration import service as mig_service
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.migrate import verify_database
from app.platform.db.uow import UnitOfWork
from tests.migration.v1_synth import sample_v1_json
from tests.router_test_utils import build_test_app


@pytest.fixture
def seeded(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    app = build_test_app(db_path, [data_mgmt_router], start_background=False, enable_jobs=False)
    with TestClient(app) as client:
        r = client.get("/api/v2/session")
        token = r.json()["data"]["csrf_token"]
        headers = {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}

        # Explicit IDs so collision / replace-tombstone assertions are exact.
        with UnitOfWork(db_path) as uow:
            m = create_module(uow, {"id": 100, "name": "合成模块甲", "code": "MA"})
            s = create_stage(uow, {
                "id": 200, "module_id": m["id"], "stage_key": "dev", "name": "开发实施",
                "plan_start": "2026-12-01", "plan_end": "2026-12-20",
            })
            t = create_record(uow, "task", {
                "id": 50, "stage_id": s["id"], "module_id": m["id"], "title": "库内既有任务",
                "detail": "原有详情", "owner": "原有负责人", "due_date": "2026-12-20", "status": "todo",
            })
        yield {"client": client, "headers": headers, "db_path": db_path, "module_id": m["id"], "stage_id": s["id"], "task_id": t["id"]}


def _table_counts(db_path: Path) -> dict:
    with engine.connection(db_path, readonly=True) as conn:
        return {
            "modules": int(conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0]),
            "stages": int(conn.execute("SELECT COUNT(*) FROM stages").fetchone()[0]),
            "records": int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]),
            "revision": int(engine.current_revision(conn)),
        }


def test_import_preview_pure_memory_and_validation(seeded):
    client, h = seeded["client"], seeded["headers"]
    db = seeded["db_path"]
    before = _table_counts(db)

    r = client.post("/api/v2/import/preview", json={"json_data": sample_v1_json(), "mode": "merge"}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["data"]["summary"]
    assert set(("modules", "stages", "tasks", "risks", "agendas", "links", "requirements")).issubset(s.keys())
    assert s == {"modules": 2, "stages": 3, "tasks": 2, "risks": 2, "agendas": 2, "links": 4, "requirements": 2}
    assert len(body["data"]["source_sha256"]) == 64 and body["data"]["mode"] == "merge"
    assert isinstance(body["data"]["issues"], list) and isinstance(body["revision"], int)
    assert body["data"]["conflicts"]["name_matches"] >= 1, "应检测到同名同 code 模块复用"

    after = _table_counts(db)
    assert after == before, "preview 不得修改业务表或 revision"

    for bad in ([], "not-json", 123, {}, {"modules": "x"}, {"modules": [], "stages": []}):
        rb = client.post("/api/v2/import/preview", json={"json_data": bad, "mode": "merge"}, headers=h)
        assert rb.status_code == 422, (bad, rb.status_code)
        assert "error" in rb.json()
    r_mode = client.post("/api/v2/import/preview", json={"json_data": sample_v1_json(), "mode": "bad"}, headers=h)
    assert r_mode.status_code == 422


def test_import_apply_merge_if_match_idempotency_and_backup(seeded):
    client, h, db = seeded["client"], seeded["headers"], seeded["db_path"]
    snap = sample_v1_json()
    rev = client.get("/api/v2/session").json()["revision"]
    url = "/api/v2/import/apply"

    r428 = client.post(url, json={"json_data": snap, "mode": "merge"}, headers=h)
    assert r428.status_code == 428 and r428.json()["error"]["code"] == "precondition_required"

    r412 = client.post(url, json={"json_data": snap, "mode": "merge"}, headers={**h, "If-Match": '"rev-99999"'})
    assert r412.status_code == 412 and r412.json()["error"]["code"] == "revision_conflict"
    assert _table_counts(db)["records"] == 1

    idem = {**h, "If-Match": f'"rev-{rev}"', "Idempotency-Key": "merge-apply-1"}
    r1 = client.post(url, json={"json_data": snap, "mode": "merge"}, headers=idem)
    assert r1.status_code == 200, r1.text
    d = r1.json()["data"]
    assert d["applied"]["tasks"] == 2 and d["applied"]["risks"] == 2 and d["applied"]["agendas"] == 2
    assert d["report"]["reused"]["modules"] == 1, "同名+同 code 模块应按契约复用"
    assert d["report"]["reused"]["stages"] >= 1, "同模块同名阶段应复用"
    bname = d["backup_file"]
    assert "/" not in bname and "\\" not in bname and bname.startswith("pre-import-")
    bpath = paths_for_db(db).backups_dir / bname
    assert bpath.is_file() and verify_database(bpath)["ok"]

    after_first = _table_counts(db)
    assert after_first["records"] == 1 + 6

    # Idempotent replay with stale If-Match and identical body: same response, zero extra writes.
    r2 = client.post(url, json={"json_data": snap, "mode": "merge"}, headers=idem)
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert _table_counts(db) == after_first

    # Same key with a different body -> 409.
    r409 = client.post(url, json={"json_data": sample_v1_json(), "mode": "replace", "confirm_replace": True}, headers=idem)
    assert r409.status_code == 409 and r409.json()["error"]["code"] == "idempotency_key_reused"

    # Existing original task 50 preserved and no cross-kind record_links.
    with engine.connection(db, readonly=True) as conn:
        assert conn.execute("SELECT title FROM records WHERE id=50").fetchone()[0] == "库内既有任务"
        bad_links = conn.execute(
            "SELECT COUNT(*) FROM record_links l "
            "LEFT JOIN records s ON s.id=l.src_id AND s.kind=l.src_kind "
            "LEFT JOIN records d ON d.id=l.dst_id AND d.kind=l.dst_kind "
            "WHERE s.id IS NULL OR d.id IS NULL"
        ).fetchone()[0]
        assert bad_links == 0


def test_import_apply_replace_tombstones_and_rollback(seeded, monkeypatch):
    client, h, db = seeded["client"], seeded["headers"], seeded["db_path"]
    rev = client.get("/api/v2/session").json()["revision"]
    snap = sample_v1_json()
    # Source contains IDs equal to current target IDs (module 100, stage 200, task 50? source task id=1 -> set explicit collision)
    snap["modules"][0]["id"] = 100
    snap["stages"][0]["moduleId"] = 100
    snap["stages"][0]["id"] = 200
    snap["tasks"][0]["id"] = 50
    snap["recordLinks"] = [{"type": "depends", "from": "task:2", "to": "task:50"}]

    url = "/api/v2/import/apply"
    r_no_confirm = client.post(
        url, json={"json_data": snap, "mode": "replace"}, headers={**h, "If-Match": f'"rev-{rev}"'}
    )
    assert r_no_confirm.status_code == 409
    assert r_no_confirm.json()["error"]["code"] == "replace_confirmation_required"
    assert _table_counts(db)["records"] == 1

    r = client.post(
        url, json={"json_data": snap, "mode": "replace", "confirm_replace": True},
        headers={**h, "If-Match": f'"rev-{rev}"'},
    )
    assert r.status_code == 200, r.text
    rev_after_replace = r.json()["revision"]

    with engine.connection(db, readonly=True) as conn:
        # Old task 50 is replaced, old module 100 is tombstoned so imported module must get a new ID.
        mod_ids = [int(x[0]) for x in conn.execute("SELECT id FROM modules").fetchall()]
        assert 100 not in mod_ids, "replace 后旧模块 ID 已入墓碑，导入必须分配新 ID"
        rec_ids = {int(x[0]) for x in conn.execute("SELECT id FROM records").fetchall()}
        assert 50 not in rec_ids, "replace 后旧记录 ID 已入墓碑，导入必须分配新 ID"
        tomb_recs = {int(x[0]) for x in conn.execute("SELECT entity_id FROM tombstones WHERE kind='task' OR kind='record'")}
        assert 50 in tomb_recs
        # Links written for the imported dependency edge point to actual imported records.
        edges = conn.execute("SELECT src_id, dst_id, src_kind, dst_kind, type FROM record_links WHERE type='depends'").fetchall()
        assert len(edges) == 1
        s_id, d_id = int(edges[0][0]), int(edges[0][1])
        assert s_id == 2 and d_id in rec_ids and d_id not in (2, 50)

    # New record creation via normal domain API never reuses retired ID 50.
    h_new = {**h, "Idempotency-Key": "post-replace-create"}
    st_row = client.get("/api/v2/stages").json()["data"][0]
    r_new = client.post("/api/v2/records", json={
        "kind": "task",
        "data": {
            "module_id": st_row["module_id"], "stage_id": st_row["id"], "title": "替换后新建",
            "detail": "d", "owner": "o", "due_date": "2026-12-30", "status": "todo",
        },
    }, headers=h_new)
    assert r_new.status_code == 201, r_new.text
    new_item_id = r_new.json()["data"]["id"]
    assert new_item_id != 50 and new_item_id not in rec_ids

    # Failure inside apply rolls back whole transaction and keeps backup on disk.
    before_counts = _table_counts(db)

    def explode(uow, *args, **kwargs):
        uow.conn.execute("INSERT INTO modules (id, name) VALUES (99999, '半截数据')")
        raise RuntimeError("forced rollback failure")

    monkeypatch.setattr("app.api.data_mgmt.run_import_in_uow", explode)
    with TestClient(client.app, raise_server_exceptions=False, cookies=client.cookies) as prod_client:
        r_fail = prod_client.post(
            url, json={"json_data": snap, "mode": "merge"},
            headers={**h, "If-Match": f'"rev-{r_new.json()["revision"]}"'},
        )
    assert r_fail.status_code == 500 and r_fail.json()["error"]["code"] == "internal_error"
    assert "Traceback" not in r_fail.text and "RuntimeError" not in r_fail.text
    assert _table_counts(db) == before_counts, "失败事务必须整体回滚"
    assert not any(m == 99999 for m in _all_module_ids(db))


def _all_module_ids(db):
    with engine.connection(db, readonly=True) as conn:
        return [int(r[0]) for r in conn.execute("SELECT id FROM modules").fetchall()]


def test_backups_endpoints_and_traversal(seeded):
    client, h, db = seeded["client"], seeded["headers"], seeded["db_path"]

    r0 = client.post("/api/v2/backups", json={})
    assert r0.status_code == 403, "无 CSRF 创建备份必须拒绝"

    rb = client.post("/api/v2/backups", json={}, headers=h)
    assert rb.status_code == 200, rb.text
    info = rb.json()["data"]
    assert info["file_name"].startswith("backup-") and info["file_name"].endswith(".sqlite3")
    assert info["backup_id"] + ".sqlite3" == info["file_name"]
    actual_sha = hashlib.sha256((paths_for_db(db).backups_dir / info["file_name"]).read_bytes()).hexdigest()
    assert info["sha256"] == actual_sha and info["size"] > 0

    lst = client.get("/api/v2/backups")
    assert lst.status_code == 200 and any(i["file_name"] == info["file_name"] for i in lst.json()["data"]["items"])

    rc = client.post("/api/v2/backups/restore-check", json={"file_name": info["file_name"]}, headers=h)
    assert rc.status_code == 200 and rc.json()["data"]["ok"] is True
    assert rc.json()["data"]["integrity_check"] == "ok"

    # Corrupt sqlite-like file: restore-check reports ok=False, no 500.
    bad_name = "backup-corrupttest.sqlite3"
    (paths_for_db(db).backups_dir / bad_name).write_bytes(b"corrupted bytes")
    rc_bad = client.post("/api/v2/backups/restore-check", json={"file_name": bad_name}, headers=h)
    assert rc_bad.status_code == 200 and rc_bad.json()["data"]["ok"] is False

    dl = client.get(f"/api/v2/backups/{info['file_name']}/download")
    assert dl.status_code == 200 and dl.headers["content-type"].startswith("application/octet-stream")
    assert dl.content[:16] == b"SQLite format 3\x00"
    assert hashlib.sha256(dl.content).hexdigest() == actual_sha

    # Path traversal and symlink escape attempts must never read /etc/passwd.
    for bad in ("../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "a%2Fb", "..%5cpasswd", "backup-x..y.sqlite3"):
        rd = client.get(f"/api/v2/backups/{bad}/download")
        assert rd.status_code in (400, 404, 405, 422), (bad, rd.status_code)
        assert b"root:" not in rd.content
        rc2 = client.post("/api/v2/backups/restore-check", json={"file_name": bad}, headers=h)
        assert rc2.status_code in (400, 404, 422)
        assert b"root:" not in rc2.content

    # Symlink inside backups dir with valid naming pattern pointing outside.
    ext = paths_for_db(db).root / "secret-outside.txt"
    ext.write_text("TOP-SECRET-SHOULD-NOT-LEAK")
    sym_name = "backup-20261222-000000-deadbeef.sqlite3"
    sym = paths_for_db(db).backups_dir / sym_name
    sym.symlink_to(ext)
    assert all(i["file_name"] != sym_name for i in client.get("/api/v2/backups").json()["data"]["items"])
    assert client.get(f"/api/v2/backups/{sym_name}/download").status_code == 404
    assert b"TOP-SECRET" not in client.get(f"/api/v2/backups/{sym_name}/download").content

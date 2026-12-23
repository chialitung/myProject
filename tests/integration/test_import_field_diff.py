from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.data_mgmt import router as data_mgmt_router
from app.modules.migration.service import preview_import
from app.modules.records.application.handlers import create_record
from app.modules.workspace.application.handlers import create_module, create_stage
from app.platform.db import engine
from app.platform.db.migrate import migrate
from app.platform.db.uow import UnitOfWork
from tests.migration.v1_synth import sample_v1_json
from tests.router_test_utils import build_test_app


@pytest.fixture
def seeded_db(tmp_path):
    db_path = tmp_path / "field-diff.sqlite3"
    migrate(db_path)
    with UnitOfWork(db_path) as uow:
        create_module(uow, {"id": 1, "name": "合成模块甲", "code": "MA"})
        create_stage(uow, {
            "id": 1, "module_id": 1, "stage_key": "dev", "name": "开发实施",
            "status": "in_progress", "progress": 50, "plan_start": "2026-12-01", "plan_end": "2026-12-20",
        })
        create_record(uow, "task", {
            "id": 1, "module_id": 1, "stage_id": 1, "title": "工作项甲",
            "detail": "库内旧详情", "owner": "张三", "plan_start": "2026-12-02",
            "due_date": "2026-12-15", "status": "todo",
        })
    return db_path


def _table_counts(db_path) -> tuple[int, int]:
    with engine.connection(db_path, readonly=True) as conn:
        return (
            int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]),
            int(conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0]),
        )


def test_preview_import_diff_preview_update_fields_and_truncation(seeded_db):
    before = _table_counts(seeded_db)
    snap = sample_v1_json()
    long_detail = "新" * 260
    snap["tasks"][0]["detail"] = long_detail

    out = preview_import(seeded_db, snap, mode="merge")
    assert _table_counts(seeded_db) == before, "预检不得写库"
    diff = out["diff_preview"]
    assert isinstance(diff, list) and 0 < len(diff) <= 100
    order_map = {"module": 0, "stage": 1, "task": 2, "risk": 3, "agenda": 4, "requirement": 5}
    assert [(order_map[x["entity"]], str(x["id"])) for x in diff] == sorted(
        (order_map[x["entity"]], str(x["id"])) for x in diff
    )

    task_updates = [x for x in diff if x["entity"] == "task" and x["action"] == "update" and x["id"] == 1]
    assert task_updates, f"expected update item for task 1, got {diff}"
    item = task_updates[0]
    assert set(item) == {"entity", "action", "id", "title", "changes"}
    assert item["title"] == "工作项甲"
    detail_changes = [c for c in item["changes"] if c["field"] == "detail"]
    assert len(detail_changes) == 1
    ch = detail_changes[0]
    assert ch["before"] == "库内旧详情"
    assert ch["after"].endswith("…") and len(ch["after"]) <= 200
    assert all(c["field"] != "owner" for c in item["changes"]), "未变更字段不应出现在 changes"


def test_preview_import_replace_marks_current_deleted_and_http_route(seeded_db):
    app = build_test_app(seeded_db, [data_mgmt_router], start_background=False, enable_jobs=False)
    with TestClient(app) as client:
        session = client.get("/api/v2/session")
        token = session.json()["data"]["csrf_token"]
        h = {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}
        r = client.post("/api/v2/import/preview", json={"json_data": sample_v1_json(), "mode": "replace"}, headers=h)
        assert r.status_code == 200, r.text
        diff = r.json()["data"]["diff_preview"]
        assert isinstance(diff, list) and len(diff) <= 100
        deletes = {(x["entity"], x["id"]) for x in diff if x["action"] == "delete"}
        assert ("module", 1) in deletes and ("stage", 1) in deletes and ("task", 1) in deletes
        assert any(x["action"] == "create" and x["entity"] == "requirement" for x in diff)
    assert _table_counts(seeded_db) == (1, 1)

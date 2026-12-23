from __future__ import annotations

import sqlite3
import uuid

from fastapi.testclient import TestClient

from app.main import create_app
from app.platform.config import paths_for_db


def _seed_task(client: TestClient, title: str) -> dict:
    csrf = client.get("/api/v2/session").json()["data"]["csrf_token"]
    base = {"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest"}
    mod = client.post("/api/v2/modules", json={"name": f"模块-{title}"}, headers={**base, "Idempotency-Key": uuid.uuid4().hex})
    assert mod.status_code in (200, 201), mod.text
    mod_id = mod.json()["data"]["id"]
    stg = client.post("/api/v2/stages", json={
        "module_id": mod_id, "stage_key": "dev", "name": "开发", "plan_start": "2026-12-01", "plan_end": "2026-12-31",
    }, headers={**base, "Idempotency-Key": uuid.uuid4().hex})
    assert stg.status_code in (200, 201), stg.text
    stg_id = stg.json()["data"]["id"]
    task = client.post("/api/v2/records", json={"kind": "task", "data": {
        "title": title, "detail": "详情", "owner": "张三", "status": "todo",
        "module_id": mod_id, "stage_id": stg_id, "due_date": "2026-12-30", "plan_start": "2026-12-20",
    }}, headers={**base, "Idempotency-Key": uuid.uuid4().hex})
    assert task.status_code in (200, 201), task.text
    return {"data": task.json()["data"], "csrf": csrf, "headers": {**base, "Idempotency-Key": uuid.uuid4().hex}}


def _titles(client: TestClient) -> list[str]:
    resp = client.get("/api/v2/records?kind=task&limit=50")
    assert resp.status_code == 200, resp.text
    return [t["title"] for t in resp.json()["data"]["items"]]


def test_web_environment_switch_clone_isolate_and_persist(tmp_path):
    prod_db = tmp_path / "db" / "board.sqlite3"
    app = create_app(prod_db, start_background=False, enable_jobs=False, env_managed=True)
    app2 = None

    with TestClient(app) as client:
        seed = _seed_task(client, "生产任务甲")
        csrf_headers = {"X-CSRF-Token": seed["csrf"], "X-Requested-With": "XMLHttpRequest"}

        st0 = client.get("/api/v2/environment")
        assert st0.status_code == 200
        info0 = st0.json()["data"]
        assert info0["environment"] == "production" and info0["switchable"] is True
        prod_path = info0["production_db"]
        test_path = info0["test_db"]
        assert info0["active_db"] == prod_path and info0["test_db_exists"] is False

        bad = client.post("/api/v2/environment", json={"environment": "staging"}, headers=csrf_headers)
        assert bad.status_code == 422

        r1 = client.post("/api/v2/environment", json={"environment": "test"}, headers=csrf_headers)
        assert r1.status_code == 200, r1.text
        assert r1.headers.get("x-board-environment") == "test"
        assert r1.json()["data"]["environment"] == "test" and r1.json()["data"]["active_db"] == test_path

        test_titles = _titles(client)
        assert len(test_titles) == 1 and test_titles[0] == "T生产任务甲"
        _seed_task(client, "仅测试任务乙")
        assert sorted(_titles(client)) == sorted(["T生产任务甲", "仅测试任务乙"])

        with sqlite3.connect(f"file:{prod_path}?mode=ro", uri=True) as raw:
            prod_rows = [r[0] for r in raw.execute("SELECT title FROM records WHERE kind='task'").fetchall()]
        assert prod_rows == ["生产任务甲"]

        paths_prod = paths_for_db(prod_path)
        paths_test = paths_for_db(test_path)
        assert paths_test.config_dir != paths_prod.config_dir
        assert paths_test.db_dir != paths_prod.db_dir
        assert (paths_test.root / "config").is_dir()

        back = client.post("/api/v2/environment", json={"environment": "production"}, headers=csrf_headers)
        assert back.status_code == 200, back.text
        assert back.headers.get("x-board-environment") == "production"
        assert _titles(client) == ["生产任务甲"]

        _seed_task(client, "生产新增任务丙")
        again = client.post("/api/v2/environment", json={"environment": "test"}, headers=csrf_headers)
        assert again.status_code == 200, again.text
        assert sorted(_titles(client)) == sorted(["T生产任务甲", "仅测试任务乙"])

    app2 = create_app(prod_db, start_background=False, enable_jobs=False, env_managed=True)
    with TestClient(app2) as client2:
        st = client2.get("/api/v2/environment").json()["data"]
        assert st["environment"] == "test" and st["active_db"] == st["test_db"]
        assert "T生产任务甲" in _titles(client2)
        csrf2 = client2.get("/api/v2/session").json()["data"]["csrf_token"]
        back2 = client2.post(
            "/api/v2/environment",
            json={"environment": "production"},
            headers={"X-CSRF-Token": csrf2, "X-Requested-With": "XMLHttpRequest"},
        )
        assert back2.status_code == 200 and back2.json()["data"]["environment"] == "production"
        assert sorted(_titles(client2)) == sorted(["生产任务甲", "生产新增任务丙"])


def test_cli_serve_env_managed_flag_resolution():
    from app.cli import _serve_env_managed, build_parser

    assert _serve_env_managed(build_parser().parse_args(["serve"])) is True
    assert _serve_env_managed(build_parser().parse_args(["--db", "/tmp/x.sqlite3", "serve"])) is False
    assert _serve_env_managed(build_parser().parse_args(["--db", "/tmp/x.sqlite3", "serve", "--env-managed"])) is True


def test_non_managed_instance_rejects_web_switch(tmp_path):
    app = create_app(tmp_path / "custom" / "board.sqlite3", start_background=False, enable_jobs=False)
    with TestClient(app) as client:
        csrf = client.get("/api/v2/session").json()["data"]["csrf_token"]
        st = client.get("/api/v2/environment").json()["data"]
        assert st["switchable"] is False and st["environment"] == "external"
        r = client.post(
            "/api/v2/environment",
            json={"environment": "test"},
            headers={"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest"},
        )
        assert r.status_code == 409

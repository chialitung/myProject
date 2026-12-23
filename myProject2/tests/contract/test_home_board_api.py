from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_home_board_shape_and_camel_case_fields(tmp_path: Path):
    app = create_app(tmp_path / "db" / "board.sqlite3", start_background=False, enable_jobs=False)
    with TestClient(app) as c:
        tok = c.get("/api/v2/session").json()["data"]["csrf_token"]
        h = {"X-CSRF-Token": tok, "X-Requested-With": "XMLHttpRequest"}
        m = c.post("/api/v2/modules", json={"name": "首页模块"}, headers={**h, "Idempotency-Key": "m1"}).json()
        mid = m["data"]["id"]
        s = c.post(
            "/api/v2/stages",
            json={"module_id": mid, "stage_key": "dev", "name": "开发", "plan_start": "2026-12-01", "plan_end": "2026-12-20"},
            headers={**h, "Idempotency-Key": "s1"},
        ).json()
        sid = s["data"]["id"]
        t = c.post(
            "/api/v2/records",
            json={"kind": "task", "data": {"title": "任务甲", "module_id": mid, "stage_id": sid, "owner": "甲", "detail": "d", "due_date": "2026-12-18", "plan_start": "2026-12-10"}},
            headers={**h, "Idempotency-Key": "t1"},
        ).json()
        tid = t["data"]["id"]
        rk = c.post(
            "/api/v2/records",
            json={"kind": "risk", "data": {"title": "风险乙", "module_id": mid, "stage_id": sid, "desc": "描述", "due": "2026-12-25"}},
            headers={**h, "Idempotency-Key": "r1"},
        ).json()
        rid = rk["data"]["id"]
        lk = c.post(
            "/api/v2/links",
            json={"from": f"task:{tid}", "to": f"risk:{rid}", "type": "related"},
            headers={"X-CSRF-Token": tok, "X-Requested-With": "XMLHttpRequest", "If-Match": f"rev-{rk['revision']}"},
        )
        assert lk.status_code == 200, lk.text

        res = c.get("/api/v2/home-board")
        assert res.status_code == 200
        assert res.headers.get("etag") == f'"rev-{res.json()["revision"]}"'
        data = res.json()["data"]
        assert data["modules"][0]["orderNo"] == data["modules"][0]["orderNo"]
        assert data["stages"][0]["stageKey"] == "dev"
        assert data["stages"][0]["planStart"] == "2026-12-01"
        assert data["tasks"][0]["dueDate"] == "2026-12-18"
        assert data["risks"][0]["desc"] == "描述"
        assert data["risks"][0]["moduleId"] == mid
        assert data["recordLinks"] == [{"from": f"task:{tid}", "to": f"risk:{rid}", "type": "related"}]

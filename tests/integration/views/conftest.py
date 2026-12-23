from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.requirements import router as requirements_router
from app.api.views import router as views_router
from app.api.workspace import router as workspace_router
from app.main import create_app
from app.platform.db import engine
from app.platform.db.migrate import migrate


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    migrate(db_path)
    app = create_app(db_path, start_background=False)
    app.include_router(workspace_router)
    app.include_router(requirements_router)
    app.include_router(views_router)
    routes = app.router.routes
    catch_all = [r for r in routes if getattr(r, "path", "") == "/{full_path:path}"]
    app.router.routes[:] = [r for r in routes if getattr(r, "path", "") != "/{full_path:path}"] + catch_all
    return app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_headers(client):
    token = client.get("/api/v2/session").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def seed_data(client, csrf_headers, app):
    def mk_mod(name, archived=False, key=None):
        r = client.post("/api/v2/modules", json={"name": name, "archived": archived}, headers={**csrf_headers, "Idempotency-Key": key or name})
        return r.json()["data"]["id"]

    m1 = mk_mod("核心研发模块", key="m-core")
    m2 = mk_mod("历史归档模块", archived=True, key="m-arch")

    def mk_stage(mid, sk, ps, pe, name=None):
        body = {"module_id": mid, "stage_key": sk, "plan_start": ps, "plan_end": pe}
        if name:
            body["name"] = name
        r = client.post("/api/v2/stages", json=body, headers={**csrf_headers, "Idempotency-Key": f"st-{m1 if mid==m1 else m2}-{sk}"})
        return r.json()["data"]

    today = date.today()
    d = lambda n: (today + timedelta(days=n)).isoformat()
    s1 = mk_stage(m1, "dev", d(-10), d(20), "开发实施阶段")
    s2 = mk_stage(m1, "st", d(40), d(60), "系统测试阶段")

    db_path = app.state.db_path
    conn = engine.connect(db_path)
    now = datetime.now(UTC).isoformat()

    def add_rec(kind, title, status, mid, sid, owner="张三", ps=None, due=None, body=""):
        uid = int(conn.execute("SELECT next_id FROM id_alloc WHERE kind = 'record'").fetchone()[0])
        conn.execute("UPDATE id_alloc SET next_id = next_id + 1 WHERE kind = 'record'")
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, owner, plan_start, due_date, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, kind, title, status, mid, sid, owner, ps, due, now, now),
        )
        if kind == "task":
            conn.execute("INSERT INTO task_details (record_id, detail) VALUES (?, ?)", (uid, body or title))
        elif kind == "risk":
            conn.execute("INSERT INTO risk_details (record_id, description) VALUES (?, ?)", (uid, body or title))
        else:
            conn.execute("INSERT INTO agenda_details (record_id, agenda_type, detail) VALUES (?, 'report', ?)", (uid, body or title))
        conn.execute("INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)", (uid, title, body, owner, kind))
        return uid

    t1 = add_rec("task", "开发风险管理核心功能", "doing", m1, s1["id"], "张三", d(-5), d(5), "负责核心链路开发风险治理")
    t2 = add_rec("task", "前置基础接口开发", "done", m1, s1["id"], "李四", d(-20), d(-6), "接口已完成")
    t3 = add_rec("task", "窗口外远期任务", "todo", m1, s2["id"], "张三", d(50), d(55), "远期计划")
    t4 = add_rec("task", "另一模块逾期任务", "todo", m2, None, "王五", d(-40), d(-3), "其他模块任务")
    r1 = add_rec("risk", "供应链风险预警", "open", m1, s1["id"], "赵六", body="供应链风险预警说明")
    a1 = add_rec("agenda", "周例会风险复盘事项", "open", m1, s1["id"], "张三", body="复盘风险与事项")

    def link(sk, si, dk, di, t):
        conn.execute(
            "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) VALUES (?, ?, ?, ?, ?, '', ?)",
            (sk, si, dk, di, t, now),
        )

    link("task", t1, "task", t2, "depends")
    link("task", t1, "risk", r1, "related")
    link("risk", r1, "agenda", a1, "next")
    link("task", t3, "task", t1, "depends")
    conn.close()

    return {
        "m1": m1, "m2": m2, "s1": s1, "s2": s2,
        "t1": t1, "t2": t2, "t3": t3, "t4": t4, "r1": r1, "a1": a1,
        "today": today.isoformat(), "d": d,
        "client": client, "h": csrf_headers,
    }

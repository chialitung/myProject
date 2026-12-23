from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.api.workspace import router as workspace_router
from app.main import create_app
from app.platform.db import engine
from app.platform.db.migrate import migrate


def prioritize_api_routes(app):
    routes = app.router.routes
    catch_all = [r for r in routes if getattr(r, "path", "") == "/{full_path:path}"]
    app.router.routes[:] = [r for r in routes if getattr(r, "path", "") != "/{full_path:path}"] + catch_all


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "db" / "board.sqlite3"
    migrate(db_path)
    app = create_app(db_path, start_background=False)
    app.include_router(workspace_router)
    prioritize_api_routes(app)
    return app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def csrf_headers(client):
    token = client.get("/api/v2/session").json()["data"]["csrf_token"]
    return {"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"}


def write_json(client, csrf_headers, method: str, url: str, body=None, idem_key: str | None = None, if_match: int | str | None = None):
    h = dict(csrf_headers)
    if idem_key is not None:
        h["Idempotency-Key"] = idem_key
    if if_match is not None:
        h["If-Match"] = f'"rev-{if_match}"' if isinstance(if_match, int) else str(if_match)
    return client.request(method, url, json=body, headers=h)


def insert_record(db_path, kind: str, title: str, module_id: int | None, stage_id: int | None, status: str | None = None, due_date: str | None = None) -> int:
    status = status or {"task": "todo", "risk": "open", "agenda": "open"}[kind]
    now = datetime.now(UTC).isoformat()
    with engine.connection(db_path) as conn:
        next_id = conn.execute("SELECT next_id FROM id_alloc WHERE kind = 'record'").fetchone()[0]
        conn.execute("UPDATE id_alloc SET next_id = next_id + 1 WHERE kind = 'record'")
        conn.execute("UPDATE id_alloc SET next_id = MAX(next_id, ?) WHERE kind = ?", (next_id + 1, kind))
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, due_date, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (next_id, kind, title, status, module_id, stage_id, due_date, now, now),
        )
        conn.execute(
            "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, '', '', ?)",
            (next_id, title, kind),
        )
        return int(next_id)


def insert_records_bulk(db_path, count: int, title_prefix: str, module_id: int, stage_id: int) -> None:
    conn = engine.connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        base = int(conn.execute("SELECT next_id FROM id_alloc WHERE kind = 'record'").fetchone()[0])
        now = datetime.now(UTC).isoformat()
        rows = []
        for i in range(count):
            uid = base + i
            rows.append((uid, "task", f"{title_prefix}{i}", "todo", module_id, stage_id, now, now))
        conn.executemany(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.executemany(
            "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, '', '', 'task')",
            [(r[0], r[2]) for r in rows],
        )
        conn.execute("UPDATE id_alloc SET next_id = ? WHERE kind = 'record'", (base + count,))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

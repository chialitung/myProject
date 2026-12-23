from __future__ import annotations

import asyncio
import json
import threading

import pytest
from fastapi import APIRouter, Depends, Request, Response
from fastapi.testclient import TestClient

from app.platform.db.uow import UnitOfWork
from app.platform.security.concurrency import if_match_dependency, verify_if_match
from app.platform.security.headers import BodySizeLimitMiddleware
from app.platform.security.idempotency import (
    IdempotencyStore,
    hash_request_body,
    idempotency_key_dependency,
    lookup,
)


def make_probe_app(db_path):
    from app.main import create_app

    app = create_app(db_path, start_background=False)
    router = APIRouter()

    @router.post("/api/v2/_probe/items")
    async def create_item(
        request: Request,
        idem_key: str = Depends(idempotency_key_dependency),
    ):
        body = await request.body()
        req_hash = hash_request_body(body)
        data = json.loads(body.decode("utf-8") or "{}")
        cached_out = None
        with UnitOfWork(request.app.state.db_path) as uow:
            cached = lookup(uow.conn, idem_key, req_hash)
            if cached is not None:
                payload, rev = cached
                cached_out = (payload, rev)
                uow.rollback()
            else:
                mid = uow.alloc_id("module")
                uow.conn.execute(
                    "INSERT INTO modules (id, name) VALUES (?, ?)", (mid, data["name"])
                )
                payload = {"data": {"id": mid, "name": data["name"]}, "revision": 0}
                uow.save_idempotency(idem_key, req_hash, payload)
        if cached_out is not None:
            payload, rev = cached_out
            return Response(
                content=json.dumps(payload, ensure_ascii=False),
                media_type="application/json",
                headers={"ETag": f'"rev-{rev}"'},
            )
        return Response(
            content=json.dumps(payload, ensure_ascii=False),
            media_type="application/json",
            headers={"ETag": f'"rev-{uow.revision}"'},
        )

    @router.patch("/api/v2/_probe/items/{mid}")
    async def patch_item(mid: int, request: Request, if_match: int = Depends(if_match_dependency)):
        data = await request.json()
        with UnitOfWork(request.app.state.db_path) as uow:
            current = uow.conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()[0]
            verify_if_match(if_match, int(current))
            uow.conn.execute("UPDATE modules SET name = ? WHERE id = ?", (data["name"], mid))
            uow.add_outbox("module.changed", {"ids": [mid]})
        payload = {"data": {"name": data["name"]}, "revision": uow.revision}
        return Response(
            content=json.dumps(payload, ensure_ascii=False),
            media_type="application/json",
            headers={"ETag": f'"rev-{uow.revision}"'},
        )

    app.include_router(router)
    return app


@pytest.fixture
def client(tmp_path):
    app = make_probe_app(tmp_path / "db" / "b.sqlite3")
    with TestClient(app) as c:
        yield c


def test_csrf_matrix(client, csrf_headers):
    url = "/api/v2/_probe/items"
    body = {"name": "A"}

    # Missing CSRF entirely -> 403 csrf_failed (even with X-Requested-With).
    r = client.post(url, json=body, headers={"X-Requested-With": "XMLHttpRequest", "Idempotency-Key": "m1"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"

    # Cookie token mismatch -> 403.
    bad = dict(csrf_headers, **{"X-CSRF-Token": "wrong"})
    r = client.post(url, json=body, headers={**bad, "Idempotency-Key": "m2"})
    assert r.status_code == 403

    # Missing X-Requested-With -> 403.
    h_no_xrw = {k: v for k, v in csrf_headers.items() if k != "X-Requested-With"}
    r = client.post(url, json=body, headers={**h_no_xrw, "Idempotency-Key": "m3"})
    assert r.status_code == 403

    # Wrong Origin host -> 403; Origin with matching host:port -> allowed.
    r = client.post(
        url, json=body, headers={**csrf_headers, "Origin": "http://evil.example", "Idempotency-Key": "m4"}
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r_bad_origin = client.post(
        url, json=body, headers={**csrf_headers, "Origin": "http://evil.example", "Idempotency-Key": "m4b"}
    )
    assert r_bad_origin.status_code == 403
    assert "script-src 'self'" in r_bad_origin.headers.get("content-security-policy", "")

    r = client.post(
        url, json=body, headers={**csrf_headers, "Origin": "http://testserver", "Idempotency-Key": "m5"}
    )
    assert r.status_code == 200
    assert "content-security-policy" in r.headers


def test_if_match_428_412_and_optimistic_concurrency_10_threads(client, csrf_headers):
    # Create with Idempotency-Key, no If-Match required on POST.
    assert if_match_dependency is not None
    r = client.post(
        "/api/v2/_probe/items", json={"name": "初值"}, headers={**csrf_headers, "Idempotency-Key": "create-1"}
    )
    assert r.status_code == 200
    rev = r.json()["revision"]
    mid = r.json()["data"]["id"]
    url = f"/api/v2/_probe/items/{mid}"

    # Missing If-Match -> 428 precondition_required.
    r428 = client.patch(url, json={"name": "x"}, headers=csrf_headers)
    assert r428.status_code == 428 and r428.json()["error"]["code"] == "precondition_required"

    # Mismatched If-Match -> 412 with current_revision and top-level revision.
    r412 = client.patch(
        url, json={"name": "x"}, headers={**csrf_headers, "If-Match": '"rev-999"'}
    )
    assert r412.status_code == 412 and r412.json()["error"]["code"] == "revision_conflict"
    assert r412.json()["error"]["details"]["current_revision"] == rev
    assert r412.json()["revision"] == rev

    # 10 threads racing with the same If-Match: exactly one 200 and nine 412.
    statuses = []
    lock = threading.Lock()

    def patch_one(i: int):
        resp = client.patch(
            url, json={"name": f"并发{i}"}, headers={**csrf_headers, "If-Match": f'"rev-{rev}"'}
        )
        with lock:
            statuses.append(resp.status_code)

    threads = [threading.Thread(target=patch_one, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert statuses.count(200) == 1 and statuses.count(412) == 9


def test_idempotency_replay_409_and_concurrent_single_write(client, csrf_headers, tmp_path):
    url = "/api/v2/_probe/items"
    h = {**csrf_headers, "Idempotency-Key": "same-key-1"}
    r1 = client.post(url, json={"name": "幂等甲"}, headers=h)
    r2 = client.post(url, json={"name": "幂等甲"}, headers=h)
    assert r1.status_code == r2.status_code == 200
    assert r1.json() == r2.json() and r1.json()["revision"] == r2.json()["revision"]
    assert r1.headers["etag"] == r2.headers["etag"]

    r409 = client.post(url, json={"name": "另一个请求体"}, headers=h)
    assert r409.status_code == 409 and r409.json()["error"]["code"] == "idempotency_key_reused"

    # Missing Idempotency-Key on probe -> 422.
    r_missing = client.post(url, json={"name": "无键"}, headers=csrf_headers)
    assert r_missing.status_code == 422

    # Concurrent 6 requests with identical key and body -> 1 write, identical responses.
    results = []
    lock = threading.Lock()

    def worker():
        resp = client.post(url, json={"name": "并发幂等"}, headers={**csrf_headers, "Idempotency-Key": "race-key"})
        with lock:
            results.append((resp.status_code, resp.json()))

    ts = [threading.Thread(target=worker) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert all(code == 200 for code, _ in results)
    assert len({body["revision"] for _, body in results}) == 1
    assert len({body["data"]["id"] for _, body in results}) == 1

    # Count rows in DB directly to prove only 2 modules were persisted across all tests above.
    from app.platform.db import engine

    with engine.connection(client.app.state.db_path) as conn:
        rows = conn.execute("SELECT name FROM modules").fetchall()
        idem_rows = conn.execute("SELECT key FROM idempotency_keys").fetchall()
    names = [r[0] for r in rows]
    assert names.count("幂等甲") == 1 and names.count("并发幂等") == 1
    assert len({r[0] for r in idem_rows}) == len(idem_rows)

    # Store-level helper behaves identically.
    s = IdempotencyStore(tmp_path / "standalone.sqlite3")
    from app.platform.db.migrate import migrate

    migrate(s.db_path)
    s.save("k1", "h1", {"a": 1}, 5)
    assert s.get_or_replay("k1", "h1") == ({"a": 1}, 5)
    with pytest.raises(Exception):
        s.get_or_replay("k1", "h2")


def test_body_size_limit_413():
    app_inner = lambda scope, receive, send: None

    async def ok_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    mw = BodySizeLimitMiddleware(ok_app, max_bytes=8 * 1024 * 1024)

    async def run_once(content_length: int):
        status = {}

        async def send(msg):
            if msg["type"] == "http.response.start":
                status["code"] = msg["status"]

        scope = {
            "type": "http", "method": "POST", "path": "/api/v2/x",
            "headers": [(b"content-length", str(content_length).encode())],
        }
        await mw(scope, None, send)
        return status["code"]

    assert asyncio.run(run_once(8 * 1024 * 1024)) == 200
    assert asyncio.run(run_once(8 * 1024 * 1024 + 1)) == 413

from __future__ import annotations

import threading
import uuid

from app.modules.records.application.handlers import update_record
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork


def create_one(client, csrf_headers, kind="task", data=None, key=None):
    if data is None:
        data = {
            "title": f"{kind}标题-{uuid.uuid4().hex[:8]}", "detail": "详情", "owner": "张三",
            "due_date": "2027-06-30", "stage_id": 11, "module_id": 1,
        }
    return client.post(
        "/api/v2/records",
        json={"kind": kind, "data": data},
        headers={**csrf_headers, "Idempotency-Key": key or str(uuid.uuid4())},
    )


def test_records_crud_envelope_etag_and_404(seeded):
    client, h = seeded
    r = create_one(client, h)
    assert r.status_code == 201
    body = r.json()
    item = body["data"]
    assert body["revision"] >= 1 and r.headers["etag"] == f'"rev-{body["revision"]}"'
    assert isinstance(item["need_info"], int) and item["module_name"] == "模块一"

    g = client.get(f"/api/v2/records/task/{item['id']}")
    assert g.status_code == 200 and g.json()["data"]["title"] == item["title"]
    assert g.headers["etag"] == f'"rev-{g.json()["revision"]}"'

    p = client.patch(
        f"/api/v2/records/task/{item['id']}",
        json={"changes": {"title": "改后的开发风险标题"}},
        headers={**h, "If-Match": f'"rev-{body["revision"]}"'},
    )
    assert p.status_code == 200
    pb = p.json()
    assert set(pb["data"].keys()) >= {"item", "changed_fields"}
    assert pb["data"]["item"]["title"] == "改后的开发风险标题"
    assert pb["data"]["changed_fields"] == ["title"]
    assert p.headers["etag"] == f'"rev-{pb["revision"]}"'

    assert client.get("/api/v2/records/unknown_kind/1").status_code == 404
    assert client.get("/api/v2/records/task/99999999").status_code == 404
    assert client.get("/api/v2/records/other/1").json()["error"]["code"] == "not_found"
    assert client.get("/api/v2/records/task/not-an-int").status_code in (404, 422)


def test_patch_if_match_428_412_and_no_if_match_on_create(seeded):
    client, h = seeded
    r = create_one(client, h)
    tid, rev = r.json()["data"]["id"], r.json()["revision"]

    r428 = client.patch(f"/api/v2/records/task/{tid}", json={"changes": {"title": "x"}}, headers=h)
    assert r428.status_code == 428 and r428.json()["error"]["code"] == "precondition_required"

    r412 = client.patch(
        f"/api/v2/records/task/{tid}", json={"changes": {"title": "x"}},
        headers={**h, "If-Match": f'"rev-{rev - 1}"'},
    )
    assert r412.status_code == 412
    err = r412.json()
    assert err["error"]["code"] == "revision_conflict"
    assert err["error"]["details"]["current_revision"] == rev
    assert err["revision"] == rev


def test_post_idempotency_replay_409_and_single_row(seeded):
    client, h = seeded
    payload = {"kind": "task", "data": {"title": "幂等任务", "detail": "d", "owner": "张三", "due_date": "2027-06-30", "stage_id": 11}}
    r1 = client.post("/api/v2/records", json=payload, headers={**h, "Idempotency-Key": "idem-fixed-1"})
    r2 = client.post("/api/v2/records", json=payload, headers={**h, "Idempotency-Key": "idem-fixed-1"})
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json() == r2.json() and r1.headers["etag"] == r2.headers["etag"]

    r409 = client.post("/api/v2/records", json={**payload, "data": {**payload["data"], "title": "不同"}}, headers={**h, "Idempotency-Key": "idem-fixed-1"})
    assert r409.status_code == 409 and r409.json()["error"]["code"] == "idempotency_key_reused"

    r_missing = client.post("/api/v2/records", json=payload, headers=h)
    assert r_missing.status_code in (400, 422)

    conn = engine.connect(client.app.state.db_path, readonly=True)
    try:
        rows = conn.execute("SELECT id FROM records WHERE title = '幂等任务'").fetchall()
        assert len(rows) == 1
        keys = conn.execute("SELECT COUNT(*) FROM idempotency_keys WHERE key = 'idem-fixed-1'").fetchone()[0]
        assert keys == 1
        # Only first creation bumped revision for this record; idempotent replay did not bump.
        assert engine.current_revision(conn) == r1.json()["revision"]
    finally:
        conn.close()

    # Top-level fields merged into data when data omitted.
    top = client.post(
        "/api/v2/records",
        json={"kind": "task", "title": "顶层字段任务", "detail": "d", "owner": "张三", "due_date": "2027-06-30", "stage_id": 11},
        headers={**h, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert top.status_code == 201 and top.json()["data"]["title"] == "顶层字段任务"


def test_unfinished_dependencies_409_details_and_confirm(seeded):
    client, h = seeded
    a = create_one(client, h, data={"title": "前置", "detail": "d", "owner": "张三", "due_date": "2027-06-30", "stage_id": 11}).json()
    b = create_one(client, h, data={"title": "后续", "detail": "d", "owner": "张三", "due_date": "2027-06-30", "stage_id": 11}).json()
    lk = client.post(
        "/api/v2/links", json={"from": f"task:{b['data']['id']}", "to": f"task:{a['data']['id']}", "type": "depends"},
        headers={**h, "If-Match": str(b["revision"])},
    )
    assert lk.status_code == 200
    rev = lk.json()["revision"]

    r409 = client.patch(
        f"/api/v2/records/task/{b['data']['id']}",
        json={"changes": {"status": "done", "actual_date": "2027-06-30", "result": "完成"}},
        headers={**h, "If-Match": str(rev)},
    )
    assert r409.status_code == 409 and r409.json()["error"]["code"] == "unfinished_dependencies"
    assert f"task:{a['data']['id']}" in r409.json()["error"]["details"]["pending"]

    ok = client.patch(
        f"/api/v2/records/task/{b['data']['id']}",
        json={"changes": {"status": "done", "actual_date": "2027-06-30", "result": "完成"}, "acknowledgements": [{"type": "dependencies", "id": b["data"]["id"]}]},
        headers={**h, "If-Match": str(rev)},
    )
    assert ok.status_code == 200 and ok.json()["data"]["item"]["status"] == "done"


def test_links_delete_and_validation_http(seeded):
    client, h = seeded
    a = create_one(client, h).json()
    b = create_one(client, h).json()
    rev = b["revision"]
    l1 = client.post("/api/v2/links", json={"from": f"task:{a['data']['id']}", "to": f"task:{b['data']['id']}", "type": "related"}, headers={**h, "If-Match": str(rev)})
    assert l1.status_code == 200 and l1.json()["revision"] == rev + 1
    assert client.post("/api/v2/links", json={"from": f"task:{a['data']['id']}", "to": f"task:{b['data']['id']}", "type": "related"}, headers={**h, "If-Match": str(l1.json()["revision"])}).status_code == 422

    d = client.post("/api/v2/links/delete", json={"from": f"task:{a['data']['id']}", "to": f"task:{b['data']['id']}", "type": "related"}, headers={**h, "If-Match": str(l1.json()["revision"])})
    assert d.status_code == 200 and d.json()["data"]["deleted"] is True
    assert client.post("/api/v2/links", json={"from": f"task:{a['data']['id']}", "to": f"task:{a['data']['id']}", "type": "related"}, headers={**h, "If-Match": str(d.json()["revision"])}).status_code == 422


def test_precheck_endpoint_and_list_search_and_limit(seeded):
    client, h = seeded
    for i in range(3):
        create_one(client, h, data={"title": f"开发风险排查案例{i}", "detail": "正文", "owner": "张三", "due_date": "2027-06-30", "stage_id": 11})
    p = client.post("/api/v2/precheck/local", json={"kind": "task", "candidate": {"title": "开发风险排查案例0", "stage_id": 11, "detail": "d", "owner": "张", "due_date": "2027-01-01"}}, headers=h)
    assert p.status_code == 200
    pdata = p.json()["data"]
    assert set(pdata) >= {"issues", "duplicates", "can_save", "check_ms"}
    assert pdata["duplicates"][0]["score"] == 1.0

    q4 = client.get("/api/v2/records", params={"q": "开发风险", "limit": 2, "include_facets": "1"})
    assert q4.status_code == 200 and len(q4.json()["data"]["items"]) == 2
    assert q4.json()["data"]["page"]["has_more"] is True

    # Bulk insert 220 tasks directly to verify limit clamp <= 200 and 500-row pagination via API.
    with UnitOfWork(client.app.state.db_path) as uow:
        for i in range(220):
            rid = uow.alloc_id("task")
            uow.conn.execute(
                "INSERT INTO records (id, kind, title, status, due_date) VALUES (?, 'task', ?, 'todo', '2027-01-01')",
                (rid, f"分页合成任务{i:03d}"),
            )
            uow.conn.execute("INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, '', '', 'task')", (rid, f"分页合成任务{i:03d}"))
    clamp = client.get("/api/v2/records", params={"limit": 5000})
    assert clamp.status_code == 200 and len(clamp.json()["data"]["items"]) == 200

    ids = []
    cursor = None
    while True:
        params = {"kind": "task", "limit": 60, "cursor": cursor}
        res = client.get("/api/v2/records", params=params).json()["data"]
        ids.extend(it["id"] for it in res["items"])
        if not res["page"]["has_more"]:
            break
        cursor = res["page"]["next_cursor"]
    assert len(ids) == len(set(ids)) and len(ids) >= 223


def test_p_b10_ten_threads_same_if_match_exactly_one_success(seeded):
    client, h = seeded
    r = create_one(client, h)
    tid, rev = r.json()["data"]["id"], r.json()["revision"]
    url = f"/api/v2/records/task/{tid}"

    results = []
    lock = threading.Lock()

    def worker(i):
        resp = client.patch(
            url, json={"changes": {"title": f"并发胜者{i}"}},
            headers={**h, "If-Match": f'"rev-{rev}"'},
        )
        with lock:
            results.append((resp.status_code, i, resp.json()))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    codes = [c for c, _, _ in results]
    assert codes.count(200) == 1 and codes.count(412) == 9, codes
    winner = next(i for c, i, _ in results if c == 200)
    detail = client.get(url).json()["data"]
    assert detail["title"] == f"并发胜者{winner}"
    for code, _, body in results:
        if code == 412:
            assert body["error"]["code"] == "revision_conflict"


def test_single_field_patch_business_rows_and_aux_rows(seeded):
    client, h = seeded
    r = create_one(client, h)
    tid = r.json()["data"]["id"]
    with UnitOfWork(client.app.state.db_path) as uow:
        other_rid = uow.alloc_id("task")
        uow.conn.execute("INSERT INTO records (id, kind, title, status) VALUES (?, 'task', '别行', 'todo')", (other_rid,))

    ro = engine.connection(client.app.state.db_path, readonly=True)
    with ro as c:
        before = tuple(c.execute("SELECT title, updated_at, revision FROM records WHERE id = ?", (other_rid,)).fetchone())

    uow = UnitOfWork(client.app.state.db_path)
    uow.__enter__()
    stmts: list[str] = []
    uow.conn.set_trace_callback(stmts.append)
    try:
        update_record(uow, "task", tid, {"title": "追踪单行修改"})
        uow.__exit__(None, None, None)
    except BaseException as exc:
        uow.__exit__(type(exc), exc, exc.__traceback__)
        raise

    writes = [s for s in stmts if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert len(writes) <= 12, writes
    assert sum(1 for s in writes if s.upper().startswith("UPDATE RECORDS")) == 1

    with engine.connection(client.app.state.db_path, readonly=True) as c:
        after = tuple(c.execute("SELECT title, updated_at, revision FROM records WHERE id = ?", (other_rid,)).fetchone())
    assert after == before

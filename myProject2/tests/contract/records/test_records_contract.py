from __future__ import annotations


def assert_error_envelope(resp, status, code=None):
    assert resp.status_code == status, (status, resp.status_code, resp.text[:300])
    body = resp.json()
    assert "error" in body and "data" not in body
    err = body["error"]
    assert set(err) >= {"code", "message", "details", "request_id"}
    assert isinstance(err["code"], str) and isinstance(err["message"], str)
    assert isinstance(err["request_id"], str) and err["request_id"]
    if code is not None:
        assert err["code"] == code
    assert "Traceback" not in resp.text


def test_error_matrix_envelopes(client, csrf_headers, stage_env):
    # 403 CSRF missing
    r403 = client.post("/api/v2/records", json={"kind": "task", "data": {}}, headers={"Idempotency-Key": "x"})
    assert_error_envelope(r403, 403, "csrf_failed")

    # 400 invalid If-Match format
    r400 = client.patch("/api/v2/records/task/1", json={"changes": {}}, headers={**csrf_headers, "If-Match": "abc"})
    assert_error_envelope(r400, 400)

    # 404 nonexistent record and kind
    assert_error_envelope(client.get("/api/v2/records/task/99999"), 404, "not_found")
    assert_error_envelope(client.get("/api/v2/records/notkind/1"), 404, "not_found")
    assert_error_envelope(client.get("/api/v2/records/precheck"), 404, "not_found")

    # 422 validation error with details.fields
    r422 = client.post(
        "/api/v2/records",
        json={"kind": "task", "data": {"title": "无阶段"}},
        headers={**csrf_headers, "Idempotency-Key": "c-422"},
    )
    assert_error_envelope(r422, 422, "validation_error")
    assert r422.json()["error"]["details"]["fields"][0]["field"] == "stage_id"

    # Create valid task for 428/412/409
    ok = client.post(
        "/api/v2/records",
        json={"kind": "task", "data": {"title": "契约任务", "detail": "d", "owner": "张三", "due_date": "2027-01-01", "stage_id": stage_env}},
        headers={**csrf_headers, "Idempotency-Key": "c-ok"},
    )
    assert ok.status_code == 201
    assert ok.headers["etag"] == f'"rev-{ok.json()["revision"]}"'
    assert isinstance(ok.json()["data"]["need_info"], int)
    tid, rev = ok.json()["data"]["id"], ok.json()["revision"]

    assert_error_envelope(
        client.patch(f"/api/v2/records/task/{tid}", json={"changes": {"title": "x"}}, headers=csrf_headers),
        428, "precondition_required",
    )
    assert_error_envelope(
        client.patch(f"/api/v2/records/task/{tid}", json={"changes": {"title": "x"}}, headers={**csrf_headers, "If-Match": '"rev-0"'}),
        412, "revision_conflict",
    )

    # 409 unfinished_dependencies and idempotency_key_reused
    r = client.post("/api/v2/records", json={"kind": "task", "data": {"title": "另一个", "detail": "d", "owner": "张三", "due_date": "2027-01-01", "stage_id": stage_env}}, headers={**csrf_headers, "Idempotency-Key": "c-ok"})
    assert_error_envelope(r, 409, "idempotency_key_reused")


def test_precheck_fixed_route_not_swallowed_and_consistent_envelope(client, csrf_headers):
    r = client.post(
        "/api/v2/precheck/local",
        json={"kind": "task", "candidate": {"title": "预检标题", "stage_id": 999999}},
        headers=csrf_headers,
    )
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["revision"], int) and "data" in body
    assert r.headers["etag"] == f'"rev-{body["revision"]}"'
    assert body["data"]["can_save"] is False

    # Also GET /api/v2/records works with empty data.
    g = client.get("/api/v2/records", params={"limit": 10})
    assert g.status_code == 200
    assert set(g.json()["data"]) >= {"items", "page", "facets"}

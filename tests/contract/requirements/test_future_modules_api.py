from __future__ import annotations

import sqlite3

from tests.contract.requirements.test_requirements_api import make_item, save


def _rev(client) -> int:
    return client.get("/api/v2/future-modules").json()["revision"]


def _headers(csrf_headers, rev):
    h = dict(csrf_headers)
    if rev is not None:
        h["If-Match"] = f'"rev-{rev}"'
    return h


def _create_future(client, csrf_headers, name):
    r = client.post(
        "/api/v2/future-modules",
        json={"name": name},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _save_new_req(client, csrf_headers, rid, mid):
    rev = client.get("/api/v2/requirements").json()["revision"]
    r = save(client, csrf_headers, rev, make_item(rid, mid))
    assert r.status_code == 200, r.text
    return r.json()["data"]["item"]


def test_future_modules_crud_validation_and_preconditions(client, csrf_headers, module_id, app):
    initial = client.get("/api/v2/future-modules")
    assert initial.status_code == 200
    body = initial.json()
    assert body["data"] == {"items": []}
    assert initial.headers["etag"] == f'"rev-{body["revision"]}"'

    r = client.post("/api/v2/future-modules", json={"name": "Alpha"}, headers=csrf_headers)
    assert r.status_code == 428 and r.json()["error"]["code"] == "precondition_required"

    rev = _rev(client)
    r = client.post(
        "/api/v2/future-modules",
        json={"name": "  Alpha  "},
        headers=_headers(csrf_headers, rev),
    )
    assert r.status_code == 201 and r.json()["revision"] == rev + 1
    item = r.json()["data"]
    assert set(item.keys()) == {"id", "name", "deleted"}
    assert item == {"id": item["id"], "name": "Alpha", "deleted": False}
    assert r.headers["etag"] == f'"rev-{rev + 1}"'

    for bad_name in ("alpha", "ALPHA"):
        r_dup = client.post(
            "/api/v2/future-modules",
            json={"name": bad_name},
            headers=_headers(csrf_headers, _rev(client)),
        )
        assert r_dup.status_code == 422 and r_dup.json()["error"]["details"]["field"] == "name"

    for bad in ("", "   ", "x" * 101, 123, None):
        r_bad = client.post(
            "/api/v2/future-modules",
            json={"name": bad},
            headers=_headers(csrf_headers, _rev(client)),
        )
        assert r_bad.status_code == 422 and r_bad.json()["error"]["details"]["field"] == "name"

    r_long_ok = client.post(
        "/api/v2/future-modules",
        json={"name": "长" * 100},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_long_ok.status_code == 201
    second = r_long_ok.json()["data"]

    r_stale = client.patch(
        f"/api/v2/future-modules/{item['id']}",
        json={"name": "改名"},
        headers=_headers(csrf_headers, _rev(client) - 1),
    )
    assert r_stale.status_code == 412

    r_patch = client.patch(
        f"/api/v2/future-modules/{item['id']}",
        json={"changes": {"name": "改名后"}},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_patch.status_code == 200 and r_patch.json()["data"]["name"] == "改名后"
    assert set(r_patch.json()["data"].keys()) == {"id", "name", "deleted"}

    r_dup_patch = client.patch(
        f"/api/v2/future-modules/{second['id']}",
        json={"name": "改名后"},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_dup_patch.status_code == 422

    for mid in (module_id, 999999):
        r_p = client.patch(
            f"/api/v2/future-modules/{mid}",
            json={"name": "不应成功"},
            headers=_headers(csrf_headers, _rev(client)),
        )
        assert r_p.status_code == 404 and r_p.json()["error"]["code"] == "not_found"

    r_no_im = client.post(f"/api/v2/future-modules/{item['id']}/delete", headers=csrf_headers)
    assert r_no_im.status_code == 428

    r_del = client.post(
        f"/api/v2/future-modules/{item['id']}/delete",
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_del.status_code == 200
    assert r_del.json()["data"] == {"id": item["id"], "deleted": True}

    r_del_again = client.post(
        f"/api/v2/future-modules/{item['id']}/delete",
        json={},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_del_again.status_code == 404
    r_patch_deleted = client.patch(
        f"/api/v2/future-modules/{item['id']}",
        json={"name": "再改"},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_patch_deleted.status_code == 404

    with sqlite3.connect(app.state.ctx.db_path) as conn:
        tomb = conn.execute(
            "SELECT 1 FROM tombstones WHERE kind = 'module' AND entity_id = ?", (item["id"],)
        ).fetchone()
        topics = [r[0] for r in conn.execute("SELECT topic FROM outbox_events").fetchall()]
    assert tomb is None
    assert "future_module.changed" in topics
    formal_outbox = [t for t in topics if t == "module.changed"]
    assert len(formal_outbox) == 1  # only the formal module from fixture


def test_future_module_isolation_from_formal_module_surfaces(client, csrf_headers, module_id):
    fm = _create_future(client, csrf_headers, "未来隔离模块")
    fid = fm["id"]

    saved = _save_new_req(client, csrf_headers, "F-ISO-1", fid)
    assert saved["module_id"] == fid

    boot = client.get("/api/v2/bootstrap").json()["data"]["modules"]
    assert module_id in {m["id"] for m in boot}
    assert fid not in {m["id"] for m in boot}

    mods = client.get("/api/v2/modules").json()["data"]
    assert isinstance(mods, list)
    assert fid not in {m["id"] for m in mods}
    assert module_id in {m["id"] for m in mods}

    hb = client.get("/api/v2/home-board").json()["data"]["modules"]
    assert fid not in {m["id"] for m in hb}
    assert module_id in {m["id"] for m in hb}

    rev = _rev(client)
    r_stage = client.post(
        "/api/v2/stages",
        json={"module_id": fid, "name": "不应允许的阶段"},
        headers={**csrf_headers, "If-Match": f'"rev-{rev}"'},
    )
    assert r_stage.status_code == 422

    r_upd_formal = client.patch(
        f"/api/v2/modules/{fid}",
        json={"name": "改不动"},
        headers=_headers(csrf_headers, rev),
    )
    assert r_upd_formal.status_code == 404

    r_del_formal = client.post(
        f"/api/v2/modules/{fid}/delete",
        json={"name": fm["name"]},
        headers=_headers(csrf_headers, rev),
    )
    assert r_del_formal.status_code == 404
    assert client.get(f"/api/v2/future-modules").json()["data"]["items"][0]["deleted"] is False


def test_deleted_future_module_keeps_requirements_and_allows_pool_edits(client, csrf_headers, module_id):
    f1 = _create_future(client, csrf_headers, "未来甲")
    f2 = _create_future(client, csrf_headers, "未来乙")
    _save_new_req(client, csrf_headers, "F-DEL-1", f1["id"])
    _save_new_req(client, csrf_headers, "F-KEEP-1", module_id)

    r_del1 = client.post(
        f"/api/v2/future-modules/{f1['id']}/delete",
        json={},
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_del1.status_code == 200

    items = client.get("/api/v2/future-modules").json()["data"]["items"]
    assert [i["deleted"] for i in items] == [False, True]
    assert {i["name"] for i in items} == {"未来甲", "未来乙"}

    reqs = {r["id"]: r for r in client.get("/api/v2/requirements").json()["data"]["items"]}
    assert "F-DEL-1" in reqs and reqs["F-DEL-1"]["module_id"] == f1["id"]

    rev = client.get("/api/v2/requirements").json()["revision"]
    upd = {**reqs["F-DEL-1"], "title": "改标题仍可保存"}
    r_upd = save(client, csrf_headers, rev, upd, create=False)
    assert r_upd.status_code == 200 and r_upd.json()["data"]["item"]["title"] == "改标题仍可保存"
    rev = r_upd.json()["revision"]

    other = {**reqs["F-KEEP-1"], "title": "池内其他需求正常保存"}
    r_other = save(client, csrf_headers, rev, other, create=False)
    assert r_other.status_code == 200, r_other.text
    rev = r_other.json()["revision"]

    r_new_deleted = save(client, csrf_headers, rev, make_item("F-DEL-2", f1["id"]))
    assert r_new_deleted.status_code == 422
    assert r_new_deleted.json()["error"]["details"]["field"] == "module_id"

    r_rebind = save(
        client,
        csrf_headers,
        rev,
        {**r_upd.json()["data"]["item"], "module_id": f1["id"]},
        create=False,
    )
    assert r_rebind.status_code == 200  # same module_id remains allowed

    _save_new_req(client, csrf_headers, "F-OTHER-1", f2["id"])
    r_del2 = client.post(
        f"/api/v2/future-modules/{f2['id']}/delete",
        headers=_headers(csrf_headers, _rev(client)),
    )
    assert r_del2.status_code == 200

    rev = client.get("/api/v2/requirements").json()["revision"]
    f1_req = {**r_upd.json()["data"]["item"], "module_id": f2["id"]}
    r_move_deleted = save(client, csrf_headers, rev, f1_req, create=False)
    assert r_move_deleted.status_code == 422

    # Soft-deleted future module names can also be reused after deletion.
    recreated = _create_future(client, csrf_headers, "未来甲")
    assert recreated["id"] != f1["id"] and recreated["deleted"] is False

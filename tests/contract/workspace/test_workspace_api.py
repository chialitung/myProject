from __future__ import annotations

import inspect
import threading

from uuid import uuid4

from app.modules.workspace.application import handlers as h_mod
from tests.contract.workspace.conftest import insert_record, insert_records_bulk, write_json


def test_frozen_handler_signatures():
    expected = {
        "create_module": ["uow", "data"],
        "update_module": ["uow", "module_id", "changes"],
        "delete_modules": ["uow", "ids", "acknowledgements"],
        "create_stage": ["uow", "data"],
        "update_stage": ["uow", "stage_id", "changes"],
        "delete_stages": ["uow", "ids", "acknowledgements"],
        "reorder_entities": ["uow", "kind", "ids", "parent_id"],
        "create_stakeholder": ["uow", "data"],
        "update_stakeholder": ["uow", "stakeholder_id", "changes"],
        "delete_stakeholder": ["uow", "stakeholder_id"],
    }
    for name, params in expected.items():
        sig = inspect.signature(getattr(h_mod, name))
        assert list(sig.parameters) == params, name
        assert sig.return_annotation is not inspect.Signature.empty or name in ("reorder_entities", "delete_stakeholder")


def _mk_module(client, h, name="模块甲", key="k-mod-1"):
    r = write_json(client, h, "POST", "/api/v2/modules", {"name": name}, idem_key=key or uuid4().hex)
    assert r.status_code == 201, r.text
    return r.json()


def _mk_stage(client, h, mid, key="dev", plan=("2026-12-01", "2026-12-25")):
    body = {"module_id": mid, "stage_key": key, "plan_start": plan[0], "plan_end": plan[1]}
    r = write_json(client, h, "POST", "/api/v2/stages", body, idem_key=f"stage-{uuid4().hex}")
    assert r.status_code == 201, r.text
    return r.json()


def test_module_crud_idempotency_if_match_and_revision(client, csrf_headers):
    r = client.post("/api/v2/modules", json={"name": "无幂等"}, headers=csrf_headers)
    assert r.status_code == 422
    r = client.post("/api/v2/modules", json={"name": "无CSRF"}, headers={"Idempotency-Key": "x"})
    assert r.status_code == 403

    b1 = _mk_module(client, csrf_headers, "模块甲", "m-dup")
    assert b1["revision"] == 1 and b1["data"]["archived"] == 0
    r_replay = write_json(client, csrf_headers, "POST", "/api/v2/modules", {"name": "模块甲"}, idem_key="m-dup")
    assert r_replay.status_code == 201 and r_replay.json() == b1 and r_replay.headers["etag"] == f'"rev-{b1["revision"]}"'
    r_409 = write_json(client, csrf_headers, "POST", "/api/v2/modules", {"name": "别的名字"}, idem_key="m-dup")
    assert r_409.status_code == 409 and r_409.json()["error"]["code"] == "idempotency_key_reused"

    mid = b1["data"]["id"]
    r428 = client.patch(f"/api/v2/modules/{mid}", json={"name": "改名"}, headers=csrf_headers)
    assert r428.status_code == 428 and r428.json()["error"]["code"] == "precondition_required"
    r412 = write_json(client, csrf_headers, "PATCH", f"/api/v2/modules/{mid}", {"name": "改名"}, if_match=999)
    assert r412.status_code == 412 and r412.json()["error"]["details"]["current_revision"] == 1
    r200 = write_json(client, csrf_headers, "PATCH", f"/api/v2/modules/{mid}", {"name": "改名", "archived": True}, if_match=1)
    assert r200.status_code == 200 and r200.json()["revision"] == 2 and r200.json()["data"]["archived"] == 1

    r422 = write_json(client, csrf_headers, "PATCH", f"/api/v2/modules/{mid}", {"name": "  "}, if_match=2)
    assert r422.status_code == 422 and r422.json()["error"]["code"] == "validation_error"
    r404 = write_json(client, csrf_headers, "PATCH", "/api/v2/modules/99999", {"name": "x"}, if_match=2)
    assert r404.status_code == 404 and r404.json()["error"]["code"] == "not_found"

    tree = client.get("/api/v2/modules")
    assert tree.headers["etag"] == '"rev-2"' and tree.json()["data"][0]["name"] == "改名"


def test_stage_date_rules_and_validation(client, csrf_headers):
    mid = _mk_module(client, csrf_headers)["data"]["id"]
    r_bad = write_json(client, csrf_headers, "POST", "/api/v2/stages", {"module_id": mid, "stage_key": "dev", "plan_start": "2026-12-01"}, idem_key="st-bad")
    assert r_bad.status_code == 422
    r_key = write_json(client, csrf_headers, "POST", "/api/v2/stages", {"module_id": mid, "stage_key": "nope", "plan_start": "2026-12-01", "plan_end": "2026-12-05"}, idem_key="st-key")
    assert r_key.status_code == 422

    s = _mk_stage(client, csrf_headers, mid)
    st = s["data"]
    assert st["name"] == "开发实施" and st["progress"] == 0
    rev = s["revision"]
    r422 = write_json(client, csrf_headers, "PATCH", f"/api/v2/stages/{st['id']}", {"plan_start": None}, if_match=rev)
    assert r422.status_code == 422
    r200 = write_json(client, csrf_headers, "PATCH", f"/api/v2/stages/{st['id']}", {"plan_start": None, "plan_end": None}, if_match=rev)
    assert r200.status_code == 200 and r200.json()["data"]["is_estimated"] == 0


def test_reorder_full_coverage_and_rollback(client, csrf_headers, app):
    ids = [_mk_module(client, csrf_headers, f"M{i}", f"mr-{i}")["data"]["id"] for i in range(3)]
    rev = client.get("/api/v2/modules").json()["revision"]
    r_bad = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "module", "ids": ids[:2]}, if_match=rev)
    assert r_bad.status_code == 422
    r_dup = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "module", "ids": [ids[0], ids[0], ids[1]]}, if_match=rev)
    assert r_dup.status_code == 422
    r_kind = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "bogus", "ids": ids}, if_match=rev)
    assert r_kind.status_code == 422
    assert client.get("/api/v2/modules").json()["revision"] == rev

    order = [ids[2], ids[0], ids[1]]
    r_ok = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "module", "ids": order}, if_match=rev)
    assert r_ok.status_code == 200 and r_ok.json()["revision"] == rev + 1
    got_ids = [m["id"] for m in client.get("/api/v2/modules").json()["data"]]
    assert got_ids == order

    # Task reorder scoped to a stage.
    s1 = _mk_stage(client, csrf_headers, ids[2], "dev", ("2026-12-01", "2026-12-20"))["data"]
    s2 = _mk_stage(client, csrf_headers, ids[2], "st", ("2026-12-21", "2026-12-28"))["data"]
    db_path = app.state.db_path
    t1 = insert_record(db_path, "task", "T1", ids[2], s1["id"])
    t2 = insert_record(db_path, "task", "T2", ids[2], s1["id"])
    t3 = insert_record(db_path, "task", "T3", ids[2], s2["id"])
    rev = client.get("/api/v2/modules").json()["revision"]
    r_t = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "task", "ids": [t2, t1], "parent_id": s1["id"]}, if_match=rev)
    assert r_t.status_code == 200
    r_t_bad = write_json(client, csrf_headers, "POST", "/api/v2/reorder", {"kind": "task", "ids": [t2, t3], "parent_id": s1["id"]}, if_match=r_t.json()["revision"])
    assert r_t_bad.status_code == 422


def test_module_delete_name_confirmation_cascade_tombstones_and_alloc(client, csrf_headers, app):
    db_path = app.state.db_path
    m1 = _mk_module(client, csrf_headers, "要删模块", "dm1")["data"]
    m2 = _mk_module(client, csrf_headers, "保留模块", "dm2")["data"]
    s1 = _mk_stage(client, csrf_headers, m1["id"], "dev")["data"]
    s2 = _mk_stage(client, csrf_headers, m1["id"], "st")["data"]
    s_other = _mk_stage(client, csrf_headers, m2["id"], "dev")["data"]

    t1 = insert_record(db_path, "task", "任务1", m1["id"], s1["id"])
    t2 = insert_record(db_path, "task", "任务2", m1["id"], s2["id"])
    r1 = insert_record(db_path, "risk", "风险1", m1["id"], s1["id"])
    a1 = insert_record(db_path, "agenda", "事项1", m1["id"], s1["id"])
    t_keep = insert_record(db_path, "task", "保留任务", m2["id"], s_other["id"])

    from app.platform.db import engine
    with engine.connection(db_path) as conn:
        conn.execute(
            "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) VALUES "
            "('task', ?, 'task', ?, 'depends', '', '2026-12-01'), "
            "('task', ?, 'task', ?, 'related', '', '2026-12-01')",
            (t1, t_keep, t_keep, t2),
        )
        conn.execute("INSERT INTO agenda_task_links (agenda_id, task_id) VALUES (?, ?)", (a1, t1))
        conn.execute("INSERT INTO agenda_task_links (agenda_id, task_id) VALUES (?, ?)", (a1, t_keep))
        conn.execute("INSERT INTO agenda_risk_links (agenda_id, risk_id) VALUES (?, ?)", (a1, r1))
        alloc_before = dict(conn.execute("SELECT kind, next_id FROM id_alloc").fetchall())

    rev = client.get("/api/v2/modules").json()["revision"]
    r_no = client.post(f"/api/v2/modules/{m1['id']}/delete", json={}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert r_no.status_code == 409 and r_no.json()["error"]["code"] == "confirm_deletion"
    conf = r_no.json()["error"]["details"]["confirmations"]
    assert conf == [{"type": "module", "id": m1["id"], "name": "要删模块"}]
    assert r_no.json()["error"]["details"]["summary"]["stages"] == 2

    r_badname = client.post(f"/api/v2/modules/{m1['id']}/delete", json={"name": "错名"}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert r_badname.status_code == 409
    assert client.get("/api/v2/modules").json()["revision"] == rev

    r_ok = client.post(f"/api/v2/modules/{m1['id']}/delete", json={"name": "要删模块"}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert r_ok.status_code == 200 and r_ok.json()["revision"] == rev + 1

    with engine.connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM modules WHERE id = ?", (m1["id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM stages WHERE module_id = ?", (m1["id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM records WHERE id IN (?,?,?)", (t1, t2, r1)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM records WHERE id = ?", (t_keep,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM record_links WHERE src_id IN (?,?) OR dst_id IN (?,?)", (t1, t2, t1, t2)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM record_fts WHERE rowid IN (?,?,?,?)", (t1, t2, r1, a1)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agenda_task_links WHERE agenda_id = ?", (a1,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agenda_risk_links WHERE agenda_id = ?", (a1,)).fetchone()[0] == 0
        tombs = {(r[0], r[1]) for r in conn.execute("SELECT kind, entity_id FROM tombstones").fetchall()}
        assert ("module", m1["id"]) in tombs and ("stage", s1["id"]) in tombs and ("stage", s2["id"]) in tombs
        assert ("task", t1) in tombs and ("task", t2) in tombs and ("risk", r1) in tombs and ("agenda", a1) in tombs
        alloc_after = dict(conn.execute("SELECT kind, next_id FROM id_alloc").fetchall())
        for k in ("module", "record"):
            assert alloc_after[k] == alloc_before[k]

    r_retired = write_json(client, csrf_headers, "POST", "/api/v2/modules", {"id": m1["id"], "name": "复用旧ID"}, idem_key="retire-1")
    assert r_retired.status_code == 409 and r_retired.json()["error"]["code"] == "retired_id"
    new_m = _mk_module(client, csrf_headers, "新模块不复用ID", "dm-new")
    assert new_m["data"]["id"] not in (m1["id"], m2["id"])


def test_delete_stages_scoped_and_name_confirmation(client, csrf_headers, app):
    db_path = app.state.db_path
    m = _mk_module(client, csrf_headers, "M")["data"]
    s1 = _mk_stage(client, csrf_headers, m["id"], "dev")["data"]
    s2 = _mk_stage(client, csrf_headers, m["id"], "st")["data"]
    t1 = insert_record(db_path, "task", "S1任务", m["id"], s1["id"])
    t2 = insert_record(db_path, "task", "S2任务", m["id"], s2["id"])

    rev = client.get("/api/v2/modules").json()["revision"]
    r409 = client.post(f"/api/v2/stages/{s1['id']}/delete", json={}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert r409.status_code == 409
    assert r409.json()["error"]["details"]["confirmations"][0]["type"] == "stage"

    r200 = client.post(f"/api/v2/stages/{s1['id']}/delete", json={"acknowledgements": [{"type": "stage", "id": s1["id"], "name": s1["name"]}]}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert r200.status_code == 200
    from app.platform.db import engine
    with engine.connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM stages WHERE id = ?", (s1["id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM stages WHERE id = ?", (s2["id"],)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM records WHERE id = ?", (t1,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM records WHERE id = ?", (t2,)).fetchone()[0] == 1


def test_stakeholder_note_legacy_placeholder_normalized(client, csrf_headers):
    b = write_json(client, csrf_headers, "POST", "/api/v2/stakeholders", {"name": "赵工", "note": "[]"}, idem_key="sh-note-1")
    assert b.status_code == 201 and b.json()["data"]["note"] == ""
    sid, rev = b.json()["data"]["id"], b.json()["revision"]

    u = write_json(client, csrf_headers, "PATCH", f"/api/v2/stakeholders/{sid}", {"note": "正常备注"}, if_match=rev)
    assert u.status_code == 200 and u.json()["data"]["note"] == "正常备注"
    rev = u.json()["revision"]

    u = write_json(client, csrf_headers, "PATCH", f"/api/v2/stakeholders/{sid}", {"role": "客户"}, if_match=rev)
    assert u.status_code == 200 and u.json()["data"]["note"] == "正常备注"
    rev = u.json()["revision"]

    u = write_json(client, csrf_headers, "PATCH", f"/api/v2/stakeholders/{sid}", {"note": "[]"}, if_match=rev)
    assert u.status_code == 200 and u.json()["data"]["note"] == ""
    rev = u.json()["revision"]

    lst = client.get("/api/v2/stakeholders")
    assert lst.json()["data"][0]["note"] == ""
    d = client.post(f"/api/v2/stakeholders/{sid}/delete", headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert d.status_code == 200


def test_stakeholder_crud_and_optimistic_lock(client, csrf_headers):
    b = write_json(client, csrf_headers, "POST", "/api/v2/stakeholders", {"name": "王经理", "role": "客户", "email": "w@example.com"}, idem_key="sh1")
    assert b.status_code == 201 and b.json()["revision"] >= 1
    bj = b.json()
    sid = bj["data"]["id"]
    rev = bj["revision"]
    lst = client.get("/api/v2/stakeholders")
    assert lst.json()["data"][0]["name"] == "王经理"
    u = write_json(client, csrf_headers, "PATCH", f"/api/v2/stakeholders/{sid}", {"role": "甲方负责人", "enabled": False}, if_match=rev)
    assert u.status_code == 200 and u.json()["data"]["enabled"] == 0 and u.json()["revision"] == rev + 1
    rev = u.json()["revision"]
    d = client.post(f"/api/v2/stakeholders/{sid}/delete", headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert d.status_code == 200 and client.get("/api/v2/stakeholders").json()["data"] == []

    # 10 concurrent writers with same If-Match -> exactly one 200 and nine 412 (P-B10 pattern).
    b2 = _mk_module(client, csrf_headers, "并发模块", "conc-m")
    mid, rev = b2["data"]["id"], b2["revision"]
    statuses = []
    lock = threading.Lock()

    def worker(i):
        r = write_json(client, csrf_headers, "PATCH", f"/api/v2/modules/{mid}", {"name": f"并发{i}"}, if_match=rev)
        with lock:
            statuses.append(r.status_code)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=15)
    assert statuses.count(200) == 1 and statuses.count(412) == 9


def test_bootstrap_shape_and_size_under_many_records(client, csrf_headers, app):
    m = _mk_module(client, csrf_headers, "Bootstrap模块")["data"]
    st = _mk_stage(client, csrf_headers, m["id"], "dev")["data"]
    insert_records_bulk(app.state.db_path, 2000, "明细任务标题不能出现在bootstrap", m["id"], st["id"])
    r = client.get("/api/v2/bootstrap")
    assert r.status_code == 200 and r.headers["etag"] == f'"rev-{r.json()["revision"]}"'
    data = r.json()["data"]
    assert set(data) == {"project", "modules", "stakeholders", "capabilities", "preferences"}
    assert data["capabilities"] == {"ai": False, "vector": False, "email": False}
    assert data["preferences"]["theme"] == "jade"
    assert data["modules"][0]["stages"][0]["total_count"] == 2000
    assert len(r.content) < 150_000

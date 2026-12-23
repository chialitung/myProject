from __future__ import annotations

from app.modules.requirements.domain import FIELDS


def make_item(rid: str, mid: int, **kw) -> dict:
    d = {
        "id": rid,
        "title": f"需求{rid}",
        "requester": "李工",
        "proposed_at": "2026-12-20",
        "description": f"描述{rid}",
        "status": "review",
        "version": "",
        "reason": "",
        "module_id": mid,
    }
    d.update(kw)
    return d


def save(client, h, rev, item, links=None, create=True, if_match=None):
    im = if_match if if_match is not None else rev
    hdrs = dict(h)
    if im is not None:
        hdrs["If-Match"] = f'"rev-{im}"'
    return client.post(
        "/api/v2/requirements/save",
        json={"item": item, "links": links if links is not None else [], "create": create},
        headers=hdrs,
    )


def test_requirements_save_preconditions_and_lifecycle(client, csrf_headers, module_id):
    r_no_im = client.post("/api/v2/requirements/save", json={"item": make_item("R1", module_id), "links": [], "create": True}, headers=csrf_headers)
    assert r_no_im.status_code == 428 and r_no_im.json()["error"]["code"] == "precondition_required"

    rev = client.get("/api/v2/requirements").json()["revision"]
    r_client_progress = save(client, csrf_headers, rev, make_item("R1", module_id, progress=[{"id": "initial", "date": "2026-12-20", "body": "客户端自带"}]))
    assert r_client_progress.status_code == 422 and "初版由系统创建" in r_client_progress.json()["error"]["message"]

    r_stale = save(client, csrf_headers, 999, make_item("R1", module_id))
    assert r_stale.status_code == 412 and r_stale.json()["revision"] == rev

    r1 = save(client, csrf_headers, rev, make_item("R1", module_id, proposed_at="2026-12-21T09:30:00+08:00"))
    assert r1.status_code == 200 and r1.json()["revision"] == rev + 1
    item1 = r1.json()["data"]["item"]
    assert set(item1.keys()) == FIELDS
    assert item1["proposed_at"] == "2026-12-21"
    assert item1["progress"] == [{"id": "initial", "date": "2026-12-21", "body": item1["description"]}]
    assert r1.headers["etag"] == f'"rev-{r1.json()["revision"]}"'

    # Duplicate create -> 409 even with current If-Match; create=False missing -> 404.
    r_dup = save(client, csrf_headers, r1.json()["revision"], make_item("R1", module_id), create=True)
    assert r_dup.status_code == 409
    r_missing = save(client, csrf_headers, r1.json()["revision"], make_item("NOPE", module_id), create=False)
    assert r_missing.status_code == 404

    # Update with links and progress editing.
    r2 = save(client, csrf_headers, r1.json()["revision"], make_item("R2", module_id), links=[], create=True)
    rev = r2.json()["revision"]
    upd_item = make_item("R1", module_id, status="scheduled", version="v3", proposed_at="2026-12-22")
    upd_item["progress"] = [
        {"id": "initial", "date": "2026-12-21", "body": item1["description"]},
        {"id": "p2", "date": "2026-12-22", "body": "排入 v3 版本"},
    ]
    r_upd = save(client, csrf_headers, rev, upd_item, links=[{"from": "R2", "to": "R1", "type": "depends"}], create=False)
    assert r_upd.status_code == 200, r_upd.text
    assert r_upd.json()["data"]["item"]["version"] == "v3"
    assert len(r_upd.json()["data"]["item"]["progress"]) == 2
    assert r_upd.json()["data"]["links"] == [{"from": "R2", "to": "R1", "type": "depends"}]

    lst = client.get("/api/v2/requirements")
    assert lst.status_code == 200 and len(lst.json()["data"]["items"]) == 2
    det = client.get("/api/v2/requirements/R1")
    assert det.status_code == 200 and det.json()["data"]["id"] == "R1"
    assert client.get("/api/v2/requirements/UNKNOWN").status_code == 404


def test_requirements_full_links_replacement_and_cycle_rollback(client, csrf_headers, module_id):
    rev = client.get("/api/v2/requirements").json()["revision"]
    for rid in ("A", "B", "C"):
        r = save(client, csrf_headers, rev, make_item(rid, module_id))
        rev = r.json()["revision"]

    e1 = {"from": "A", "to": "B", "type": "depends"}
    e2 = {"from": "B", "to": "C", "type": "depends"}
    r1 = save(client, csrf_headers, rev, make_item("A", module_id, title="A更新"), links=[e1], create=False)
    assert r1.status_code == 200 and r1.json()["data"]["links"] == [e1]
    rev = r1.json()["revision"]

    # Full pool link replacement: passing both edges keeps both (and order round-trips).
    r2 = save(client, csrf_headers, rev, make_item("B", module_id, title="B更新"), links=[e2, e1], create=False)
    assert r2.status_code == 200 and r2.json()["data"]["links"] == [e2, e1]
    rev = r2.json()["revision"]

    # Omitting e2 replaces whole pool set -> e2 removed.
    r3 = save(client, csrf_headers, rev, make_item("B", module_id), links=[e1], create=False)
    assert r3.status_code == 200 and r3.json()["data"]["links"] == [e1]
    rev = r3.json()["revision"]

    # Cycle B->A plus existing A->B must fail 422 and leave links unchanged.
    cyc = save(client, csrf_headers, rev, make_item("B", module_id), links=[e1, {"from": "B", "to": "A", "type": "depends"}], create=False)
    assert cyc.status_code == 422 and cyc.json()["error"]["code"] == "validation_error"
    assert client.get("/api/v2/requirements").json()["data"]["links"] == [e1]
    assert client.get("/api/v2/requirements").json()["revision"] == rev

    # Status mutex rejection via API.
    bad = save(client, csrf_headers, rev, make_item("C", module_id, status="discarded", reason=""), create=False)
    assert bad.status_code == 422

    # Delete cascades requirement links.
    d = client.post("/api/v2/requirements/delete", json={"id": "A"}, headers={**csrf_headers, "If-Match": f'rev-{rev}'})
    assert d.status_code == 200 and d.json()["revision"] == rev + 1
    pool = client.get("/api/v2/requirements").json()["data"]
    assert {x["id"] for x in pool["items"]} == {"B", "C"} and pool["links"] == []
    d404 = client.post("/api/v2/requirements/delete", json={"id": "A"}, headers={**csrf_headers, "If-Match": f'rev-{rev + 1}'})
    assert d404.status_code == 404

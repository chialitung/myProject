from __future__ import annotations

from datetime import date, timedelta

def test_gantt_window_filter_status_and_dependencies(seed_data):
    client = seed_data["client"]
    start, end = seed_data["d"](-7), seed_data["d"](28)
    r = client.get("/api/v2/gantt", params={"start": start, "end": end})
    assert r.status_code == 200 and r.headers["etag"].startswith('"rev-')
    data = r.json()["data"]
    assert data["range"] == {"start": start, "end": end}

    kinds = {row["kind"] for row in data["rows"]}
    assert "module" in kinds and "stage" in kinds and "task" in kinds
    task_rows = {row["id"]: row for row in data["rows"] if row["kind"] == "task"}
    assert seed_data["t1"] in task_rows and seed_data["t2"] in task_rows
    assert seed_data["t3"] not in task_rows  # outside window
    for tid, row in task_rows.items():
        assert row["key"] == f"task:{tid}" and row["parent_key"]
        assert row["start"] <= end and row["end"] >= start

    dep_pairs = {(d["from"], d["to"]) for d in data["dependencies"]}
    assert (f"task:{seed_data['t1']}", f"task:{seed_data['t2']}") in dep_pairs
    assert (f"task:{seed_data['t3']}", f"task:{seed_data['t1']}") not in dep_pairs

    r_doing = client.get("/api/v2/gantt", params={"start": start, "end": end, "status": "doing"})
    t_ids_doing = {row["id"] for row in r_doing.json()["data"]["rows"] if row["kind"] == "task"}
    assert seed_data["t1"] in t_ids_doing and seed_data["t2"] not in t_ids_doing

    r_mod = client.get("/api/v2/gantt", params={"start": start, "end": end, "module_id": seed_data["m2"]})
    assert all(row["module_id"] == seed_data["m2"] for row in r_mod.json()["data"]["rows"])

    r_bad = client.get("/api/v2/gantt", params={"start": end, "end": start})
    assert r_bad.status_code == 422


def test_graph_and_neighborhood_shapes_depth_types_and_truncation(seed_data):
    client = seed_data["client"]
    m1, t1, t2, r1, t3 = (seed_data[k] for k in ("m1", "t1", "t2", "r1", "t3"))

    g = client.get("/api/v2/graph", params={"module_id": m1, "limit": 3})
    assert g.status_code == 200
    gd = g.json()["data"]
    assert len(gd["nodes"]) == 3 and gd["truncated"] is True
    assert all(n["key"] == f"{n['kind']}:{n['id']}" for n in gd["nodes"])

    g_all = client.get("/api/v2/graph", params={"module_id": m1, "limit": 600})
    gd = g_all.json()["data"]
    assert gd["truncated"] is False
    node_keys = {n["key"] for n in gd["nodes"]}
    assert all(e["from"] in node_keys and e["to"] in node_keys for e in gd["edges"])
    assert {"id", "from", "to", "type", "progress_id"} <= set(gd["edges"][0].keys())

    nb1 = client.get("/api/v2/graph/neighborhood", params={"root": f"task:{t1}", "depth": 1}).json()["data"]
    keys1 = {n["key"] for n in nb1["nodes"]}
    assert keys1 == {f"task:{t1}", f"task:{t2}", f"risk:{r1}", f"task:{t3}"}

    nb2 = client.get("/api/v2/graph/neighborhood", params={"root": f"task:{t1}", "depth": 2}).json()["data"]
    keys2 = {n["key"] for n in nb2["nodes"]}
    assert f"agenda:{seed_data['a1']}" in keys2

    nb_dep = client.get("/api/v2/graph/neighborhood", params={"root": f"task:{t1}", "depth": 1, "types": "depends"}).json()["data"]
    assert {e["type"] for e in nb_dep["edges"]} == {"depends"}
    assert {n["key"] for n in nb_dep["nodes"]} == {f"task:{t1}", f"task:{t2}", f"task:{t3}"}

    assert client.get("/api/v2/graph/neighborhood", params={"root": "badformat"}).status_code == 422
    assert client.get("/api/v2/graph/neighborhood", params={"root": "task:999999"}).status_code == 404
    assert client.get("/api/v2/graph/neighborhood", params={"root": f"task:{t1}", "types": "bogus"}).status_code == 422


def test_neighborhood_node_cap_truncated(seed_data):
    client, root_tid = seed_data["client"], seed_data["t1"]
    # Fan out root t1 to 650 distinct risk records directly in DB.
    from app.platform.db import engine
    from datetime import UTC, datetime
    now = datetime.now(UTC).isoformat()
    with engine.connection(client.app.state.db_path) as conn:
        base = int(conn.execute("SELECT next_id FROM id_alloc WHERE kind='record'").fetchone()[0])
        rows = []
        for i in range(650):
            uid = base + i
            rows.append((uid, "risk", f"扇出风险{i}", "open", seed_data["m1"], seed_data["s1"]["id"], now, now))
        conn.executemany(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.executemany(
            "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) VALUES ('task', ?, 'risk', ?, 'related', '', ?)",
            [(root_tid, r[0], now) for r in rows],
        )
        conn.execute("UPDATE id_alloc SET next_id = ? WHERE kind = 'record'", (base + 650,))
    data = client.get("/api/v2/graph/neighborhood", params={"root": f"task:{root_tid}", "depth": 1}).json()["data"]
    assert len(data["nodes"]) <= 600 and data["truncated"] is True
    assert all(e["from"] in {n["key"] for n in data["nodes"]} and e["to"] in {n["key"] for n in data["nodes"]} for e in data["edges"])


def test_search_fts4_like2_like1_and_groups(seed_data):
    client = seed_data["client"]
    # Add a requirement via save to test group search.
    rev = client.get("/api/v2/requirements").json()["revision"]
    item = {
        "id": "REQ_SEARCH", "title": "开发风险智能预警需求", "requester": "张三",
        "proposed_at": "2026-12-01", "description": "需求池支持智能预警", "status": "review",
        "version": "", "reason": "", "module_id": seed_data["m1"],
    }
    r = client.post("/api/v2/requirements/save", json={"item": item, "links": [], "create": True}, headers={**seed_data["h"], "If-Match": f"rev-{rev}"})
    assert r.status_code == 200

    r4 = client.get("/api/v2/search", params={"q": "开发风险"})
    assert r4.status_code == 200
    rec_ids4 = {x["id"] for x in r4.json()["data"]["records"]}
    assert seed_data["t1"] in rec_ids4
    assert any(x["title"] == "开发风险智能预警需求" for x in r4.json()["data"]["requirements"])

    r2 = client.get("/api/v2/search", params={"q": "风险"})
    ids2 = {x["id"] for x in r2.json()["data"]["records"]}
    assert seed_data["t1"] in ids2 and seed_data["r1"] in ids2

    r1 = client.get("/api/v2/search", params={"q": "险"})
    assert r1.status_code == 200 and seed_data["t1"] in {x["id"] for x in r1.json()["data"]["records"]}

    data = client.get("/api/v2/search", params={"q": "模块"}).json()["data"]
    assert any(m["key"] == f"module:{seed_data['m1']}" for m in data["modules"])
    stages_data = client.get("/api/v2/search", params={"q": "开发实施"}).json()["data"]
    assert any(s["kind"] == "stage" for s in stages_data["stages"])
    empty = client.get("/api/v2/search", params={"q": "   "}).json()["data"]
    assert empty == {"records": [], "modules": [], "stages": [], "requirements": []}


def test_dashboard_summary_consistency(seed_data):
    client = seed_data["client"]
    # Produce an audit row through a real workspace command.
    client.patch(
        f"/api/v2/modules/{seed_data['m1']}",
        json={"note": "仪表盘测试"},
        headers={**seed_data["h"], "If-Match": f'rev-{client.get("/api/v2/bootstrap").json()["revision"]}'},
    )
    r = client.get("/api/v2/dashboard-summary")
    assert r.status_code == 200
    d = r.json()["data"]
    assert set(d) == {"health", "stage_status", "risk_status", "owner_load", "due_trend", "recent_audit"}
    assert d["health"]["task_count"] == 4
    assert d["health"]["overdue_count"] >= 1
    assert d["health"]["open_risk_count"] == 1
    assert sum(x["count"] for x in d["risk_status"]) == 1
    assert len(d["owner_load"]) <= 10 and d["owner_load"][0]["count"] >= d["owner_load"][-1]["count"]
    assert len(d["due_trend"]) == 14
    today = date.today()
    assert [x["date"] for x in d["due_trend"]] == [(today + timedelta(days=i)).isoformat() for i in range(14)]
    assert len(d["recent_audit"]) >= 1 and d["recent_audit"][0]["command_type"] == "update_module"
    alias = client.get("/api/v2/views/dashboard-summary")
    assert alias.status_code == 200 and alias.json()["data"] == d

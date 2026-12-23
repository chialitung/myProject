from __future__ import annotations

import json
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO

from app.platform.sandbox import RUNTIME_DIR

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xlsx_sheets(content: bytes) -> dict[str, tuple[int, int]]:
    """Return sheet_name -> (data_row_count, formula_count) from an xlsx zip."""
    out = {}
    with zipfile.ZipFile(BytesIO(content)) as zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        for sheet in wb.find(f"{NS}sheets"):
            name = sheet.attrib["name"]
            target = rel_map[sheet.attrib[f"{RNS}id"]]
            if target.startswith("/"):
                path = target.lstrip("/")
            else:
                path = "xl/" + target if not target.startswith("xl/") else target
            root = ET.fromstring(zf.read(path))
            rows = list(root.iter(f"{NS}row"))
            formulas = list(root.iter(f"{NS}f"))
            out[name] = (max(0, len(rows) - 1), len(formulas))
        strings = zf.read("xl/sharedStrings.xml").decode("utf-8") if "xl/sharedStrings.xml" in zf.namelist() else ""
        out["__strings__"] = strings  # type: ignore[assignment]
    return out


def test_saved_views_crud_defaults_limits_and_concurrency(client, csrf_headers):
    r0 = client.get("/api/v2/views")
    assert r0.status_code == 200 and r0.json()["data"] == []

    r_no_key = client.post("/api/v2/views", json={"name": "我的表格", "view_kind": "table", "config": {"cols": ["id"]}}, headers=csrf_headers)
    assert r_no_key.status_code == 422

    h = {**csrf_headers, "Idempotency-Key": "view-create-1"}
    body = {"name": "我的表格", "view_kind": "table", "config": {"cols": ["id", "title"]}, "is_default": True}
    r1 = client.post("/api/v2/views", json=body, headers=h)
    assert r1.status_code == 201
    v1 = r1.json()["data"]
    assert len(v1["id"]) == 32 and v1["config"] == {"cols": ["id", "title"]}

    replay = client.post("/api/v2/views", json=body, headers=h)
    assert replay.status_code == 201 and replay.json() == r1.json()
    conflict = client.post("/api/v2/views", json={**body, "name": "改"}, headers=h)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_key_reused"

    bad_kind = client.post("/api/v2/views", json={"name": "x", "view_kind": "pivot", "config": {}}, headers={**csrf_headers, "Idempotency-Key": "vk-bad"})
    assert bad_kind.status_code == 422
    big_cfg = {"blob": "x" * (65 * 1024)}
    too_big = client.post("/api/v2/views", json={"name": "大", "view_kind": "table", "config": big_cfg}, headers={**csrf_headers, "Idempotency-Key": "vk-big"})
    assert too_big.status_code == 422

    # Default uniqueness within view_kind.
    v2_body = {"name": "默认2", "view_kind": "table", "config": {}, "is_default": True}
    r2 = client.post("/api/v2/views", json=v2_body, headers={**csrf_headers, "Idempotency-Key": "vk-def2"})
    v2 = r2.json()["data"]
    views = {v["id"]: v for v in client.get("/api/v2/views", params={"view_kind": "table"}).json()["data"]}
    assert views[v1["id"]]["is_default"] == 0 and views[v2["id"]]["is_default"] == 1
    assert client.get("/api/v2/views", params={"view_kind": "kanban"}).json()["data"] == []

    # PATCH requires If-Match.
    rev = r2.json()["revision"]
    r428 = client.patch(f"/api/v2/views/{v1['id']}", json={"name": "新名"}, headers=csrf_headers)
    assert r428.status_code == 428
    rp = client.patch(f"/api/v2/views/{v1['id']}", json={"name": "新名", "config": {"frozen": 1}}, headers={**csrf_headers, "If-Match": f"rev-{rev}"})
    assert rp.status_code == 200 and rp.json()["data"]["name"] == "新名" and rp.json()["data"]["config"] == {"frozen": 1}
    rev = rp.json()["revision"]

    d = client.post(f"/api/v2/views/{v2['id']}/delete", headers={**csrf_headers, "If-Match": f"rev-{rev}"})
    assert d.status_code == 200 and d.json()["revision"] == rev + 1
    gone = client.patch(f"/api/v2/views/{v2['id']}", json={"name": "x"}, headers={**csrf_headers, "If-Match": f"rev-{rev + 1}"})
    assert gone.status_code == 404


def test_json_and_xlsx_exports_roundtrip_and_sandbox(client, csrf_headers, app):
    from datetime import UTC, datetime
    from app.platform.db import engine

    h = csrf_headers
    m1 = client.post("/api/v2/modules", json={"name": "正式模块"}, headers={**h, "Idempotency-Key": "em1"}).json()["data"]
    m2 = client.post("/api/v2/modules", json={"name": "封存模块", "archived": True}, headers={**h, "Idempotency-Key": "em2"}).json()["data"]
    s1 = client.post(
        "/api/v2/stages",
        json={"module_id": m1["id"], "stage_key": "dev", "plan_start": "2026-12-01", "plan_end": "2026-12-30"},
        headers={**h, "Idempotency-Key": "es1"},
    ).json()["data"]
    s2 = client.post(
        "/api/v2/stages",
        json={"module_id": m2["id"], "stage_key": "st", "plan_start": "2026-12-01", "plan_end": "2026-12-30", "archived": True},
        headers={**h, "Idempotency-Key": "es2"},
    ).json()["data"]

    conn = engine.connect(app.state.db_path)
    now = datetime.now(UTC).isoformat()
    for uid, kind, title, st in ((101, "task", "=SUM(A1:A9)公式测试", s1), (102, "risk", "导出风险", s2), (103, "agenda", "导出事项", s1)):
        status = {"task": "todo", "risk": "open", "agenda": "open"}[kind]
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (uid, kind, title, status, st["module_id"], st["id"], now, now),
        )
    conn.execute("INSERT INTO task_details (record_id, detail, result) VALUES (101, '任务详情', '')")
    conn.execute("INSERT INTO risk_details (record_id, description) VALUES (102, '风险描述')")
    conn.execute("INSERT INTO agenda_details (record_id, agenda_type, detail) VALUES (103, 'report', '事项详情')")
    conn.execute("INSERT INTO progress_entries (record_id, id, entry_date, body) VALUES (101, 'p1', '2026-12-05', '完成一半')")
    conn.execute(
        "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, progress_key, created_at) VALUES ('task', 101, 'risk', 102, 'related', '', ?)",
        (now,),
    )
    conn.execute("UPDATE id_alloc SET next_id = 200 WHERE kind = 'record'")
    conn.close()

    client.post("/api/v2/stakeholders", json={"name": "联系人A"}, headers={**h, "Idempotency-Key": "stkh-exp"})
    item = {
        "id": "EXP_REQ", "title": "导出需求", "requester": "张三", "proposed_at": "2026-12-01",
        "description": "导出描述", "status": "review", "version": "", "reason": "", "module_id": m1["id"],
    }
    rev = client.get("/api/v2/requirements").json()["revision"]
    client.post("/api/v2/requirements/save", json={"item": item, "links": [], "create": True}, headers={**h, "If-Match": f"rev-{rev}"})

    rj = client.post("/api/v2/exports/json", headers=h)
    assert rj.status_code == 200, rj.text
    jinfo = rj.json()["data"]
    assert jinfo["size"] > 100 and jinfo["download_url"] == f"/api/v2/exports/download/{jinfo['file_name']}"
    jfile = RUNTIME_DIR / "exports" / jinfo["file_name"]
    assert jfile.is_file() and str(jfile.resolve()).startswith(str(RUNTIME_DIR.resolve()))
    dl_json = client.get(jinfo["download_url"])
    assert dl_json.status_code == 200
    snap = dl_json.json()
    assert len(snap["modules"]) == 2 and len(snap["stages"]) == 2
    assert len(snap["tasks"]) == 1 and len(snap["risks"]) == 1 and len(snap["agenda"]) == 1
    assert snap["tasks"][0]["progress"] == [{"id": "p1", "date": "2026-12-05", "body": "完成一半"}]
    assert len(snap["record_links"]) == 1 and snap["record_links"][0]["from"] == "task:101"
    assert snap["requirement_pool"]["items"][0]["id"] == "EXP_REQ"
    assert snap == json.loads(jfile.read_text(encoding="utf-8"))

    rx = client.post("/api/v2/exports/xlsx", headers=h)
    assert rx.status_code == 200
    xinfo = rx.json()["data"]
    assert (RUNTIME_DIR / "exports" / xinfo["file_name"]).is_file()
    dl_x = client.get(xinfo["download_url"])
    assert dl_x.status_code == 200 and len(dl_x.content) == xinfo["size"]
    assert dl_x.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument")
    sheets = _xlsx_sheets(dl_x.content)
    assert sheets["模块"][0] == 2 and sheets["阶段"][0] == 2
    assert sheets["工作项"][0] == 1 and sheets["风险"][0] == 1 and sheets["事项"][0] == 1
    assert sheets["需求"][0] == 1 and sheets["需求关系"][0] == 0
    assert sheets["记录关系"][0] == 1
    assert all(sheets[k][1] == 0 for k in ("工作项", "模块"))  # formula strings written as text
    assert "（已归档）" in sheets["__strings__"]

    # Unsafe download filenames rejected without exposing files.
    assert client.get("/api/v2/exports/download/evil..json").status_code in (400, 404)
    assert client.get("/api/v2/exports/download/bad$name.json").status_code == 400
    assert client.get("/api/v2/exports/download/missing-export.json").status_code == 404

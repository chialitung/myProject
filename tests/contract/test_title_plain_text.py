from __future__ import annotations

import pytest

from app.platform.db import engine


def _seed_env(db_path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '标题模块')")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name) VALUES (11, 1, 'dev', '开发')"
        )
    finally:
        conn.close()


def _raw_one(db_path, sql, params=()):
    conn = engine.connect(db_path, readonly=True)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize(
    "kind,extra,body_field",
    [
        ("task", {"detail": "正文 **加粗** 保留"}, "detail"),
        ("risk", {"desc": "描述 **加粗** 保留"}, "desc"),
        ("agenda", {"agenda_type": "report", "detail": "详情 **加粗** 保留"}, "detail"),
    ],
)
def test_records_create_update_and_read_plain_title(
    kind, extra, body_field, client, csrf_headers, db_path
):
    _seed_env(db_path)
    data = {"title": "**标题**\n- 第二行", "stage_id": 11, "module_id": 1, **extra}
    if kind == "task":
        data.update(owner="张三", due_date="2027-01-01")

    r = client.post(
        "/api/v2/records",
        json={"kind": kind, "data": data},
        headers={**csrf_headers, "Idempotency-Key": f"plain-create-{kind}"},
    )
    assert r.status_code == 201, r.text
    item = r.json()["data"]
    rev = r.json()["revision"]
    rid = item["id"]
    assert item["title"] == "标题 第二行"
    assert item[body_field] == extra[body_field]

    assert _raw_one(db_path, "SELECT title FROM records WHERE id = ?", (rid,)) == "标题 第二行"
    assert _raw_one(db_path, "SELECT title FROM record_fts WHERE rowid = ?", (rid,)) == "标题 第二行"

    u = client.patch(
        f"/api/v2/records/{kind}/{rid}",
        json={"changes": {"title": "# **新标题**\n> 第三行"}},
        headers={**csrf_headers, "If-Match": f'"rev-{rev}"'},
    )
    assert u.status_code == 200, u.text
    assert u.json()["data"]["item"]["title"] == "新标题 第三行"
    assert _raw_one(db_path, "SELECT title FROM records WHERE id = ?", (rid,)) == "新标题 第三行"
    assert _raw_one(db_path, "SELECT title FROM record_fts WHERE rowid = ?", (rid,)) == "新标题 第三行"

    lst = client.get("/api/v2/records", params={"kind": kind, "limit": 50}).json()["data"]["items"]
    assert next(x for x in lst if x["id"] == rid)["title"] == "新标题 第三行"
    det = client.get(f"/api/v2/records/{kind}/{rid}").json()["data"]
    assert det["title"] == "新标题 第三行"
    assert det[body_field] == extra[body_field]

    for bad in ("**", "##"):
        bad_c = client.post(
            "/api/v2/records",
            json={"kind": kind, "data": {**data, "title": bad}},
            headers={**csrf_headers, "Idempotency-Key": f"plain-bad-{kind}-{len(bad)}"},
        )
        assert bad_c.status_code == 422, bad_c.text
        assert bad_c.json()["error"]["details"]["field"] == "title"


def _req_body(rid: str, **kw) -> dict:
    d = {
        "id": rid,
        "title": "普通标题",
        "requester": "李工",
        "proposed_at": "2026-12-20",
        "description": "需求 **描述** 保留",
        "status": "review",
        "version": "",
        "reason": "",
        "module_id": 1,
    }
    d.update(kw)
    return d


def test_requirements_create_update_and_legacy_read_plain_title(client, csrf_headers, db_path):
    _seed_env(db_path)
    rev = client.get("/api/v2/requirements").json()["revision"]
    item = _req_body("R-PLAIN", title="**需求标题**\n1. 第二行")
    c = client.post(
        "/api/v2/requirements/save",
        json={"item": item, "links": [], "create": True},
        headers={**csrf_headers, "If-Match": f'"rev-{rev}"'},
    )
    assert c.status_code == 200, c.text
    saved = c.json()["data"]["item"]
    assert saved["title"] == "需求标题 第二行"
    assert saved["description"] == "需求 **描述** 保留"
    assert _raw_one(db_path, "SELECT title FROM requirements WHERE id = ?", ("R-PLAIN",)) == "需求标题 第二行"

    rev = c.json()["revision"]
    upd = _req_body("R-PLAIN", title="~~旧~~ **新标题** [链接](https://example.com)")
    u = client.post(
        "/api/v2/requirements/save",
        json={"item": upd, "links": [], "create": False},
        headers={**csrf_headers, "If-Match": f'"rev-{rev}"'},
    )
    assert u.status_code == 200, u.text
    assert u.json()["data"]["item"]["title"] == "旧 新标题 链接"
    assert _raw_one(db_path, "SELECT title FROM requirements WHERE id = ?", ("R-PLAIN",)) == "旧 新标题 链接"

    rev = u.json()["revision"]
    bad = client.post(
        "/api/v2/requirements/save",
        json={"item": _req_body("R-BAD", title="##"), "links": [], "create": True},
        headers={**csrf_headers, "If-Match": f'"rev-{rev}"'},
    )
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "title"

    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, created_at, updated_at) "
            "VALUES (501, 'task', '**存量** [链接](https://example.com)', 'todo', 1, 11, '2026-12-01', '2026-12-01')"
        )
        conn.execute("INSERT INTO task_details (record_id, detail) VALUES (501, '**正文**')")
        conn.execute(
            "INSERT INTO requirements (id, module_id, title, requester, proposed_at, description, status, updated_at) "
            "VALUES ('LEG-1', 1, '**旧需求**\n- 补充', '李工', '2026-12-01', 'd', 'review', '2026-12-01')"
        )
    finally:
        conn.close()

    assert client.get("/api/v2/records/task/501").json()["data"]["title"] == "存量 链接"
    assert client.get("/api/v2/requirements/LEG-1").json()["data"]["title"] == "旧需求 补充"
    lst = client.get("/api/v2/requirements").json()["data"]["items"]
    assert next(x for x in lst if x["id"] == "LEG-1")["title"] == "旧需求 补充"
    home = client.get("/api/v2/home-board").json()["data"]
    assert next(t for t in home["tasks"] if t["id"] == 501)["title"] == "存量 链接"
    graph = client.get("/api/v2/graph").json()["data"]
    node = next(n for n in graph["nodes"] if n["id"] == 501)
    assert node["title"] == node["label"] == "存量 链接"


def test_import_cleans_record_and_requirement_titles(client, csrf_headers, db_path):
    snap = {
        "version": 2,
        "project": {"id": 1, "name": "标题导入项目"},
        "modules": [{"id": 1, "name": "导入模块", "orderNo": 1}],
        "stages": [
            {
                "id": 1, "moduleId": 1, "stageKey": "dev", "name": "开发",
                "status": "in_progress", "planStart": "2026-12-01", "planEnd": "2026-12-20",
            }
        ],
        "tasks": [
            {
                "id": 1, "moduleId": 1, "stageId": 1,
                "title": "**导入任务**\n- 次行", "status": "todo",
                "owner": "甲", "detail": "正文 **保留**", "dueDate": "2026-12-15", "orderNo": 1,
            }
        ],
        "risks": [],
        "agenda": [],
        "recordLinks": [],
        "requirementPool": {
            "items": [
                {
                    "id": "IR-1", "moduleId": 1, "title": "**导入需求**\n> 副题",
                    "requester": "李工", "proposedAt": "2026-12-20",
                    "description": "**描述** Markdown 保留", "status": "review",
                    "version": "", "reason": "",
                }
            ],
            "links": [],
        },
    }
    prev = client.post(
        "/api/v2/import/preview",
        json={"json_data": snap, "mode": "merge"},
        headers={**csrf_headers, "Idempotency-Key": "plain-import-preview"},
    )
    assert prev.status_code == 200, prev.text

    rev = client.get("/api/v2/session").json()["revision"]
    applied = client.post(
        "/api/v2/import/apply",
        json={"json_data": snap, "mode": "merge", "confirm_replace": False},
        headers={
            **csrf_headers,
            "If-Match": f'"rev-{rev}"',
            "Idempotency-Key": "plain-import-apply",
        },
    )
    assert applied.status_code == 200, applied.text

    conn = engine.connect(db_path, readonly=True)
    try:
        titles = [r[0] for r in conn.execute("SELECT title FROM records")]
        req_titles = [r[0] for r in conn.execute("SELECT title FROM requirements")]
        desc = conn.execute("SELECT description FROM requirements WHERE id = 'IR-1'").fetchone()[0]
        fts_title = conn.execute("SELECT title FROM record_fts WHERE title = '导入任务 次行'").fetchone()
    finally:
        conn.close()
    assert "导入任务 次行" in titles
    assert "导入需求 副题" in req_titles
    assert fts_title is not None
    assert desc == "**描述** Markdown 保留"

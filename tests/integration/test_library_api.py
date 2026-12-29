from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.errors import register_exception_handlers
from app.api.library import router as library_router
from app.bootstrap.context import AppContext
from app.modules.library import file_ops
from app.platform.db import engine
from app.platform.db.migrate import migrate


@pytest.fixture
def test_db(tmp_path) -> Path:
    p = tmp_path / "db" / "board.sqlite3"
    migrate(p)
    return p


@pytest.fixture
def client(test_db: Path):
    app = FastAPI()
    app.include_router(library_router)
    register_exception_handlers(app)
    ctx = AppContext(test_db)
    app.state.ctx = ctx
    with TestClient(app) as c:
        yield c
    ctx.close_services()


def _mkfile(base: Path, name: str, content: bytes = b"api body") -> str:
    p = base / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return str(p)


def _data(resp, status: int = 200):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert "data" in body and isinstance(body["revision"], int)
    return body["data"]


def test_material_and_version_endpoints(client, tmp_path):
    f1 = _mkfile(tmp_path, "方案V1.docx", b"v1")
    f2 = _mkfile(tmp_path, "方案V2.docx", b"v2")
    detail = _data(
        client.post(
            "/api/v2/library/materials",
            json={"title": "系统方案", "kind": "deliverable", "note": "说明", "file_paths": [f1, f2]},
        ),
        201,
    )
    mid = detail["id"]
    expected_keys = {
        "id", "title", "category_id", "category_name", "kind", "note", "qa_enabled",
        "version_policy", "created_at", "updated_at", "version_count", "final_version",
        "latest_version", "tags", "versions", "biz_links", "relations_out", "relations_in",
    }
    assert expected_keys.issubset(detail.keys())
    assert detail["version_count"] == 2
    assert detail["final_version"] is None
    v1, v2 = detail["versions"]
    full_keys = {
        "material_id", "sha256", "note", "tags", "created_at", "updated_at",
        "index_status", "index_error", "chunk_count",
    }
    assert full_keys.issubset(v1.keys())

    got = _data(client.get(f"/api/v2/library/materials/{mid}"))
    assert got["id"] == mid
    assert client.get("/api/v2/library/materials/999999").status_code == 404
    assert client.post("/api/v2/library/materials", json={"title": "  "}).status_code == 422
    assert client.post("/api/v2/library/materials", json={"title": "x", "kind": "bad"}).status_code == 422

    updated = _data(client.put(f"/api/v2/library/materials/{mid}", json={"note": "新说明", "qa_enabled": True}))
    assert updated["note"] == "新说明" and updated["qa_enabled"] is True

    v3 = _data(
        client.post(
            f"/api/v2/library/materials/{mid}/versions",
            json={"file_path": _mkfile(tmp_path, "方案V3.docx", b"v3"), "tags": ["评审", " 评审 "], "is_final": True},
        ),
        201,
    )
    assert len(v3["versions"]) == 3
    v3_row = next(v for v in v3["versions"] if v["tags"] == ["评审"])
    assert v3_row["is_final"] is True
    assert v3["final_version"]["id"] == v3_row["id"]

    v3_mod = _data(
        client.put(
            f"/api/v2/library/versions/{v3_row['id']}",
            json={"version_seq": 1, "tags": ["定稿"], "note": "第三版"},
        )
    )
    assert v3_mod["versions"][0]["id"] == v3_row["id"]
    assert v3_mod["versions"][0]["tags"] == ["定稿"]

    after_del = _data(client.delete(f"/api/v2/library/versions/{v1['id']}"))
    assert len(after_del["versions"]) == 2
    assert client.delete("/api/v2/library/versions/999999").status_code == 404

    listing = _data(client.get("/api/v2/library/materials", params={"q": "方案", "tag": "定稿"}))
    assert listing["total"] == 1 and listing["items"][0]["tags"]
    assert _data(client.get("/api/v2/library/materials", params={"qa_enabled": True}))["total"] == 1
    assert _data(client.get("/api/v2/library/materials", params={"kind": "rule"}))["total"] == 0

    assert _data(client.delete(f"/api/v2/library/materials/{mid}")) == {"id": mid, "deleted": True}
    assert client.get(f"/api/v2/library/materials/{mid}").status_code == 404


def test_scan_categories_roots_browse_links_relations_and_reveal(client, test_db: Path, tmp_path: Path, monkeypatch):
    scan_dir = tmp_path / "scan_me"
    _mkfile(scan_dir, "a.txt", b"a")
    _mkfile(scan_dir, "b.pdf", b"b")
    _mkfile(scan_dir, "~$tmp.pdf", b"t")

    cat = _data(client.post("/api/v2/library/categories", json={"name": "设计文档", "sort_order": 2}), 201)
    assert cat["material_count"] == 0
    cat = _data(client.put(f"/api/v2/library/categories/{cat['id']}", json={"name": "UI 设计"}))
    assert cat["name"] == "UI 设计"
    cats = _data(client.get("/api/v2/library/categories"))["items"]
    assert any(c["id"] == cat["id"] for c in cats)

    m = _data(
        client.post(
            "/api/v2/library/materials",
            json={"title": "扫描对象", "category_id": cat["id"], "qa_enabled": True},
        ),
        201,
    )
    mid = m["id"]
    scanned = _data(client.post(f"/api/v2/library/materials/{mid}/scan", json={"folder_path": str(scan_dir)}))
    assert len(scanned["added_version_ids"]) == 2
    assert scanned["skipped_count"] == 0
    assert scanned["material"]["version_count"] == 2

    by_cat = _data(client.get("/api/v2/library/materials", params={"category_id": cat["id"]}))
    assert by_cat["total"] == 1 and by_cat["items"][0]["category_name"] == "UI 设计"
    assert _data(client.delete(f"/api/v2/library/categories/{cat['id']}"))["deleted"] is True

    with engine.connection(test_db) as conn:
        conn.execute("INSERT INTO modules (id, name) VALUES (501, '前端模块')")
    linked = _data(
        client.post(f"/api/v2/library/materials/{mid}/links", json={"target_kind": "module", "target_id": 501}),
        201,
    )
    assert linked["biz_links"][0]["target_label"] == "前端模块"
    assert _data(client.get("/api/v2/library/materials", params={"module_id": 501}))["total"] == 1
    lid = linked["biz_links"][0]["id"]
    assert _data(client.delete(f"/api/v2/library/links/{lid}")) == {"id": lid, "deleted": True}

    m2 = _data(client.post("/api/v2/library/materials", json={"title": "被关联资料"}), 201)
    rel = _data(
        client.post(f"/api/v2/library/materials/{mid}/relations", json={"dst_material_id": m2["id"], "rel_type": "related"}),
        201,
    )
    assert rel["relations_out"][0]["dst_material_id"] == m2["id"]
    assert client.post(f"/api/v2/library/materials/{mid}/relations", json={"dst_material_id": mid}).status_code == 422
    rid = rel["relations_out"][0]["id"]
    assert _data(client.delete(f"/api/v2/library/relations/{rid}")) == {"id": rid, "deleted": True}

    root = _data(client.post("/api/v2/library/roots", json={"path": str(tmp_path), "label": "工作目录"}), 201)
    roots = _data(client.get("/api/v2/library/roots"))["items"]
    assert root["id"] in [r["id"] for r in roots]
    browsed = _data(client.get("/api/v2/library/browse", params={"path": str(scan_dir), "ext": ".pdf"}))
    assert {f["name"] for f in browsed["files"]} == {"b.pdf", "~$tmp.pdf"}
    assert _data(client.delete(f"/api/v2/library/roots/{root['id']}")) == {"id": root["id"], "deleted": True}

    launched: list[list[str]] = []
    monkeypatch.setattr(file_ops, "default_runner", lambda cmd: launched.append(cmd))
    vid = scanned["material"]["versions"][0]["id"]
    r_reveal = _data(client.post(f"/api/v2/library/versions/{vid}/reveal", json={"action": "reveal"}))
    assert r_reveal == {"ok": True, "action": "reveal", "path": scanned["material"]["versions"][0]["file_path"]}
    r_open = _data(client.post(f"/api/v2/library/versions/{vid}/reveal", json={"action": "open"}))
    assert r_open["action"] == "open" and r_open["ok"] is True
    assert len(launched) == 2

    outside = _mkfile(tmp_path / "outside_forbid", "x.txt", b"x")
    monkeypatch.setattr("app.modules.library.service.get_version_file_path", lambda _db, _vid: outside)
    resp = client.post(f"/api/v2/library/versions/{vid}/reveal", json={})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "path_forbidden"

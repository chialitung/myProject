from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app.errors import AppError
from app.modules.knowledge.service import vectors_db_path
from app.modules.library import file_ops, service
from app.platform.db import engine


def _mkfile(base: Path, name: str, content: bytes = b"hello library") -> str:
    p = base / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return str(p)


def _seed_biz_rows(db_path: Path) -> None:
    now = service.utc_now()
    with engine.connection(db_path) as conn:
        conn.execute("INSERT INTO modules (id, name, created_at, updated_at) VALUES (101, '模块A', ?, ?)", (now, now))
        conn.execute("INSERT INTO modules (id, name, created_at, updated_at) VALUES (102, '模块B', ?, ?)", (now, now))
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name, created_at, updated_at) "
            "VALUES (201, 101, 'dev', '开发阶段', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, stage_id, created_at, updated_at) "
            "VALUES (301, 'task', '任务甲', 'todo', 101, 201, ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO records (id, kind, title, status, module_id, created_at, updated_at) "
            "VALUES (302, 'risk', '风险乙', 'open', 102, ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO requirements (id, module_id, title, requester, proposed_at, description, status, updated_at) "
            "VALUES ('req-1', 101, '需求一', '张三', '2026-01-01', '描述', 'review', ?)",
            (now,),
        )


def test_version_defaults_seq_sha_tags_and_single_final(db_path: Path, tmp_path: Path):
    f1 = _mkfile(tmp_path, "a.docx", b"content-a")
    m = service.create_material(db_path, "原型资料", kind="prototype", file_paths=[f1])
    assert m["version_count"] == 1
    v1 = m["versions"][0]
    assert v1["version_seq"] == 1
    assert v1["version_label"] == "V1"
    assert v1["is_final"] is True
    assert v1["sha256"] == hashlib.sha256(b"content-a").hexdigest()
    assert v1["byte_size"] == 9
    assert v1["index_status"] == "not_indexed"
    assert v1["chunk_count"] == 0
    assert m["final_version"]["id"] == v1["id"]
    assert m["latest_version"]["id"] == v1["id"]

    f2 = _mkfile(tmp_path, "b.docx", b"content-b")
    m = service.add_version(db_path, m["id"], f2, tags=[" 核心 ", "评审", "核心", " "])
    assert [v["version_seq"] for v in m["versions"]] == [1, 2]
    v2 = m["versions"][1]
    assert v2["is_final"] is False
    assert v2["tags"] == ["核心", "评审"]
    assert m["tags"] == ["核心", "评审"]
    assert m["final_version"]["id"] == v1["id"]
    assert m["latest_version"]["id"] == v2["id"]


def test_create_multi_versions_no_auto_final(db_path: Path, tmp_path: Path):
    f1 = _mkfile(tmp_path, "v1.txt", b"1")
    f2 = _mkfile(tmp_path, "v2.txt", b"2")
    m = service.create_material(db_path, "多版本", file_paths=[f1, f2])
    assert len(m["versions"]) == 2
    assert all(v["is_final"] is False for v in m["versions"])
    assert m["final_version"] is None

    m = service.update_version(db_path, m["versions"][1]["id"], {"is_final": True})
    assert m["final_version"]["id"] == m["versions"][1]["id"]
    m = service.update_version(db_path, m["versions"][0]["id"], {"is_final": True})
    assert [v["is_final"] for v in m["versions"]] == [True, False]
    m = service.update_version(db_path, m["versions"][0]["id"], {"is_final": False})
    assert m["final_version"] is None


def test_version_seq_explicit_shift_and_update_unique(db_path: Path, tmp_path: Path):
    f1 = _mkfile(tmp_path, "a.txt", b"a")
    f2 = _mkfile(tmp_path, "b.txt", b"b")
    m = service.create_material(db_path, "序号测试")
    m = service.add_version(db_path, m["id"], f1, version_seq=5)
    assert m["versions"][0]["version_seq"] == 5
    m = service.add_version(db_path, m["id"], f2, version_seq=5)
    seqs = [v["version_seq"] for v in m["versions"]]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    target_id = next(v["id"] for v in m["versions"] if v["file_path"].endswith("b.txt"))
    m = service.update_version(db_path, target_id, {"version_seq": 1})
    seqs = [v["version_seq"] for v in m["versions"]]
    assert seqs[0] == 1 and len(set(seqs)) == len(seqs)
    with pytest.raises(AppError):
        service.update_version(db_path, target_id, {"version_seq": 0})


def test_file_validation_and_version_date_from_mtime(db_path: Path, tmp_path: Path):
    with pytest.raises(AppError) as exc:
        service.add_version(db_path, 999999, str(tmp_path / "missing.txt"))
    assert exc.value.http_status in (404, 422)

    m = service.create_material(db_path, "文件校验")
    with pytest.raises(AppError) as exc2:
        service.add_version(db_path, m["id"], str(tmp_path / "missing.txt"))
    assert exc2.value.code == "file_missing"
    with pytest.raises(AppError) as exc3:
        service.add_version(db_path, m["id"], str(tmp_path))
    assert exc3.value.http_status == 422

    f = _mkfile(tmp_path, "dated.md", b"# hi")
    ts = datetime(2026, 3, 5, 12, 30).timestamp()
    os.utime(f, (ts, ts))
    m = service.add_version(db_path, m["id"], f, version_date=None)
    assert m["versions"][0]["version_date"] == datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def test_biz_links_labels_idempotency_and_scope_filters(db_path: Path, tmp_path: Path):
    _seed_biz_rows(db_path)
    f1 = _mkfile(tmp_path, "m1.pdf")
    m1 = service.create_material(db_path, "资料一", file_paths=[f1])
    m2 = service.create_material(db_path, "资料二")
    m3 = service.create_material(db_path, "资料三", qa_enabled=True)

    m1 = service.add_link(db_path, m1["id"], "module", 101)
    assert m1["biz_links"][0]["target_label"] == "模块A"
    assert m1["biz_links"][0]["target_id"] == "101"
    m1 = service.add_link(db_path, m1["id"], "module", 101)
    assert len(m1["biz_links"]) == 1

    vid = m1["versions"][0]["id"]
    m1 = service.add_link(db_path, m1["id"], "task", "301", version_mode="pinned", pinned_version_id=vid)
    task_link = next(lk for lk in m1["biz_links"] if lk["target_kind"] == "task")
    assert task_link["target_label"] == "任务甲"
    assert task_link["pinned_version_id"] == vid

    m2 = service.add_link(db_path, m2["id"], "risk", 302)
    assert m2["biz_links"][0]["target_label"] == "风险乙"
    m3 = service.add_link(db_path, m3["id"], "requirement", "req-1")
    assert m3["biz_links"][0]["target_label"] == "需求一"
    m3 = service.add_link(db_path, m3["id"], "stage", 201)
    assert m3["biz_links"][-1]["target_label"] == "开发阶段"

    with pytest.raises(AppError) as exc:
        service.add_link(db_path, m2["id"], "task", 301, version_mode="pinned", pinned_version_id=vid)
    assert exc.value.http_status == 422
    with pytest.raises(AppError):
        service.add_link(db_path, m2["id"], "task", 301, version_mode="pinned")
    with pytest.raises(AppError):
        service.add_link(db_path, m2["id"], "bad_kind", 1)

    assert {x["id"] for x in service.list_materials(db_path, module_id=101)["items"]} == {m1["id"], m3["id"]}
    assert {x["id"] for x in service.list_materials(db_path, module_id=102)["items"]} == {m2["id"]}
    assert {x["id"] for x in service.list_materials(db_path, stage_id=201)["items"]} == {m1["id"], m3["id"]}
    assert {x["id"] for x in service.list_materials(db_path, qa_enabled=True)["items"]} == {m3["id"]}


def test_material_relations_and_list_filters(db_path: Path, tmp_path: Path):
    f1 = _mkfile(tmp_path, "report.pdf")
    m1 = service.create_material(db_path, "需求规格说明书", file_paths=[f1])
    m2 = service.create_material(db_path, "架构设计")

    m1 = service.add_relation(db_path, m1["id"], m2["id"], "derived_from")
    m1 = service.add_relation(db_path, m1["id"], m2["id"], "derived_from")
    assert len(m1["relations_out"]) == 1
    assert m1["relations_out"][0]["dst_title"] == "架构设计"
    m2_detail = service.get_material(db_path, m2["id"])
    assert m2_detail["relations_in"][0]["src_title"] == "需求规格说明书"

    with pytest.raises(AppError):
        service.add_relation(db_path, m1["id"], m1["id"])
    with pytest.raises(AppError) as exc:
        service.add_relation(db_path, m1["id"], 99999)
    assert exc.value.http_status == 404

    m1v = service.add_version(db_path, m1["id"], _mkfile(tmp_path, "spec_v2.pdf", b"spec"), tags=["终稿"])
    assert {x["id"] for x in service.list_materials(db_path, tag="终稿")["items"]} == {m1["id"]}
    assert service.list_materials(db_path, q="规格说明")["total"] == 1
    assert service.list_materials(db_path, q="spec_v2")["total"] == 1
    assert service.list_materials(db_path, kind="rule")["total"] == 0
    assert m1v["tags"] == ["终稿"]

    rid = m1["relations_out"][0]["id"]
    assert service.delete_relation(db_path, rid) == {"id": rid, "deleted": True}
    with pytest.raises(AppError):
        service.delete_relation(db_path, rid)


def test_categories_roots_and_browse(db_path: Path, tmp_path: Path, monkeypatch):
    root_cat = service.create_category(db_path, "项目文档", sort_order=1)
    sub_cat = service.create_category(db_path, "需求", parent_id=root_cat["id"])
    f1 = _mkfile(tmp_path, "c1.docx")
    m = service.create_material(db_path, "分类资料", category_id=sub_cat["id"], file_paths=[f1])
    cats = {c["name"]: c for c in service.list_categories(db_path)}
    assert cats["需求"]["material_count"] == 1
    sub_cat = service.update_category(db_path, sub_cat["id"], {"name": "需求分析"})
    assert sub_cat["name"] == "需求分析"
    service.delete_category(db_path, sub_cat["id"])
    assert service.get_material(db_path, m["id"])["category_id"] is None
    service.delete_category(db_path, root_cat["id"])
    with pytest.raises(AppError):
        service.update_category(db_path, 99999, {"name": "x"})

    home = str(Path.home())
    roots1 = service.ensure_default_roots(db_path)
    assert home in [r["path"] for r in roots1]
    roots2 = service.ensure_default_roots(db_path)
    assert len(roots1) == len(roots2)

    added = service.add_root(db_path, str(tmp_path), "临时根")
    assert added["path"] == str(tmp_path.resolve())
    assert service.add_root(db_path, str(tmp_path))["id"] == added["id"]
    assert service.delete_root(db_path, added["id"]) == {"id": added["id"], "deleted": True}

    bdir = tmp_path / "browse_root"
    _mkfile(bdir, "a.docx", b"a")
    _mkfile(bdir, "b.txt", b"bb")
    _mkfile(bdir, ".hidden.docx", b"h")
    (bdir / "子目录").mkdir()
    (bdir / ".hdir").mkdir()
    listing = service.browse_dir(str(bdir), ext_filter=".docx,.pdf")
    assert [d["name"] for d in listing["dirs"]] == ["子目录"]
    assert [f["name"] for f in listing["files"]] == ["a.docx"]
    assert listing["files"][0]["ext"] == ".docx"
    assert listing["files"][0]["byte_size"] == 1
    assert listing["truncated"] is False

    (bdir / "d2").mkdir()
    monkeypatch.setattr(service, "BROWSE_LIMIT", 1)
    capped = service.browse_dir(str(bdir))
    assert len(capped["dirs"]) == 1
    assert capped["truncated"] is True


def test_scan_folder_skips_and_dedup(db_path: Path, tmp_path: Path):
    m = service.create_material(db_path, "扫描资料")
    scan_root = tmp_path / "incoming"
    _mkfile(scan_root, "top.md", b"top")
    _mkfile(scan_root, "~$lock.docx", b"lock")
    _mkfile(scan_root, ".hidden.md", b"h")
    _mkfile(scan_root, ".ts/cache.txt", b"cache")
    _mkfile(scan_root, ".TagStudio/db", b"db")
    _mkfile(scan_root, ".hist/old.md", b"old")
    _mkfile(scan_root, "sub/nested.txt", b"nested")

    r1 = service.scan_folder(db_path, m["id"], str(scan_root), recursive=False)
    assert len(r1["added_version_ids"]) == 1
    assert r1["skipped_count"] == 0
    assert r1["material"]["version_count"] == 1

    r2 = service.scan_folder(db_path, m["id"], str(scan_root), recursive=True)
    assert len(r2["added_version_ids"]) == 1
    assert r2["skipped_count"] == 1
    assert r2["material"]["version_count"] == 2

    r3 = service.scan_folder(db_path, m["id"], str(scan_root), recursive=True)
    assert r3["added_version_ids"] == []
    assert r3["skipped_count"] == 2


def test_file_ops_commands_and_path_allowlist(db_path: Path, tmp_path: Path, monkeypatch):
    f = _mkfile(tmp_path, "open me.docx")
    calls: list[list[str]] = []
    runner = calls.append

    monkeypatch.setattr("sys.platform", "darwin")
    file_ops.reveal_path(f, runner=runner)
    file_ops.open_file(f, runner=runner)
    monkeypatch.setattr("sys.platform", "win32")
    file_ops.reveal_path(f, runner=runner)
    file_ops.open_file(f, runner=runner)
    monkeypatch.setattr("sys.platform", "linux")
    file_ops.reveal_path(f, runner=runner)
    file_ops.open_file(f, runner=runner)
    assert calls == [
        ["open", "-R", f],
        ["open", f],
        ["explorer", f"/select,{f}"],
        ["explorer", f],
        ["xdg-open", str(Path(f).parent)],
        ["xdg-open", f],
    ]

    started: list[str] = []
    monkeypatch.setattr(os, "startfile", started.append, raising=False)
    monkeypatch.setattr("sys.platform", "win32")
    file_ops.open_file(f)
    assert started == [f]

    outside = _mkfile(tmp_path / "outside", "secret.txt", b"s")
    root_dir = tmp_path / "allowed_root"
    inside_root = _mkfile(root_dir, "in.txt", b"in")

    m = service.create_material(db_path, "白名单资料", file_paths=[outside])
    service.add_root(db_path, str(root_dir))
    assert file_ops.assert_reveal_allowed(db_path, m["versions"][0]["file_path"]) == Path(outside).resolve()
    assert file_ops.assert_reveal_allowed(db_path, inside_root) == Path(inside_root).resolve()

    other = _mkfile(tmp_path, "other.txt", b"o")
    with pytest.raises(AppError) as exc:
        file_ops.assert_reveal_allowed(db_path, other)
    assert exc.value.http_status == 403 and exc.value.code == "path_forbidden"
    with pytest.raises(AppError) as exc2:
        file_ops.assert_reveal_allowed(db_path, str(tmp_path / "nope.txt"))
    assert exc2.value.http_status == 404 and exc2.value.code == "file_missing"


def test_knowledge_cleanup_vectors_and_outbox(db_path: Path, tmp_path: Path):
    f1 = _mkfile(tmp_path, "k1.md", b"k1")
    f2 = _mkfile(tmp_path, "k2.md", b"k2")
    m = service.create_material(db_path, "知识清理", file_paths=[f1, f2])
    v1, v2 = m["versions"]
    now = service.utc_now()

    with engine.connection(db_path) as conn:
        for vid, doc_id, cid in ((v1["id"], f"kb-file-v{v1['id']}", "chunk-1"), (v2["id"], "custom-doc-v2", "chunk-2")):
            conn.execute(
                "INSERT INTO knowledge_docs (id, title, source_type, source_ref, sha256, byte_size, created_at, "
                "version_id, material_id, index_status, index_error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (doc_id, f"doc{vid}", "file", str(vid), "sha", 10, now, vid, m["id"], "ready", ""),
            )
            conn.execute(
                "INSERT INTO knowledge_chunks (id, doc_id, seq, text, sha256, generation) VALUES (?,?,?,?,?,1)",
                (cid, doc_id, 0, f"text {vid}", "sha"),
            )
            conn.execute("INSERT INTO knowledge_fts (text, chunk_id, generation) VALUES (?,?,1)", (f"text {vid}", cid))
            conn.execute("INSERT INTO knowledge_doc_texts (doc_id, text) VALUES (?,?)", (doc_id, "body"))
            conn.execute(
                "INSERT INTO knowledge_vector_state (chunk_id, content_sha256, updated_at) VALUES (?,?,?)",
                (cid, "sha", now),
            )
        conn.execute("INSERT INTO knowledge_meta (key, value) VALUES ('active_generation', '1') ON CONFLICT(key) DO NOTHING")

    vpath = vectors_db_path(db_path)
    vpath.parent.mkdir(parents=True, exist_ok=True)
    vconn = sqlite3.connect(str(vpath))
    vconn.execute("CREATE TABLE IF NOT EXISTS chunk_vectors (chunk_id TEXT PRIMARY KEY, model TEXT, dim INTEGER, vector BLOB, updated_at TEXT)")
    vconn.executemany("INSERT INTO chunk_vectors (chunk_id, model, dim, vector, updated_at) VALUES (?,?,?,?,?)", [("chunk-1", "m", 1, b"x", now), ("chunk-2", "m", 1, b"y", now)])
    vconn.commit()
    vconn.close()

    m_detail = service.get_material(db_path, m["id"])
    assert m_detail["versions"][0]["index_status"] == "ready"
    assert m_detail["versions"][0]["chunk_count"] == 1

    after_del_v1 = service.delete_version(db_path, v1["id"])
    assert [v["id"] for v in after_del_v1["versions"]] == [v2["id"]]
    with engine.connection(db_path, readonly=True) as conn:
        assert conn.execute("SELECT 1 FROM knowledge_docs WHERE version_id = ?", (v1["id"],)).fetchone() is None
        assert conn.execute("SELECT 1 FROM knowledge_chunks WHERE doc_id LIKE 'kb-file-v%'").fetchone() is None
        assert conn.execute("SELECT 1 FROM knowledge_fts WHERE chunk_id = 'chunk-1'").fetchone() is None
        assert conn.execute("SELECT 1 FROM knowledge_doc_texts WHERE doc_id = ?", (f"kb-file-v{v1['id']}",)).fetchone() is None
        assert conn.execute("SELECT 1 FROM knowledge_vector_state WHERE chunk_id = 'chunk-1'").fetchone() is None
        assert conn.execute("SELECT 1 FROM knowledge_docs WHERE version_id = ?", (v2["id"],)).fetchone() is not None
        ev = conn.execute("SELECT topic, payload_json FROM outbox_events ORDER BY seq DESC LIMIT 1").fetchone()
        assert ev[0] == "library.version.changed"
        payload = json.loads(ev[1])
        assert payload["material_ids"] == [m["id"]]
        assert v1["id"] in payload["version_ids"]

    vconn = sqlite3.connect(str(vpath))
    remaining_v = [r[0] for r in vconn.execute("SELECT chunk_id FROM chunk_vectors").fetchall()]
    vconn.close()
    assert remaining_v == ["chunk-2"]

    assert service.delete_material(db_path, m["id"]) == {"id": m["id"], "deleted": True}
    with pytest.raises(AppError):
        service.get_material(db_path, m["id"])
    with engine.connection(db_path, readonly=True) as conn:
        assert conn.execute("SELECT 1 FROM knowledge_docs WHERE version_id IS NOT NULL").fetchone() is None
        assert conn.execute("SELECT 1 FROM material_version WHERE material_id = ?", (m["id"],)).fetchone() is None
    vconn = sqlite3.connect(str(vpath))
    assert vconn.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0] == 0
    vconn.close()

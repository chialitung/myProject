"""Local file library service: materials, versions, links, categories, roots and folder scan."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.domain_common import field_error, valid_date
from app.errors import AppError
from app.modules.knowledge.service import vectors_db_path
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork

MATERIAL_KINDS = ("prototype", "deliverable", "screenshot", "rule", "other")
VERSION_POLICIES = ("all", "final")
TARGET_KINDS = ("module", "stage", "task", "risk", "agenda", "requirement")
VERSION_MODES = ("latest", "final", "pinned")
REL_TYPES = ("related", "derived_from", "supersedes", "attachment")
SCAN_SKIP_DIRS = {".ts", ".TagStudio", ".hist"}
BROWSE_LIMIT = 500


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _check_bool01(value: Any, field: str) -> int:
    if isinstance(value, bool):
        return int(value)
    if type(value) is int and value in (0, 1):
        return value
    raise field_error(field, "须为布尔值")


def _check_choice(value: Any, choices: tuple[str, ...], field: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise field_error(field, f"仅支持 {', '.join(choices)}")
    return value


def _check_note(value: Any, field: str = "note") -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise field_error(field, "须为文字")
    return value


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise field_error("tags", "tags 须为字符串数组")
    out: list[str] = []
    for item in tags:
        if not isinstance(item, str):
            raise field_error("tags", "tags 须为字符串数组")
        s = item.strip()
        if s and s not in out:
            out.append(s)
    return out


def decode_tags(raw: Any) -> list[str]:
    try:
        val = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(val, list):
        return []
    return [str(x) for x in val if isinstance(x, str)]


def _parse_category_id(conn: sqlite3.Connection, category_id: Any) -> int | None:
    if category_id is None:
        return None
    if type(category_id) is not int or category_id <= 0:
        raise field_error("category_id", "分类 ID 须为正整数")
    row = conn.execute("SELECT id FROM material_category WHERE id = ?", (category_id,)).fetchone()
    if row is None:
        raise field_error("category_id", "分类不存在")
    return category_id


def _resolve_regular_file(file_path: Any) -> dict[str, Any]:
    if not isinstance(file_path, str) or not file_path.strip():
        raise field_error("file_path", "file_path 不能为空")
    try:
        rp = Path(file_path).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        raise AppError("file_missing", f"文件不存在: {file_path}", 404) from None
    if not rp.is_file():
        raise field_error("file_path", "必须是普通文件")
    st = rp.stat()
    digest = hashlib.sha256()
    with open(rp, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return {
        "file_path": str(rp),
        "sha256": digest.hexdigest(),
        "byte_size": int(st.st_size),
        "mtime": float(st.st_mtime),
        "mtime_date": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
    }


def _prepare_insert_seq(conn: sqlite3.Connection, material_id: int, requested: Any) -> int:
    if requested is None:
        row = conn.execute(
            "SELECT COALESCE(MAX(version_seq), 0) + 1 FROM material_version WHERE material_id = ?",
            (material_id,),
        ).fetchone()
        return int(row[0])
    if type(requested) is not int or requested <= 0:
        raise field_error("version_seq", "version_seq 须为正整数")
    conn.execute(
        "UPDATE material_version SET version_seq = version_seq + 1 "
        "WHERE material_id = ? AND version_seq >= ?",
        (material_id, requested),
    )
    return requested


def _shift_for_update_seq(conn: sqlite3.Connection, mid: int, vid: int, old_seq: int, new_seq: Any) -> None:
    if new_seq == old_seq:
        return
    if type(new_seq) is not int or new_seq <= 0:
        raise field_error("version_seq", "version_seq 须为正整数")
    max_row = conn.execute(
        "SELECT COALESCE(MAX(version_seq), 0) FROM material_version WHERE material_id = ?", (mid,)
    ).fetchone()
    temp_seq = int(max_row[0]) + 1000000
    conn.execute("UPDATE material_version SET version_seq = ? WHERE id = ?", (temp_seq, vid))
    if new_seq < old_seq:
        conn.execute(
            "UPDATE material_version SET version_seq = version_seq + 1 "
            "WHERE material_id = ? AND id <> ? AND version_seq >= ? AND version_seq < ?",
            (mid, vid, new_seq, old_seq),
        )
    else:
        conn.execute(
            "UPDATE material_version SET version_seq = version_seq - 1 "
            "WHERE material_id = ? AND id <> ? AND version_seq > ? AND version_seq <= ?",
            (mid, vid, old_seq, new_seq),
        )


def _set_final_tx(conn: sqlite3.Connection, mid: int, vid: int, now: str) -> None:
    conn.execute(
        "UPDATE material_version SET is_final = 0, updated_at = ? WHERE material_id = ? AND id <> ?",
        (now, mid, vid),
    )
    conn.execute(
        "UPDATE material_version SET is_final = 1, updated_at = ? WHERE id = ?",
        (now, vid),
    )


def _insert_version_tx(
    conn: sqlite3.Connection,
    material_id: int,
    meta: dict[str, Any],
    *,
    version_label: Any = None,
    version_seq: Any = None,
    version_date: Any = None,
    tags: Any = None,
    note: Any = None,
    is_final: Any = None,
) -> int:
    if version_label is not None and not isinstance(version_label, str):
        raise field_error("version_label", "version_label 须为文字")
    seq = _prepare_insert_seq(conn, material_id, version_seq)
    label = version_label.strip() if isinstance(version_label, str) and version_label.strip() else f"V{seq}"
    if version_date in (None, ""):
        vdate = meta["mtime_date"]
    else:
        if not valid_date(version_date, allow_empty=False):
            raise field_error("version_date", "version_date 须为 YYYY-MM-DD")
        vdate = str(version_date)
    tags_json = json.dumps(_normalize_tags(tags), ensure_ascii=False)
    note_s = _check_note(note)
    if is_final is not None:
        _check_bool01(is_final, "is_final")
    now = utc_now()
    cur = conn.execute(
        "INSERT INTO material_version "
        "(material_id, version_label, version_seq, version_date, file_path, sha256, byte_size, mtime, "
        "tags_json, note, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            material_id,
            label,
            seq,
            vdate,
            meta["file_path"],
            meta["sha256"],
            meta["byte_size"],
            meta["mtime"],
            tags_json,
            note_s,
            now,
            now,
        ),
    )
    vid = int(cur.lastrowid)
    if is_final is None:
        cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM material_version WHERE material_id = ?", (material_id,)
            ).fetchone()[0]
        )
        final_val = 1 if cnt == 1 else 0
    else:
        final_val = 1 if is_final else 0
    if final_val:
        _set_final_tx(conn, material_id, vid, now)
    return vid


def _emit_changed(uow: UnitOfWork, material_ids: list[int], version_ids: list[int]) -> None:
    mids = sorted({int(m) for m in material_ids})
    vids = sorted({int(v) for v in version_ids})
    payload = json.dumps({"material_ids": mids, "version_ids": vids}, ensure_ascii=False)
    uow.execute(
        "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES (?, ?, ?)",
        ("library.version.changed", payload, utc_now()),
    )


def _material_version_ids(conn: sqlite3.Connection, mid: int) -> list[int]:
    return [int(r[0]) for r in conn.execute("SELECT id FROM material_version WHERE material_id = ?", (mid,)).fetchall()]


def _cleanup_versions_knowledge_tx(conn: sqlite3.Connection, version_ids: list[int]) -> list[str]:
    vids = sorted({int(v) for v in version_ids})
    if not vids:
        return []
    marks = ",".join("?" for _ in vids)
    synth = [f"kb-file-v{v}" for v in vids]
    smarks = ",".join("?" for _ in synth)
    doc_ids = [
        str(r[0])
        for r in conn.execute(
            f"SELECT id FROM knowledge_docs WHERE version_id IN ({marks}) OR id IN ({smarks})",
            (*vids, *synth),
        ).fetchall()
    ]
    chunk_ids: list[str] = []
    for doc_id in doc_ids:
        cids = [
            str(r[0])
            for r in conn.execute("SELECT id FROM knowledge_chunks WHERE doc_id = ?", (doc_id,)).fetchall()
        ]
        for cid in cids:
            for fr in conn.execute("SELECT rowid FROM knowledge_fts WHERE chunk_id = ?", (cid,)).fetchall():
                conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (fr[0],))
            conn.execute("DELETE FROM knowledge_vector_state WHERE chunk_id = ?", (cid,))
        conn.execute("DELETE FROM knowledge_chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM knowledge_doc_texts WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
        chunk_ids.extend(cids)
    return chunk_ids


def _cleanup_vectors_files(db_path: str | Path, chunk_ids: list[str]) -> None:
    if not chunk_ids:
        return
    try:
        vpath = vectors_db_path(db_path)
        if not vpath.is_file():
            return
        vconn = sqlite3.connect(str(vpath), timeout=5.0)
        try:
            for cid in chunk_ids:
                vconn.execute("DELETE FROM chunk_vectors WHERE chunk_id = ?", (cid,))
            vconn.commit()
        finally:
            vconn.close()
    except Exception:
        return


def _require_material(conn: sqlite3.Connection, mid: Any) -> sqlite3.Row:
    if type(mid) is not int:
        raise AppError("not_found", "资料不存在", 404)
    row = conn.execute("SELECT * FROM material_item WHERE id = ?", (mid,)).fetchone()
    if row is None:
        raise AppError("not_found", "资料不存在", 404)
    return row


def _require_version(conn: sqlite3.Connection, vid: Any) -> sqlite3.Row:
    if type(vid) is not int:
        raise AppError("not_found", "版本不存在", 404)
    row = conn.execute("SELECT * FROM material_version WHERE id = ?", (vid,)).fetchone()
    if row is None:
        raise AppError("not_found", "版本不存在", 404)
    return row


def _version_brief(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(r["id"]),
        "version_label": r["version_label"],
        "version_seq": int(r["version_seq"]),
        "version_date": r["version_date"],
        "is_final": bool(r["is_final"]),
        "file_path": r["file_path"],
        "byte_size": int(r["byte_size"]),
        "mtime": float(r["mtime"]),
    }


def _active_generation(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM knowledge_meta WHERE key = 'active_generation'").fetchone()
    try:
        return int(row[0]) if row else 1
    except (TypeError, ValueError):
        return 1


def _versions_full(conn: sqlite3.Connection, vrows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    if not vrows:
        return []
    vids = [int(r["id"]) for r in vrows]
    marks = ",".join("?" for _ in vids)
    docs: dict[int, sqlite3.Row] = {}
    for d in conn.execute(
        f"SELECT id, version_id, index_status, index_error FROM knowledge_docs WHERE version_id IN ({marks}) ORDER BY created_at ASC, id ASC",
        vids,
    ).fetchall():
        vid = int(d["version_id"])
        if vid not in docs or str(d["id"]) == f"kb-file-v{vid}":
            docs[vid] = d
    gen = _active_generation(conn)
    chunk_counts: dict[str, int] = {}
    for doc_id in {str(d["id"]) for d in docs.values()}:
        chunk_counts[doc_id] = int(
            conn.execute(
                "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ? AND generation = ?",
                (doc_id, gen),
            ).fetchone()[0]
        )
    out: list[dict[str, Any]] = []
    for r in vrows:
        vid = int(r["id"])
        doc = docs.get(vid)
        item = _version_brief(r)
        item.update(
            {
                "material_id": int(r["material_id"]),
                "sha256": r["sha256"],
                "note": r["note"],
                "tags": decode_tags(r["tags_json"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "index_status": str(doc["index_status"]) if doc is not None and doc["index_status"] else "not_indexed",
                "index_error": (str(doc["index_error"] or "") if doc is not None else ""),
                "chunk_count": chunk_counts.get(str(doc["id"]), 0) if doc is not None else 0,
            }
        )
        out.append(item)
    return out


def _build_summaries(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    if not rows:
        return []
    mids = [int(r["id"]) for r in rows]
    marks = ",".join("?" for _ in mids)
    vmap: dict[int, list[sqlite3.Row]] = {m: [] for m in mids}
    for v in conn.execute(
        f"SELECT * FROM material_version WHERE material_id IN ({marks}) ORDER BY version_seq ASC, id ASC",
        mids,
    ).fetchall():
        vmap[int(v["material_id"])].append(v)
    summaries: list[dict[str, Any]] = []
    for r in rows:
        mid = int(r["id"])
        vlist = vmap.get(mid, [])
        final_row = next((v for v in vlist if v["is_final"]), None)
        latest_row = max(
            vlist,
            key=lambda v: (int(v["version_seq"]), str(v["version_date"]), str(v["created_at"]), int(v["id"])),
            default=None,
        )
        tags: list[str] = []
        for v in vlist:
            for t in decode_tags(v["tags_json"]):
                if t not in tags:
                    tags.append(t)
        summaries.append(
            {
                "id": mid,
                "title": r["title"],
                "category_id": r["category_id"],
                "category_name": r["category_name"] if "category_name" in r.keys() else None,
                "kind": r["kind"],
                "note": r["note"],
                "qa_enabled": bool(r["qa_enabled"]),
                "version_policy": r["version_policy"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "version_count": len(vlist),
                "final_version": _version_brief(final_row) if final_row is not None else None,
                "latest_version": _version_brief(latest_row) if latest_row is not None else None,
                "tags": tags,
            }
        )
    return summaries


def _target_label(conn: sqlite3.Connection, kind: str, tid: str, cache: dict[tuple[str, str], str]) -> str:
    key = (kind, tid)
    if key in cache:
        return cache[key]
    label: Any = None
    if kind == "module":
        r = conn.execute("SELECT name FROM modules WHERE id = ?", (tid,)).fetchone()
        label = r[0] if r else None
    elif kind == "stage":
        r = conn.execute("SELECT name FROM stages WHERE id = ?", (tid,)).fetchone()
        label = r[0] if r else None
    elif kind in ("task", "risk", "agenda"):
        r = conn.execute("SELECT title FROM records WHERE id = ? AND kind = ?", (tid, kind)).fetchone()
        label = r[0] if r else None
    elif kind == "requirement":
        r = conn.execute("SELECT title FROM requirements WHERE id = ?", (tid,)).fetchone()
        label = r[0] if r else None
    out = str(label) if label is not None and str(label) != "" else tid
    cache[key] = out
    return out


def _material_detail(conn: sqlite3.Connection, mid: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, c.name AS category_name FROM material_item m "
        "LEFT JOIN material_category c ON c.id = m.category_id WHERE m.id = ?",
        (mid,),
    ).fetchone()
    if row is None:
        raise AppError("not_found", "资料不存在", 404)
    detail = _build_summaries(conn, [row])[0]
    vrows = conn.execute(
        "SELECT * FROM material_version WHERE material_id = ? ORDER BY version_seq ASC, id ASC", (mid,)
    ).fetchall()
    detail["versions"] = _versions_full(conn, vrows)
    lrows = conn.execute(
        "SELECT * FROM material_biz_link WHERE material_id = ? ORDER BY id ASC", (mid,)
    ).fetchall()
    cache: dict[tuple[str, str], str] = {}
    detail["biz_links"] = [
        {
            "id": int(link["id"]),
            "material_id": mid,
            "target_kind": link["target_kind"],
            "target_id": link["target_id"],
            "target_label": _target_label(conn, link["target_kind"], link["target_id"], cache),
            "version_mode": link["version_mode"],
            "pinned_version_id": link["pinned_version_id"],
            "created_at": link["created_at"],
        }
        for link in lrows
    ]
    detail["relations_out"] = [
        {
            "id": int(r["id"]),
            "dst_material_id": int(r["dst_material_id"]),
            "dst_title": r["dst_title"],
            "rel_type": r["rel_type"],
        }
        for r in conn.execute(
            "SELECT r.*, m.title AS dst_title FROM material_rel r "
            "JOIN material_item m ON m.id = r.dst_material_id "
            "WHERE r.src_material_id = ? ORDER BY r.id ASC",
            (mid,),
        ).fetchall()
    ]
    detail["relations_in"] = [
        {
            "id": int(r["id"]),
            "src_material_id": int(r["src_material_id"]),
            "src_title": r["src_title"],
            "rel_type": r["rel_type"],
        }
        for r in conn.execute(
            "SELECT r.*, m.title AS src_title FROM material_rel r "
            "JOIN material_item m ON m.id = r.src_material_id "
            "WHERE r.dst_material_id = ? ORDER BY r.id ASC",
            (mid,),
        ).fetchall()
    ]
    return detail


def get_material(db_path: str | Path, mid: int) -> dict[str, Any]:
    with engine.connection(db_path, readonly=True) as conn:
        _require_material(conn, mid)
        return _material_detail(conn, mid)


def get_version_file_path(db_path: str | Path, vid: int) -> str:
    with engine.connection(db_path, readonly=True) as conn:
        return str(_require_version(conn, vid)["file_path"])


def list_materials(
    db_path: str | Path,
    *,
    q: str | None = None,
    category_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    module_id: int | None = None,
    stage_id: int | None = None,
    qa_enabled: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    where: list[str] = ["1=1"]
    params: list[Any] = []
    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(m.title LIKE ? OR m.note LIKE ? OR EXISTS ("
            "SELECT 1 FROM material_version v WHERE v.material_id = m.id AND "
            "(v.tags_json LIKE ? OR v.file_path LIKE ? OR v.version_label LIKE ?)))"
        )
        params.extend([like, like, like, like, like])
    if category_id is not None:
        where.append("m.category_id = ?")
        params.append(int(category_id))
    if kind:
        where.append("m.kind = ?")
        params.append(kind)
    if tag and str(tag).strip():
        where.append(
            "EXISTS (SELECT 1 FROM material_version v WHERE v.material_id = m.id AND "
            "EXISTS (SELECT 1 FROM json_each(v.tags_json) je WHERE je.value = ?))"
        )
        params.append(str(tag).strip())
    if qa_enabled is not None:
        where.append("m.qa_enabled = ?")
        params.append(1 if qa_enabled else 0)
    if module_id is not None:
        mid_int = int(module_id)
        where.append(
            "EXISTS (SELECT 1 FROM material_biz_link l WHERE l.material_id = m.id AND ("
            "(l.target_kind = 'module' AND l.target_id = ?)"
            " OR (l.target_kind IN ('task','risk','agenda') AND EXISTS ("
            "SELECT 1 FROM records r WHERE CAST(r.id AS TEXT) = l.target_id AND r.module_id = ? AND r.kind = l.target_kind))"
            " OR (l.target_kind = 'requirement' AND EXISTS ("
            "SELECT 1 FROM requirements rq WHERE rq.id = l.target_id AND rq.module_id = ?))"
            "))"
        )
        params.extend([str(mid_int), mid_int, mid_int])
    if stage_id is not None:
        sid_int = int(stage_id)
        where.append(
            "EXISTS (SELECT 1 FROM material_biz_link l WHERE l.material_id = m.id AND ("
            "(l.target_kind = 'stage' AND l.target_id = ?)"
            " OR (l.target_kind IN ('task','risk','agenda') AND EXISTS ("
            "SELECT 1 FROM records r WHERE CAST(r.id AS TEXT) = l.target_id AND r.stage_id = ? AND r.kind = l.target_kind))"
            "))"
        )
        params.extend([str(sid_int), sid_int])
    lim = max(1, min(int(limit), 500))
    off = max(0, int(offset))
    clause = " AND ".join(where)
    with engine.connection(db_path, readonly=True) as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM material_item m WHERE {clause}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"SELECT m.*, c.name AS category_name FROM material_item m "
            f"LEFT JOIN material_category c ON c.id = m.category_id WHERE {clause} "
            f"ORDER BY m.updated_at DESC, m.id DESC LIMIT ? OFFSET ?",
            (*params, lim, off),
        ).fetchall()
        items = _build_summaries(conn, rows)
    return {"items": items, "total": total}


def create_material(
    db_path: str | Path,
    title: Any,
    *,
    category_id: Any = None,
    kind: Any = "other",
    note: Any = "",
    qa_enabled: Any = False,
    version_policy: Any = "all",
    file_paths: Any = None,
) -> dict[str, Any]:
    if not isinstance(title, str) or not title.strip():
        raise field_error("title", "标题不能为空")
    kind_v = _check_choice(kind, MATERIAL_KINDS, "kind")
    policy_v = _check_choice(version_policy, VERSION_POLICIES, "version_policy")
    qa_int = _check_bool01(qa_enabled, "qa_enabled")
    note_s = _check_note(note)
    if file_paths is None:
        paths: list[Any] = []
    elif isinstance(file_paths, list):
        paths = file_paths
    else:
        raise field_error("file_paths", "file_paths 须为路径数组")
    metas = [_resolve_regular_file(p) for p in paths]
    now = utc_now()
    with UnitOfWork(db_path) as uow:
        cid = _parse_category_id(uow.conn, category_id)
        cur = uow.conn.execute(
            "INSERT INTO material_item (title, category_id, kind, note, qa_enabled, version_policy, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (title.strip(), cid, kind_v, note_s, qa_int, policy_v, now, now),
        )
        mid = int(cur.lastrowid)
        vids: list[int] = []
        for meta in metas:
            default_final: Any = True if len(metas) == 1 else False
            vids.append(_insert_version_tx(uow.conn, mid, meta, is_final=default_final))
        if vids:
            uow.conn.execute("UPDATE material_item SET updated_at = ? WHERE id = ?", (utc_now(), mid))
            _emit_changed(uow, [mid], vids)
    return get_material(db_path, mid)


def update_material(db_path: str | Path, mid: int, changes: dict[str, Any]) -> dict[str, Any]:
    body = changes or {}
    fields: dict[str, Any] = {}
    if "title" in body:
        if not isinstance(body["title"], str) or not body["title"].strip():
            raise field_error("title", "标题不能为空")
        fields["title"] = body["title"].strip()
    if "kind" in body:
        fields["kind"] = _check_choice(body["kind"], MATERIAL_KINDS, "kind")
    if "version_policy" in body:
        fields["version_policy"] = _check_choice(body["version_policy"], VERSION_POLICIES, "version_policy")
    if "note" in body:
        fields["note"] = _check_note(body["note"])
    if "qa_enabled" in body:
        fields["qa_enabled"] = _check_bool01(body["qa_enabled"], "qa_enabled")
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, mid)
        if "category_id" in body:
            fields["category_id"] = _parse_category_id(uow.conn, body["category_id"])
        if fields:
            fields["updated_at"] = utc_now()
            assignments = ", ".join(f"{k} = ?" for k in fields)
            uow.conn.execute(
                f"UPDATE material_item SET {assignments} WHERE id = ?",
                (*fields.values(), mid),
            )
            vids = _material_version_ids(uow.conn, mid)
            _emit_changed(uow, [mid], vids)
    return get_material(db_path, mid)


def delete_material(db_path: str | Path, mid: int) -> dict[str, Any]:
    chunk_ids: list[str] = []
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, mid)
        vids = _material_version_ids(uow.conn, mid)
        chunk_ids = _cleanup_versions_knowledge_tx(uow.conn, vids)
        uow.conn.execute("DELETE FROM material_item WHERE id = ?", (mid,))
        _emit_changed(uow, [mid], vids)
    _cleanup_vectors_files(db_path, chunk_ids)
    return {"id": mid, "deleted": True}


def add_version(
    db_path: str | Path,
    material_id: int,
    file_path: Any,
    *,
    version_label: Any = None,
    version_seq: Any = None,
    version_date: Any = None,
    tags: Any = None,
    note: Any = None,
    is_final: Any = None,
) -> dict[str, Any]:
    meta = _resolve_regular_file(file_path)
    tags_norm = _normalize_tags(tags)
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, material_id)
        vid = _insert_version_tx(
            uow.conn,
            material_id,
            meta,
            version_label=version_label,
            version_seq=version_seq,
            version_date=version_date,
            tags=tags_norm,
            note=note,
            is_final=is_final,
        )
        uow.conn.execute("UPDATE material_item SET updated_at = ? WHERE id = ?", (utc_now(), material_id))
        _emit_changed(uow, [material_id], [vid])
    return get_material(db_path, material_id)


def update_version(db_path: str | Path, vid: int, changes: dict[str, Any]) -> dict[str, Any]:
    body = changes or {}
    with UnitOfWork(db_path) as uow:
        row = _require_version(uow.conn, vid)
        mid = int(row["material_id"])
        now = utc_now()
        if "version_seq" in body and body["version_seq"] is not None:
            _shift_for_update_seq(uow.conn, mid, vid, int(row["version_seq"]), body["version_seq"])
        fields: dict[str, Any] = {}
        if "version_seq" in body and body["version_seq"] is not None:
            fields["version_seq"] = body["version_seq"]
        if "version_label" in body:
            if body["version_label"] is not None and not isinstance(body["version_label"], str):
                raise field_error("version_label", "version_label 须为文字")
            label = (body["version_label"] or "").strip()
            fields["version_label"] = label or f"V{fields.get('version_seq', int(row['version_seq']))}"
        if "version_date" in body:
            if not valid_date(body["version_date"], allow_empty=False):
                raise field_error("version_date", "version_date 须为 YYYY-MM-DD")
            fields["version_date"] = body["version_date"]
        if "tags" in body:
            fields["tags_json"] = json.dumps(_normalize_tags(body["tags"]), ensure_ascii=False)
        if "note" in body:
            fields["note"] = _check_note(body["note"])
        fields["updated_at"] = now
        assignments = ", ".join(f"{k} = ?" for k in fields)
        uow.conn.execute(f"UPDATE material_version SET {assignments} WHERE id = ?", (*fields.values(), vid))
        if "is_final" in body and body["is_final"] is not None:
            if _check_bool01(body["is_final"], "is_final"):
                _set_final_tx(uow.conn, mid, vid, now)
            else:
                uow.conn.execute("UPDATE material_version SET is_final = 0, updated_at = ? WHERE id = ?", (now, vid))
        uow.conn.execute("UPDATE material_item SET updated_at = ? WHERE id = ?", (now, mid))
        _emit_changed(uow, [mid], [vid])
    return get_material(db_path, mid)


def delete_version(db_path: str | Path, vid: int) -> dict[str, Any]:
    chunk_ids: list[str] = []
    with UnitOfWork(db_path) as uow:
        row = _require_version(uow.conn, vid)
        mid = int(row["material_id"])
        chunk_ids = _cleanup_versions_knowledge_tx(uow.conn, [vid])
        uow.conn.execute("DELETE FROM material_version WHERE id = ?", (vid,))
        uow.conn.execute("UPDATE material_item SET updated_at = ? WHERE id = ?", (utc_now(), mid))
        _emit_changed(uow, [mid], [vid])
    _cleanup_vectors_files(db_path, chunk_ids)
    return get_material(db_path, mid)


def scan_folder(
    db_path: str | Path,
    material_id: int,
    folder_path: Any,
    recursive: bool = False,
) -> dict[str, Any]:
    with engine.connection(db_path, readonly=True) as conn:
        _require_material(conn, material_id)
        existing_paths = {
            str(r[0])
            for r in conn.execute(
                "SELECT file_path FROM material_version WHERE material_id = ?", (material_id,)
            ).fetchall()
        }
    if not isinstance(folder_path, str) or not folder_path.strip():
        raise field_error("folder_path", "folder_path 不能为空")
    try:
        folder = Path(folder_path).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        raise AppError("not_found", "目录不存在", 404) from None
    if not folder.is_dir():
        raise field_error("folder_path", "必须是文件夹")
    candidates = folder.rglob("*") if recursive else folder.iterdir()
    files: list[Path] = []
    for p in candidates:
        rel = p.relative_to(folder)
        parts = rel.parts
        if any(part.startswith(".") or part in SCAN_SKIP_DIRS for part in parts[:-1]):
            continue
        name = parts[-1]
        if name.startswith(".") or name.startswith("~$"):
            continue
        if p.is_file():
            files.append(p)
    files.sort(key=lambda x: str(x))
    skipped = 0
    metas: list[dict[str, Any]] = []
    seen: set[str] = set(existing_paths)
    for f in files:
        meta = _resolve_regular_file(str(f))
        fp = meta["file_path"]
        if fp in seen:
            skipped += 1
            continue
        seen.add(fp)
        metas.append(meta)
    added: list[int] = []
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, material_id)
        db_paths = {
            str(r[0])
            for r in uow.conn.execute(
                "SELECT file_path FROM material_version WHERE material_id = ?", (material_id,)
            ).fetchall()
        }
        for meta in metas:
            if meta["file_path"] in db_paths:
                skipped += 1
                continue
            db_paths.add(meta["file_path"])
            added.append(_insert_version_tx(uow.conn, material_id, meta, is_final=None))
        if added:
            uow.conn.execute("UPDATE material_item SET updated_at = ? WHERE id = ?", (utc_now(), material_id))
            _emit_changed(uow, [material_id], added)
    return {
        "material": get_material(db_path, material_id),
        "added_version_ids": added,
        "skipped_count": skipped,
    }


def list_categories(db_path: str | Path) -> list[dict[str, Any]]:
    with engine.connection(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT c.*, COUNT(m.id) AS material_count FROM material_category c "
            "LEFT JOIN material_item m ON m.category_id = c.id "
            "GROUP BY c.id ORDER BY c.sort_order ASC, c.id ASC"
        ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "parent_id": r["parent_id"],
            "name": r["name"],
            "sort_order": int(r["sort_order"]),
            "created_at": r["created_at"],
            "material_count": int(r["material_count"]),
        }
        for r in rows
    ]


def create_category(
    db_path: str | Path,
    name: Any,
    *,
    parent_id: Any = None,
    sort_order: Any = 0,
) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise field_error("name", "分类名称不能为空")
    if type(sort_order) is not int:
        raise field_error("sort_order", "sort_order 须为整数")
    with UnitOfWork(db_path) as uow:
        if parent_id is not None:
            if type(parent_id) is not int or not uow.conn.execute(
                "SELECT 1 FROM material_category WHERE id = ?", (parent_id,)
            ).fetchone():
                raise field_error("parent_id", "父分类不存在")
        cur = uow.conn.execute(
            "INSERT INTO material_category (parent_id, name, sort_order, created_at) VALUES (?,?,?,?)",
            (parent_id, name.strip(), sort_order, utc_now()),
        )
        cid = int(cur.lastrowid)
    return next(c for c in list_categories(db_path) if c["id"] == cid)


def update_category(db_path: str | Path, cid: int, changes: dict[str, Any]) -> dict[str, Any]:
    body = changes or {}
    with UnitOfWork(db_path) as uow:
        if not uow.conn.execute("SELECT 1 FROM material_category WHERE id = ?", (cid,)).fetchone():
            raise AppError("not_found", "分类不存在", 404)
        fields: dict[str, Any] = {}
        if "name" in body:
            if not isinstance(body["name"], str) or not body["name"].strip():
                raise field_error("name", "分类名称不能为空")
            fields["name"] = body["name"].strip()
        if "sort_order" in body:
            if type(body["sort_order"]) is not int:
                raise field_error("sort_order", "sort_order 须为整数")
            fields["sort_order"] = body["sort_order"]
        if "parent_id" in body:
            pid = body["parent_id"]
            if pid is not None:
                if type(pid) is not int or pid == cid or not uow.conn.execute(
                    "SELECT 1 FROM material_category WHERE id = ?", (pid,)
                ).fetchone():
                    raise field_error("parent_id", "父分类无效")
            fields["parent_id"] = pid
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            uow.conn.execute(f"UPDATE material_category SET {assignments} WHERE id = ?", (*fields.values(), cid))
    return next(c for c in list_categories(db_path) if c["id"] == cid)


def delete_category(db_path: str | Path, cid: int) -> dict[str, Any]:
    with UnitOfWork(db_path) as uow:
        if not uow.conn.execute("SELECT 1 FROM material_category WHERE id = ?", (cid,)).fetchone():
            raise AppError("not_found", "分类不存在", 404)
        uow.conn.execute("DELETE FROM material_category WHERE id = ?", (cid,))
    return {"id": cid, "deleted": True}


def _validate_link_payload(
    conn: sqlite3.Connection,
    material_id: int,
    target_kind: Any,
    target_id: Any,
    version_mode: Any,
    pinned_version_id: Any,
) -> tuple[str, str, str, int | None]:
    kind = _check_choice(target_kind, TARGET_KINDS, "target_kind")
    mode = _check_choice(version_mode, VERSION_MODES, "version_mode")
    if target_id is None or not str(target_id).strip():
        raise field_error("target_id", "target_id 不能为空")
    tid = str(target_id).strip()
    pinned: int | None = None
    if mode == "pinned":
        if type(pinned_version_id) is not int:
            raise field_error("pinned_version_id", "pinned 模式必须指定 pinned_version_id")
        row = conn.execute(
            "SELECT id FROM material_version WHERE id = ? AND material_id = ?",
            (pinned_version_id, material_id),
        ).fetchone()
        if row is None:
            raise field_error("pinned_version_id", "pinned_version_id 不属于该资料")
        pinned = pinned_version_id
    return kind, tid, mode, pinned


def add_link(
    db_path: str | Path,
    material_id: int,
    target_kind: Any,
    target_id: Any,
    *,
    version_mode: Any = "latest",
    pinned_version_id: Any = None,
) -> dict[str, Any]:
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, material_id)
        kind, tid, mode, pinned = _validate_link_payload(
            uow.conn, material_id, target_kind, target_id, version_mode, pinned_version_id
        )
        row = uow.conn.execute(
            "SELECT id, pinned_version_id FROM material_biz_link "
            "WHERE material_id = ? AND target_kind = ? AND target_id = ? AND version_mode = ?",
            (material_id, kind, tid, mode),
        ).fetchone()
        if row is not None:
            if int(row["pinned_version_id"] or 0) != int(pinned or 0):
                uow.conn.execute(
                    "UPDATE material_biz_link SET pinned_version_id = ? WHERE id = ?",
                    (pinned, int(row["id"])),
                )
                _emit_changed(uow, [material_id], _material_version_ids(uow.conn, material_id))
        else:
            uow.conn.execute(
                "INSERT INTO material_biz_link "
                "(material_id, target_kind, target_id, version_mode, pinned_version_id, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (material_id, kind, tid, mode, pinned, utc_now()),
            )
            _emit_changed(uow, [material_id], _material_version_ids(uow.conn, material_id))
    return get_material(db_path, material_id)


def delete_link(db_path: str | Path, link_id: int) -> dict[str, Any]:
    with UnitOfWork(db_path) as uow:
        row = uow.conn.execute(
            "SELECT material_id FROM material_biz_link WHERE id = ?", (link_id,)
        ).fetchone()
        if row is None:
            raise AppError("not_found", "业务关联不存在", 404)
        mid = int(row["material_id"])
        uow.conn.execute("DELETE FROM material_biz_link WHERE id = ?", (link_id,))
        _emit_changed(uow, [mid], _material_version_ids(uow.conn, mid))
    return {"id": link_id, "deleted": True}


def add_relation(
    db_path: str | Path,
    src_material_id: int,
    dst_material_id: Any,
    rel_type: Any = "related",
) -> dict[str, Any]:
    rel = _check_choice(rel_type, REL_TYPES, "rel_type")
    if type(dst_material_id) is not int or dst_material_id <= 0:
        raise field_error("dst_material_id", "dst_material_id 须为正整数")
    if src_material_id == dst_material_id:
        raise field_error("dst_material_id", "资料不能关联自身")
    with UnitOfWork(db_path) as uow:
        _require_material(uow.conn, src_material_id)
        _require_material(uow.conn, dst_material_id)
        existing = uow.conn.execute(
            "SELECT id FROM material_rel WHERE src_material_id = ? AND dst_material_id = ? AND rel_type = ?",
            (src_material_id, dst_material_id, rel),
        ).fetchone()
        if existing is None:
            try:
                uow.conn.execute(
                    "INSERT INTO material_rel (src_material_id, dst_material_id, rel_type, created_at) VALUES (?,?,?,?)",
                    (src_material_id, dst_material_id, rel, utc_now()),
                )
            except sqlite3.IntegrityError:
                raise AppError("duplicate_relation", "资料关联已存在或不合法", 422) from None
    return get_material(db_path, src_material_id)


def delete_relation(db_path: str | Path, rel_id: int) -> dict[str, Any]:
    with UnitOfWork(db_path) as uow:
        if not uow.conn.execute("SELECT 1 FROM material_rel WHERE id = ?", (rel_id,)).fetchone():
            raise AppError("not_found", "资料互链不存在", 404)
        uow.conn.execute("DELETE FROM material_rel WHERE id = ?", (rel_id,))
    return {"id": rel_id, "deleted": True}


def _root_dict(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(r["id"]),
        "path": r["path"],
        "label": r["label"],
        "created_at": r["created_at"],
    }


def list_roots(db_path: str | Path) -> list[dict[str, Any]]:
    with engine.connection(db_path, readonly=True) as conn:
        return [_root_dict(r) for r in conn.execute("SELECT * FROM library_root ORDER BY id ASC").fetchall()]


def ensure_default_roots(db_path: str | Path) -> list[dict[str, Any]]:
    now = utc_now()
    with UnitOfWork(db_path) as uow:
        count = int(uow.conn.execute("SELECT COUNT(*) FROM library_root").fetchone()[0])
        if count == 0:
            candidates = [str(Path.home())]
            if Path("/media").exists() and "/media" not in candidates:
                candidates.append("/media")
            for p in candidates:
                uow.conn.execute(
                    "INSERT OR IGNORE INTO library_root (path, label, created_at) VALUES (?,?,?)",
                    (p, "", now),
                )
    return list_roots(db_path)


def add_root(db_path: str | Path, path: Any, label: Any = "") -> dict[str, Any]:
    if not isinstance(path, str) or not path.strip():
        raise field_error("path", "路径不能为空")
    try:
        rp = Path(path).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        raise AppError("not_found", "根目录不存在", 404) from None
    if not rp.is_dir():
        raise field_error("path", "必须是文件夹")
    label_s = _check_note(label, "label")
    with UnitOfWork(db_path) as uow:
        existing = uow.conn.execute(
            "SELECT * FROM library_root WHERE path = ?", (str(rp),)
        ).fetchone()
        if existing is not None:
            return _root_dict(existing)
        cur = uow.conn.execute(
            "INSERT INTO library_root (path, label, created_at) VALUES (?,?,?)",
            (str(rp), label_s, utc_now()),
        )
        rid = int(cur.lastrowid)
    return next(r for r in list_roots(db_path) if r["id"] == rid)


def delete_root(db_path: str | Path, rid: int) -> dict[str, Any]:
    with UnitOfWork(db_path) as uow:
        if not uow.conn.execute("SELECT 1 FROM library_root WHERE id = ?", (rid,)).fetchone():
            raise AppError("not_found", "根目录不存在", 404)
        uow.conn.execute("DELETE FROM library_root WHERE id = ?", (rid,))
    return {"id": rid, "deleted": True}


def browse_dir(path: Any, ext_filter: Any = None) -> dict[str, Any]:
    if not isinstance(path, str) or not path.strip():
        raise field_error("path", "path 不能为空")
    try:
        p = Path(path).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        raise AppError("not_found", "目录不存在", 404) from None
    if not p.is_dir():
        raise field_error("path", "必须是文件夹")
    ext_set: set[str] = set()
    if isinstance(ext_filter, str) and ext_filter.strip():
        raw_exts = ext_filter.split(",")
    elif isinstance(ext_filter, (list, tuple)):
        raw_exts = [str(e) for e in ext_filter]
    else:
        raw_exts = []
    for e in raw_exts:
        s = e.strip().lower()
        if s:
            ext_set.add(s if s.startswith(".") else "." + s)
    dirs: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    truncated = False
    try:
        entries = sorted(p.iterdir(), key=lambda x: (x.name.lower(), x.name))
    except OSError as exc:
        raise AppError("permission_denied", f"无法读取目录: {exc}", 403) from None
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                if len(dirs) < BROWSE_LIMIT:
                    dirs.append({"name": entry.name, "path": str(entry)})
                else:
                    truncated = True
            elif entry.is_file():
                ext = entry.suffix.lower()
                if ext_set and ext not in ext_set:
                    continue
                if len(files) >= BROWSE_LIMIT:
                    truncated = True
                    continue
                st = entry.stat()
                files.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "byte_size": int(st.st_size),
                        "mtime": float(st.st_mtime),
                        "ext": ext,
                    }
                )
        except OSError:
            continue
    parent_str = str(p.parent) if p.parent != p else None
    return {
        "path": str(p),
        "parent": parent_str,
        "parent_path": parent_str,
        "dirs": dirs,
        "files": files,
        "truncated": truncated,
    }

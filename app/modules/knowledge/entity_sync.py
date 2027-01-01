"""Entity/progress/module synchronisation for the local QA knowledge index."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from app.modules.knowledge import index_store, index_writer
from app.modules.records.queries import get_record_detail
from app.platform.db import engine

DEFAULT_ENTITY_FLAGS = {
    "task": True,
    "risk": True,
    "agenda": True,
    "requirement": True,
    "progress": True,
}

KIND_LABELS = {"task": "工作项", "risk": "风险项", "agenda": "事项"}
ENTITY_PREFIXES = ("kb-task-", "kb-risk-", "kb-agenda-", "kb-requirement-", "kb-prog-", "kb-module-")


def get_entity_flags(conn: sqlite3.Connection) -> dict[str, bool]:
    flags = dict(DEFAULT_ENTITY_FLAGS)
    try:
        row = conn.execute("SELECT entity_flags_json FROM qa_scope_config WHERE id = 1").fetchone()
        if row and row[0]:
            data = json.loads(row[0])
            if isinstance(data, dict):
                for k in flags:
                    if k in data:
                        flags[k] = bool(data[k])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return flags


def progress_doc_id(parent_ref: str, progress_id: Any) -> str:
    h = hashlib.sha256(f"{parent_ref}:{progress_id}".encode("utf-8")).hexdigest()[:16]
    return f"kb-prog-{h}"


def render_record_spec(conn: sqlite3.Connection, kind: str, rid: Any, flags: dict[str, bool]) -> tuple[dict, str, list[dict]] | None:
    try:
        rid_int = int(rid)
    except (TypeError, ValueError):
        return None
    d = get_record_detail(conn, kind, rid_int)
    if d is None:
        return None
    title = str(d.get("title") or "")
    lines = [
        f"标题：{title}",
        f"类型：{KIND_LABELS.get(kind, kind)}",
        f"状态：{d.get('status') or ''}",
    ]
    if d.get("module_name"):
        lines.append(f"所属模块：{d['module_name']}")
    if d.get("stage_name"):
        lines.append(f"当前阶段：{d['stage_name']}")
    if d.get("owner"):
        lines.append(f"负责人：{d['owner']}")
    if d.get("plan_start"):
        lines.append(f"计划开始：{d['plan_start']}")
    if d.get("due_date"):
        lines.append(f"截止日期：{d['due_date']}")
    if kind == "task":
        for key, label in (("detail", "详情"), ("result", "结果"), ("risk_desc", "关联风险")):
            if d.get(key):
                lines.append(f"{label}：{d[key]}")
    elif kind == "risk":
        for key, label in (("desc", "风险描述"), ("action", "应对措施"), ("note", "备注")):
            if d.get(key):
                lines.append(f"{label}：{d[key]}")
    elif kind == "agenda":
        for key, label in (("detail", "详情"), ("conclusion", "结论"), ("result", "结果")):
            if d.get(key):
                lines.append(f"{label}：{d[key]}")
    text = "\n".join(lines)
    ref = f"{kind}:{rid_int}"
    doc_id = f"kb-{kind}-{rid_int}"
    meta = {
        "id": doc_id,
        "title": title or ref,
        "source_type": "record",
        "source_ref": ref,
        "origin_kind": kind,
        "module_id": d.get("module_id"),
        "stage_id": d.get("stage_id"),
        "sha256": index_store.sha256_text(text),
        "byte_size": len(text.encode("utf-8")),
        "in_qa_scope": 1 if flags.get(kind, True) else 0,
        "index_status": "ready",
        "index_error": "",
    }
    items = [
        {
            "text": p,
            "heading_path": title,
            "locator": f"段落{i + 1}",
            "module_id": d.get("module_id"),
            "stage_id": d.get("stage_id"),
            "record_key": ref,
        }
        for i, p in enumerate(index_store.split_chunks(text, 700))
    ]
    return meta, text, items


def render_requirement_spec(conn: sqlite3.Connection, rid: str, flags: dict[str, bool]) -> tuple[dict, str, list[dict]] | None:
    row = conn.execute(
        "SELECT id, module_id, title, requester, description, status, version, reason, updated_at "
        "FROM requirements WHERE id = ?",
        (str(rid),),
    ).fetchone()
    if row is None:
        return None
    rid_s = str(row[0])
    module_name = None
    if row[1] is not None:
        mrow = conn.execute("SELECT name FROM modules WHERE id = ?", (row[1],)).fetchone()
        module_name = mrow[0] if mrow else None
    title = str(row[2] or "")
    lines = [
        f"需求编号：{rid_s}",
        f"标题：{title}",
        f"状态：{row[5] or ''}",
        f"版本：{row[6] or ''}",
        f"提出人：{row[3] or ''}",
    ]
    if module_name or row[1] is not None:
        lines.append(f"所属模块：{module_name or row[1]}")
    if row[4]:
        lines.append(f"描述：{row[4]}")
    if row[7]:
        lines.append(f"原因：{row[7]}")
    if row[8]:
        lines.append(f"更新时间：{row[8]}")
    text = "\n".join(lines)
    ref = f"requirement:{rid_s}"
    doc_id = f"kb-requirement-{rid_s}"
    meta = {
        "id": doc_id,
        "title": title or ref,
        "source_type": "requirement",
        "source_ref": ref,
        "origin_kind": "requirement",
        "module_id": row[1],
        "stage_id": None,
        "sha256": index_store.sha256_text(text),
        "byte_size": len(text.encode("utf-8")),
        "in_qa_scope": 1 if flags.get("requirement", True) else 0,
        "index_status": "ready",
        "index_error": "",
    }
    items = [
        {
            "text": p,
            "heading_path": title,
            "locator": f"段落{i + 1}",
            "module_id": row[1],
            "stage_id": None,
            "record_key": ref,
        }
        for i, p in enumerate(index_store.split_chunks(text, 700))
    ]
    return meta, text, items


def _progress_spec(
    parent_ref: str,
    pid: Any,
    entry_date: str,
    body: str,
    parent_title: str,
    parent_status: str,
    module_id: int | None,
    stage_id: int | None,
    flags: dict[str, bool],
) -> tuple[dict, str, list[dict]]:
    text = f"所属：{parent_title}\n当前状态：{parent_status}\n进展日期：{entry_date}\n进展内容：{body}"
    doc_id = progress_doc_id(parent_ref, pid)
    meta = {
        "id": doc_id,
        "title": f"{parent_title} · 进展 {entry_date}"[:120],
        "source_type": "progress",
        "source_ref": f"progress:{doc_id[len('kb-prog-'):]}",
        "origin_kind": "progress",
        "module_id": module_id,
        "stage_id": stage_id,
        "sha256": index_store.sha256_text(text),
        "byte_size": len(text.encode("utf-8")),
        "in_qa_scope": 1 if flags.get("progress", True) else 0,
        "index_status": "ready",
        "index_error": "",
    }
    parts = [text] if len(text) < 2000 else index_store.split_chunks(text, 1500)
    items = [
        {
            "text": p,
            "heading_path": parent_title,
            "locator": f"进展 {entry_date}",
            "module_id": module_id,
            "stage_id": stage_id,
            "record_key": parent_ref,
        }
        for p in parts
    ]
    return meta, text, items


def _module_spec(conn: sqlite3.Connection, mid: int) -> tuple[dict, str, list[dict]] | None:
    row = conn.execute("SELECT id, name, note, source FROM modules WHERE id = ?", (int(mid),)).fetchone()
    if row is None:
        return None
    text = f"模块：{row[1]}\n{row[2] or ''}\n{row[3] or ''}".strip()
    ref = f"module:{int(mid)}"
    doc_id = f"kb-module-{int(mid)}"
    meta = {
        "id": doc_id,
        "title": str(row[1] or ref),
        "source_type": "module",
        "source_ref": ref,
        "origin_kind": "module",
        "module_id": int(mid),
        "stage_id": None,
        "sha256": index_store.sha256_text(text),
        "byte_size": len(text.encode("utf-8")),
        "in_qa_scope": 0,
        "index_status": "ready",
        "index_error": "",
    }
    items = [
        {"text": p, "heading_path": str(row[1] or ""), "locator": "", "module_id": int(mid), "stage_id": None, "record_key": ref}
        for p in index_store.split_chunks(text, 700)
    ]
    return meta, text, items


def _apply_spec(
    db_path: Any,
    spec: tuple[dict, str, list[dict]],
    vclient: Any,
    encode_vectors: bool = True,
) -> tuple[bool, int, str | None]:
    meta, text, items = spec
    doc_id = meta["id"]
    conn = engine.connect(db_path)
    old_ids: list[str] = []
    new_chunks: list[dict[str, Any]] = []
    changed = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        erow = conn.execute("SELECT sha256 FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone()
        active_gen = int(index_store.get_meta(conn, "active_generation", "1") or 1)
        cnt = int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_chunks WHERE doc_id = ? AND generation = ?",
            (doc_id, active_gen),
        ).fetchone()[0])
        changed = erow is None or erow[0] != meta["sha256"] or cnt == 0
        index_writer.upsert_doc_row_tx(conn, meta)
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_doc_texts (doc_id, text) VALUES (?, ?)",
            (doc_id, text),
        )
        if changed:
            new_chunks, old_ids = index_writer.write_doc_chunks_tx(conn, doc_id, items, active_gen)
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

    index_writer.delete_vectors_for_chunks(db_path, old_ids)
    enc_n = 0
    deg = None
    if new_chunks and encode_vectors and vclient is not None:
        enc_n, deg = index_writer.encode_chunks_to_store(db_path, new_chunks, vclient)
    return changed, enc_n, deg


def _get_vclient(ctx: Any) -> Any:
    try:
        return index_store.get_vector_client(ctx)
    except Exception:
        return None


def sync_entities(ctx: Any, entity_refs: Any, encode_vectors: bool = True) -> dict[str, Any]:
    db_path = ctx.db_path
    flags: dict[str, bool]
    normalized: set[tuple[str, Any]] = set()
    for ref in entity_refs or []:
        if isinstance(ref, (tuple, list)) and len(ref) == 2:
            kind, rid = ref[0], ref[1]
        elif isinstance(ref, str) and ":" in ref:
            kind, _, rid = ref.partition(":")
        else:
            continue
        kind = str(kind).strip().lower()
        if kind in ("task", "risk", "agenda", "module"):
            try:
                rid = int(rid)
            except (TypeError, ValueError):
                continue
        else:
            rid = str(rid)
        normalized.add((kind, rid))

    with engine.connection(db_path, readonly=True) as conn:
        flags = get_entity_flags(conn)
        specs: list[tuple[dict, str, list[dict]]] = []
        stale_doc_ids: list[str] = []
        for kind, rid in sorted(normalized, key=lambda x: (x[0], str(x[1]))):
            if kind in ("task", "risk", "agenda"):
                spec = render_record_spec(conn, kind, rid, flags)
                if spec:
                    specs.append(spec)
                else:
                    stale_doc_ids.append(f"kb-{kind}-{rid}")
                parent_ref = f"{kind}:{rid}"
                cur_pids: list[str] = []
                for prow in conn.execute(
                    "SELECT p.id, p.entry_date, p.body, r.title, r.status, r.module_id, r.stage_id "
                    "FROM progress_entries p JOIN records r ON r.id = p.record_id "
                    "WHERE p.record_id = ? ORDER BY p.created_seq ASC, p.entry_date ASC",
                    (int(rid),),
                ).fetchall():
                    pdoc_id = progress_doc_id(parent_ref, prow[0])
                    cur_pids.append(pdoc_id)
                    pspec = _progress_spec(parent_ref, prow[0], str(prow[1] or ""), str(prow[2] or ""), str(prow[3] or ""), str(prow[4] or ""), prow[5], prow[6], flags)
                    specs.append(pspec)
                stale_p = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT doc_id FROM knowledge_chunks WHERE doc_id LIKE 'kb-prog-%' AND record_key = ?",
                        (parent_ref,),
                    ).fetchall()
                    if r[0] not in cur_pids
                ]
                stale_doc_ids.extend(stale_p)
            elif kind == "requirement":
                rspec = render_requirement_spec(conn, str(rid), flags)
                if rspec:
                    specs.append(rspec)
                else:
                    stale_doc_ids.append(f"kb-requirement-{rid}")
                parent_ref = f"requirement:{rid}"
                cur_pids = []
                for prow in conn.execute(
                    "SELECT rp.id, rp.entry_date, rp.body, r.title, r.status, r.module_id "
                    "FROM requirement_progress rp JOIN requirements r ON r.id = rp.requirement_id "
                    "WHERE rp.requirement_id = ? ORDER BY rp.seq ASC",
                    (str(rid),),
                ).fetchall():
                    pdoc_id = progress_doc_id(parent_ref, prow[0])
                    cur_pids.append(pdoc_id)
                    specs.append(_progress_spec(parent_ref, prow[0], str(prow[1] or ""), str(prow[2] or ""), str(prow[3] or ""), str(prow[4] or ""), prow[5], None, flags))
                stale_p = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT doc_id FROM knowledge_chunks WHERE doc_id LIKE 'kb-prog-%' AND record_key = ?",
                        (parent_ref,),
                    ).fetchall()
                    if r[0] not in cur_pids
                ]
                stale_doc_ids.extend(stale_p)
            elif kind == "module":
                mspec = _module_spec(conn, int(rid))
                if mspec:
                    specs.append(mspec)
                else:
                    stale_doc_ids.append(f"kb-module-{rid}")

    vclient = _get_vclient(ctx) if encode_vectors else None
    updated = 0
    skipped = 0
    enc_total = 0
    deg = None
    for sp in specs:
        try:
            changed, enc_n, d = _apply_spec(db_path, sp, vclient, encode_vectors)
            if changed:
                updated += 1
            else:
                skipped += 1
            enc_total += enc_n
            if d and not deg:
                deg = d
        except Exception:
            updated += 0

    removed = index_writer.delete_docs_by_ids(db_path, stale_doc_ids)
    return {"synced": updated + skipped, "updated": updated, "skipped": skipped, "removed": removed, "encoded_vectors": enc_total, "degradation_reason": deg}


def sync_all_entities(ctx: Any, encode_vectors: bool = True) -> dict[str, Any]:
    db_path = ctx.db_path
    specs: list[tuple[dict, str, list[dict]]] = []
    with engine.connection(db_path, readonly=True) as conn:
        flags = get_entity_flags(conn)
        for r in conn.execute("SELECT id, kind FROM records ORDER BY id ASC").fetchall():
            spec = render_record_spec(conn, str(r[1]), r[0], flags)
            if spec:
                specs.append(spec)
        for r in conn.execute("SELECT id FROM requirements ORDER BY id ASC").fetchall():
            spec = render_requirement_spec(conn, str(r[0]), flags)
            if spec:
                specs.append(spec)
        for prow in conn.execute(
            "SELECT p.id, p.record_id, p.entry_date, p.body, r.kind, r.title, r.status, r.module_id, r.stage_id "
            "FROM progress_entries p JOIN records r ON r.id = p.record_id "
            "ORDER BY p.record_id ASC, p.created_seq ASC, p.entry_date ASC"
        ).fetchall():
            parent_ref = f"{prow[4]}:{prow[1]}"
            specs.append(_progress_spec(parent_ref, prow[0], str(prow[2] or ""), str(prow[3] or ""), str(prow[5] or ""), str(prow[6] or ""), prow[7], prow[8], flags))
        for prow in conn.execute(
            "SELECT rp.id, rp.requirement_id, rp.entry_date, rp.body, r.title, r.status, r.module_id "
            "FROM requirement_progress rp JOIN requirements r ON r.id = rp.requirement_id "
            "ORDER BY rp.requirement_id ASC, rp.seq ASC"
        ).fetchall():
            parent_ref = f"requirement:{prow[1]}"
            specs.append(_progress_spec(parent_ref, prow[0], str(prow[2] or ""), str(prow[3] or ""), str(prow[4] or ""), str(prow[5] or ""), prow[6], None, flags))
        for r in conn.execute("SELECT id FROM modules ORDER BY id ASC").fetchall():
            mspec = _module_spec(conn, int(r[0]))
            if mspec:
                specs.append(mspec)
        like_clause = " OR ".join("id LIKE ?" for _ in ENTITY_PREFIXES)
        existing_ids = [
            str(r[0])
            for r in conn.execute(f"SELECT id FROM knowledge_docs WHERE {like_clause}", [p + "%" for p in ENTITY_PREFIXES]).fetchall()
        ]

    valid_ids = {sp[0]["id"] for sp in specs}
    vclient = _get_vclient(ctx) if encode_vectors else None
    updated = 0
    skipped = 0
    errors = 0
    enc_total = 0
    deg = None
    for sp in specs:
        try:
            changed, enc_n, d = _apply_spec(db_path, sp, vclient, encode_vectors)
            if changed:
                updated += 1
            else:
                skipped += 1
            enc_total += enc_n
            if d and not deg:
                deg = d
        except Exception as exc:  # noqa: BLE001 - continue batch and record error on doc
            errors += 1
            meta = dict(sp[0])
            meta["index_status"] = "error"
            meta["index_error"] = f"{type(exc).__name__}: {exc}"[:500]
            conn = engine.connect(db_path)
            try:
                index_writer.upsert_doc_row_tx(conn, meta)
                conn.commit()
            finally:
                conn.close()

    orphans = [did for did in existing_ids if did not in valid_ids]
    removed = index_writer.delete_docs_by_ids(db_path, orphans)
    return {
        "synced": updated + skipped,
        "updated": updated,
        "skipped": skipped,
        "removed": removed,
        "errors": errors,
        "encoded_vectors": enc_total,
        "degradation_reason": deg,
    }

"""Command handlers for records, progress, links, reorder and deletion."""

from __future__ import annotations

import sqlite3
from copy import deepcopy

from app.domain_common import clean_title, field_error, ident
from app.errors import AppError
from app.modules.records.domain import (
    reconcile_agendas_for_task,
    validate_link,
    validate_record,
)
from app.modules.records.domain.relations import link_endpoints
from app.modules.records.infrastructure.repository import (
    RECORD_KINDS,
    DbRecordContext,
    business_date_of,
    domain_snapshot,
    fts_body,
    fts_delete,
    fts_update,
    get_record_detail,
    insert_aggregate,
    link_dict_from_row,
    normalize_changes,
    replace_agenda_links,
    sync_progress,
    update_aggregate_fields,
    utc_now,
)


def _assert_kind(kind: str) -> None:
    if kind not in RECORD_KINDS:
        raise field_error("kind", "记录类型须为 task、risk 或 agenda")


def _normalize_progress_input(entries: list) -> list[dict]:
    if not isinstance(entries, list):
        raise field_error("progress", "须为进展数组")
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise field_error("progress", "进展须为对象")
        e = dict(entry)
        if "date" not in e and "entry_date" in e:
            e["date"] = e["entry_date"]
        out.append(e)
    return out


def _merge_progress(
    prev_progress: list[dict],
    changes: dict,
    progress_add: list | None,
    progress_update: list | None,
) -> list[dict]:
    if "progress" in changes and changes["progress"] is not None:
        merged = _normalize_progress_input(changes["progress"])
    else:
        merged = [deepcopy(p) for p in prev_progress]
    if progress_add:
        merged.extend(_normalize_progress_input(progress_add))
    if progress_update:
        by_id = {p.get("id"): idx for idx, p in enumerate(merged)}
        for entry in _normalize_progress_input(progress_update):
            eid = entry.get("id")
            if eid not in by_id:
                raise field_error("progress_update", f"进展 {eid} 不存在")
            idx = by_id[eid]
            merged[idx] = {**merged[idx], **entry}
    return merged


def _reconcile_linked_agendas(uow, task_id: int, task_after: dict, task_before: dict) -> list[int]:
    rows = uow.conn.execute(
        "SELECT record_id FROM agenda_details WHERE completion_task_id = ?", (task_id,)
    ).fetchall()
    if not rows:
        return []
    agendas = [
        {"id": int(r[0]), "completion_task_id": task_id, "status": "done", "task_ids": []}
        for r in rows
    ]
    reconciled = reconcile_agendas_for_task(agendas, task_after, task_before)
    updated_ids: list[int] = []
    for before_a, after_a in zip(agendas, reconciled):
        if after_a.get("completion_task_id") != before_a.get("completion_task_id") or (
            after_a.get("completion_task_pending") != before_a.get("completion_task_pending")
        ):
            aid = int(after_a["id"])
            uow.conn.execute(
                "UPDATE agenda_details SET completion_task_id = NULL, completion_task_pending = 1 "
                "WHERE record_id = ?",
                (aid,),
            )
            uow.conn.execute(
                "UPDATE records SET updated_at = ?, revision = COALESCE(revision, 1) + 1 WHERE id = ?",
                (utc_now(), aid),
            )
            uow.add_audit(
                "agenda.reconcile", "agenda", aid,
                {"completion_task_id": task_id},
                {"completion_task_id": None, "completion_task_pending": True},
            )
            updated_ids.append(aid)
    return updated_ids


def create_record(uow, kind: str, data: dict, acknowledgements: list | None = None) -> dict:
    return _create_record(uow, kind, data, acknowledgements, defer_assignment=False)


def create_imported_record(uow, kind: str, data: dict, acknowledgements: list | None = None) -> dict:
    return _create_record(uow, kind, data, acknowledgements, defer_assignment=True)


def _create_record(uow, kind: str, data: dict, acknowledgements: list | None, *, defer_assignment: bool) -> dict:
    _assert_kind(kind)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise field_error("data", "记录字段须为对象")
    norm = normalize_changes(kind, data)

    rctx = DbRecordContext(uow.conn, links=[])
    biz_date = business_date_of(uow.conn)
    r = validate_record(
        kind, norm, prev=None, ctx=rctx, business_date=biz_date,
        acknowledgements=acknowledgements, defer_assignment=defer_assignment,
    )

    explicit_id = norm.get("id")
    if explicit_id is not None:
        if not ident(explicit_id):
            raise field_error("id", "ID 须为正整数")
        uow.ensure_id_available(kind, explicit_id)
        exists = uow.conn.execute("SELECT 1 FROM records WHERE id = ?", (explicit_id,)).fetchone()
        if exists:
            raise AppError("id_conflict", "该 ID 已存在", 409, {"id": explicit_id})
        rid = explicit_id
        uow.conn.execute(
            "UPDATE id_alloc SET next_id = MAX(next_id, ?) WHERE kind = 'record'",
            (rid + 1,),
        )
    else:
        rid = uow.alloc_id(kind)

    now = utc_now()
    insert_aggregate(uow.conn, rid, kind, r, now)
    uow.touch()
    detail = get_record_detail(uow.conn, kind, rid)
    uow.add_audit("record.create", kind, rid, None, domain_snapshot(detail))
    uow.add_outbox("record.changed", {"action": "create", "kind": kind, "id": rid, "ids": [rid]})
    return detail


def update_record(
    uow,
    kind: str,
    record_id: int,
    changes: dict,
    progress_add: list | None = None,
    progress_update: list | None = None,
    acknowledgements: list | None = None,
) -> dict:
    if kind not in RECORD_KINDS:
        raise AppError("not_found", "记录类型不存在", 404)
    if not ident(record_id):
        raise AppError("not_found", "记录不存在", 404)
    prev_detail = get_record_detail(uow.conn, kind, record_id)
    if prev_detail is None:
        raise AppError("not_found", "记录不存在", 404)
    prev = domain_snapshot(prev_detail)
    norm_changes = normalize_changes(kind, changes)

    has_progress_change = (
        ("progress" in norm_changes and norm_changes["progress"] is not None)
        or bool(progress_add)
        or bool(progress_update)
    )
    data_for_validate = dict(norm_changes)
    if has_progress_change:
        data_for_validate["progress"] = _merge_progress(
            prev.get("progress") or [], norm_changes, progress_add, progress_update
        )

    out_links = [
        dict(r) for r in uow.conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id, type, progress_id "
            "FROM record_links WHERE src_kind = ? AND src_id = ?",
            (kind, record_id),
        )
    ]
    rctx = DbRecordContext(uow.conn, links=out_links)
    biz_date = business_date_of(uow.conn)
    r = validate_record(
        kind, data_for_validate, prev=prev, ctx=rctx, business_date=biz_date,
        acknowledgements=acknowledgements,
    )

    progress_changed = False
    if "progress" in r and r["progress"] is not None:
        progress_changed = sync_progress(
            uow.conn, record_id, prev.get("progress") or [], r["progress"]
        )
    agenda_links_changed = False
    if kind == "agenda":
        old_t, old_r = set(prev.get("task_ids") or []), set(prev.get("risk_ids") or [])
        new_t, new_r = set(r.get("task_ids") or []), set(r.get("risk_ids") or [])
        agenda_links_changed = (old_t != new_t) or (old_r != new_r)
        replace_agenda_links(uow.conn, record_id, r.get("task_ids") or [], r.get("risk_ids") or [])

    now = utc_now()
    changed_fields = update_aggregate_fields(
        uow.conn, record_id, kind, prev, r, now,
        touch=(progress_changed or agenda_links_changed),
    )
    fts_fields: dict = {}
    if r.get("title") != prev.get("title"):
        fts_fields["title"] = r.get("title")
    if r.get("owner") != prev.get("owner"):
        fts_fields["owner"] = r.get("owner")
    body_changed = (
        (kind == "task" and (r.get("detail") != prev.get("detail") or r.get("result") != prev.get("result")))
        or (kind == "risk" and r.get("desc") != prev.get("desc"))
        or (kind == "agenda" and (r.get("detail") != prev.get("detail") or r.get("conclusion") != prev.get("conclusion")))
    )
    if body_changed:
        fts_fields["body"] = fts_body(kind, r)
    if fts_fields:
        fts_update(uow.conn, record_id, fts_fields)
    if progress_changed and "progress" not in changed_fields:
        changed_fields.append("progress")
    if agenda_links_changed:
        if old_t != new_t and "task_ids" not in changed_fields:
            changed_fields.append("task_ids")
        if old_r != new_r and "risk_ids" not in changed_fields:
            changed_fields.append("risk_ids")

    touched_agendas: list[int] = []
    if kind == "task":
        touched_agendas = _reconcile_linked_agendas(uow, record_id, r, prev)

    if changed_fields:
        uow.touch()
        before_part = {k: prev.get(k) for k in changed_fields if k in prev}
        after_part = {k: r.get(k) for k in changed_fields if k in r}
        uow.add_audit("record.update", kind, record_id, before_part, after_part)
        uow.add_outbox(
            "record.changed",
            {
                "action": "update", "kind": kind, "id": record_id, "ids": [record_id],
                "fields": changed_fields,
            },
        )
    if touched_agendas:
        uow.touch()
        uow.add_outbox(
            "record.changed",
            {"action": "reconcile", "kind": "agenda", "ids": touched_agendas},
        )

    return {
        "item": get_record_detail(uow.conn, kind, record_id),
        "changed_fields": changed_fields,
    }


def _expand_ids_clause(ids: list[int]) -> str:
    return ",".join("?" for _ in ids)


def delete_records(
    uow,
    targets: list[tuple[str, int]],
    acknowledgements: list | None = None,
) -> dict:
    if not isinstance(targets, list):
        raise field_error("targets", "删除目标须为数组")
    seen: set[tuple[str, int]] = set()
    clean_targets: list[tuple[str, int]] = []
    for t in targets:
        if not isinstance(t, (tuple, list)) or len(t) != 2:
            raise field_error("targets", "删除目标须为 (kind, id)")
        kind, rid = t[0], t[1]
        _assert_kind(kind)
        if not ident(rid):
            raise field_error("id", "记录 ID 须为正整数")
        if (kind, rid) not in seen:
            seen.add((kind, rid))
            clean_targets.append((kind, int(rid)))
    if not clean_targets:
        return {"deleted": []}

    conn = uow.conn
    all_ids = sorted({rid for _, rid in clean_targets})
    marks = _expand_ids_clause(all_ids)
    rows = conn.execute(
        f"SELECT id, kind, title FROM records WHERE id IN ({marks})", all_ids
    ).fetchall()
    by_id = {int(r[0]): (str(r[1]), clean_title(str(r[2]))) for r in rows}
    for kind, rid in clean_targets:
        found = by_id.get(rid)
        if found is None or found[0] != kind:
            raise AppError("not_found", "待删除记录不存在", 404, {"kind": kind, "id": rid})

    conn.execute(
        f"DELETE FROM record_links WHERE src_id IN ({marks}) OR dst_id IN ({marks})",
        [*all_ids, *all_ids],
    )
    task_ids = [rid for k, rid in clean_targets if k == "task"]
    risk_ids = [rid for k, rid in clean_targets if k == "risk"]
    if task_ids:
        tmarks = _expand_ids_clause(task_ids)
        conn.execute(f"DELETE FROM agenda_task_links WHERE task_id IN ({tmarks})", task_ids)
    if risk_ids:
        rmarks = _expand_ids_clause(risk_ids)
        conn.execute(f"DELETE FROM agenda_risk_links WHERE risk_id IN ({rmarks})", risk_ids)
    fts_delete(conn, all_ids)
    conn.execute(f"DELETE FROM records WHERE id IN ({marks})", all_ids)
    uow.touch()

    deleted_list = []
    for kind, rid in clean_targets:
        label = by_id[rid][1]
        uow.add_tombstone(kind, rid, label)
        uow.add_audit("record.delete", kind, rid, {"kind": kind, "id": rid, "title": label}, None)
        deleted_list.append({"kind": kind, "id": rid})
    uow.add_outbox(
        "record.changed",
        {"action": "delete", "deleted": deleted_list, "ids": all_ids},
    )
    return {"deleted": deleted_list}


def create_link(uow, data: dict) -> dict:
    if not isinstance(data, dict):
        raise field_error("link", "关系须为对象")
    sk, si, dk, di = link_endpoints(data)
    existing = [
        dict(r) for r in uow.conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id, type, progress_id "
            "FROM record_links WHERE src_kind = ? AND src_id = ? AND dst_kind = ? AND dst_id = ?",
            (sk, si, dk, di),
        )
    ]
    rctx = DbRecordContext(uow.conn)
    normalized = validate_link(data, ctx=rctx, existing_links=existing)
    now = utc_now()
    try:
        cur = uow.conn.execute(
            "INSERT INTO record_links "
            "(src_kind, src_id, dst_kind, dst_id, type, progress_id, progress_key, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                normalized["src_kind"], normalized["src_id"],
                normalized["dst_kind"], normalized["dst_id"],
                normalized["type"], normalized["progress_id"], normalized["progress_key"], now,
            ),
        )
    except sqlite3.IntegrityError:
        raise field_error("type", "关系已存在或端点非法") from None
    uow.touch()
    link_id = int(cur.lastrowid)
    uow.add_audit("record_link.create", "record_link", link_id, None, normalized)
    uow.add_outbox(
        "record.changed",
        {"action": "link_create", "ids": [si, di], "link_id": link_id},
    )
    row = uow.conn.execute(
        "SELECT id, src_kind, src_id, dst_kind, dst_id, type, progress_id, created_at "
        "FROM record_links WHERE id = ?",
        (link_id,),
    ).fetchone()
    return link_dict_from_row(row)


def delete_link(uow, data: dict) -> None:
    if not isinstance(data, dict):
        raise field_error("link", "关系须为对象")
    conn = uow.conn
    rows: list = []
    cols = "id, src_kind, src_id, dst_kind, dst_id, type, progress_id"
    if type(data.get("id")) is int:
        rows = conn.execute(
            f"SELECT {cols} FROM record_links WHERE id = ?",
            (data["id"],),
        ).fetchall()
    else:
        sk, si, dk, di = link_endpoints(data)
        rtype = data.get("type")
        if rtype is not None:
            rows = conn.execute(
                f"SELECT {cols} FROM record_links "
                "WHERE src_kind = ? AND src_id = ? AND dst_kind = ? AND dst_id = ? AND type = ?",
                (sk, si, dk, di, rtype),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {cols} FROM record_links "
                "WHERE src_kind = ? AND src_id = ? AND dst_kind = ? AND dst_id = ?",
                (sk, si, dk, di),
            ).fetchall()
        if data.get("progress_id") is not None:
            pid = data["progress_id"]
            rows = [r for r in rows if r[6] == pid]
    if not rows:
        raise AppError("not_found", "关系不存在", 404)
    lids = [int(r[0]) for r in rows]
    marks = _expand_ids_clause(lids)
    conn.execute(f"DELETE FROM record_links WHERE id IN ({marks})", lids)
    uow.touch()
    for r in rows:
        uow.add_audit(
            "record_link.delete", "record_link", int(r[0]),
            {"src_kind": r[1], "src_id": r[2], "dst_kind": r[3], "dst_id": r[4], "type": r[5]},
            None,
        )
    uow.add_outbox("record.changed", {"action": "link_delete", "link_ids": lids})


def reorder_records(uow, kind: str, ids: list[int], parent_id: int | None = None) -> None:
    _assert_kind(kind)
    if not isinstance(ids, list) or any(not ident(i) for i in ids):
        raise field_error("ids", "ids 须为正整数数组")
    if len(set(ids)) != len(ids):
        raise field_error("ids", "ids 不可重复")
    if not ids:
        return
    conn = uow.conn
    marks = _expand_ids_clause(ids)
    count = int(conn.execute(
        f"SELECT COUNT(*) FROM records WHERE kind = ? AND id IN ({marks})", [kind, *ids]
    ).fetchone()[0])
    if count != len(ids):
        raise AppError("not_found", "部分排序记录不存在", 404)
    conn.executemany(
        "UPDATE records SET order_no = ? WHERE id = ? AND kind = ?",
        [(idx, uid, kind) for idx, uid in enumerate(ids)],
    )
    uow.touch()
    uow.add_audit("record.reorder", kind, parent_id or 0, None, {"ids": ids, "parent_id": parent_id})
    uow.add_outbox("record.changed", {"action": "reorder", "kind": kind, "ids": ids})

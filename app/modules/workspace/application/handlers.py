"""Workspace command handlers executed inside an open UnitOfWork transaction.

Every function mutates at most one workspace revision via UnitOfWork commit semantics.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.domain_common import field_error, ident
from app.errors import AppError
from app.modules.workspace.domain import (
    confirm_deletions,
    validate_module,
    validate_stage,
    validate_stakeholder,
)
from app.modules.workspace.infrastructure import repository as repo
from app.modules.workspace.queries import get_module, get_stage, list_modules, list_stages


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _check_new_id(uow, kind: str, table: str, data: dict, pool_kind: str) -> int:
    raw_id = data.get("id")
    if raw_id is not None:
        if not ident(raw_id):
            raise field_error("id", "ID 须为正整数")
        repo.reserve_explicit_id(uow, kind, raw_id, table)
        return raw_id
    uid = uow.alloc_id(pool_kind)
    uow.ensure_id_available(kind, uid)
    return uid


def _all_module_ids(conn) -> set[int]:
    return {int(r[0]) for r in conn.execute("SELECT id FROM modules WHERE kind = 'formal'").fetchall()}


def create_module(uow, data: dict) -> dict:
    r = validate_module(data)
    now = _now()
    mid = _check_new_id(uow, "module", "modules", data, "module")
    r["id"] = mid
    if "order_no" not in data or data.get("order_no") is None:
        r["order_no"] = repo.max_order_no(uow.conn, "modules") + 1
    repo.insert_module(uow, r, now)
    item = get_module(uow.conn, mid)
    uow.add_audit("create_module", "module", mid, None, item)
    uow.add_outbox("module.changed", {"ids": [mid]})
    return item


def update_module(uow, module_id: int, changes: dict) -> dict:
    if not ident(module_id):
        raise field_error("id", "ID 须为正整数")
    prev = get_module(uow.conn, module_id)
    formal = uow.conn.execute(
        "SELECT 1 FROM modules WHERE id = ? AND kind = 'formal' AND deleted = 0", (module_id,)
    ).fetchone()
    if prev is None or formal is None:
        raise AppError("not_found", "模块不存在", 404)
    r = validate_module(changes, prev=prev)
    repo.update_module_row(uow, module_id, r, _now())
    item = get_module(uow.conn, module_id)
    uow.add_audit("update_module", "module", module_id, prev, item)
    uow.add_outbox("module.changed", {"ids": [module_id]})
    return item


def _normalize_acks(acknowledgements: list | None, kind: str) -> list | None:
    if acknowledgements is None:
        return None
    if not isinstance(acknowledgements, list):
        raise field_error("acknowledgements", "确认须为对象列表")
    out = []
    for ack in acknowledgements:
        if not isinstance(ack, dict):
            raise field_error("acknowledgements", "确认项须为对象")
        item = dict(ack)
        item.setdefault("type", kind)
        out.append(item)
    return out


def _validate_target_ids(ids: list[int], existing_ids: list[int], kind_label: str) -> list[int]:
    if not isinstance(ids, list) or not ids:
        raise field_error("ids", "删除 ID 列表不能为空")
    for uid in ids:
        if not ident(uid):
            raise field_error("ids", f"{kind_label} ID 须为正整数")
    if len(set(ids)) != len(ids):
        raise field_error("ids", "删除 ID 不可重复")
    existing = set(existing_ids)
    missing = [uid for uid in ids if uid not in existing]
    if missing:
        raise AppError("not_found", f"{kind_label}不存在", 404, {"ids": missing})
    return list(ids)


def _execute_cascade(uow, mids: list[int], sids: list[int], target_rows: list[dict], command: str) -> dict:
    stage_rows = [
        dict(r)
        for r in uow.conn.execute(
            "SELECT id, name FROM stages WHERE id IN "
            "(SELECT value FROM json_each(?))",
            (json.dumps(sids),),
        ).fetchall()
    ] if sids else []
    stage_labels = {s["id"]: s["name"] for s in stage_rows}
    result = repo.cascade_delete_targets(uow, mids, sids)

    for r in result["requirements"]:
        uow.add_audit("delete_requirement", "requirement", r["id"], r, None)
    for m in mids:
        uow.add_tombstone("module", m)
    for s in sids:
        uow.add_tombstone("stage", s, stage_labels.get(s, ""))
    by_kind = {"task": 0, "risk": 0, "agenda": 0}
    for rec in result["records"]:
        uow.add_tombstone(rec["kind"], rec["id"], rec["title"])
        by_kind[rec["kind"]] = by_kind.get(rec["kind"], 0) + 1

    summary = {
        "modules": len(mids),
        "stages": len(sids),
        "records": len(result["records"]),
        "records_by_kind": by_kind,
        "requirements": len(result["requirements"]),
        "deleted_module_ids": mids,
        "deleted_stage_ids": sids,
    }
    uow.add_audit(command, target_rows[0]["kind"], ",".join(str(x) for x in mids or sids), None, summary)
    uow.add_outbox("module.changed", {"ids": mids[:200]})
    if result["records"]:
        uow.add_outbox("record.changed", {"ids": [r["id"] for r in result["records"][:200]]})
    if result["requirements"]:
        uow.add_outbox("requirement.changed", {"ids": []})
    return summary


def delete_modules(uow, ids: list[int], acknowledgements: list | None = None) -> dict:
    existing = [m["id"] for m in list_modules(uow.conn)]
    target_ids = _validate_target_ids(ids, existing, "模块")
    m_payload = json.dumps(target_ids)
    stages = repo.rows_as_dicts(
        uow.conn.execute(
            "SELECT id, module_id, name, stage_key FROM stages WHERE module_id IN "
            "(SELECT value FROM json_each(?))",
            (m_payload,),
        )
    )
    sids = [s["id"] for s in stages]
    modules = {m["id"]: m for m in list_modules(uow.conn) if m["id"] in set(target_ids)}

    plan_items = [
        {"kind": "module", "id": mid, "row": modules[mid], "parent_module_id": None}
        for mid in target_ids
    ] + [
        {
            "kind": "stage",
            "id": s["id"],
            "row": s,
            "parent_module_id": s["module_id"],
            "parent_deleted": True,
        }
        for s in stages
    ]
    try:
        confirm_deletions(plan_items, _normalize_acks(acknowledgements, "module"))
    except AppError as exc:
        if exc.code == "confirm_deletion":
            rec_count = uow.conn.execute(
                "SELECT COUNT(*) FROM records WHERE module_id IN (SELECT value FROM json_each(?)) "
                "OR stage_id IN (SELECT value FROM json_each(?))",
                (m_payload, json.dumps(sids)),
            ).fetchone()[0]
            details = dict(exc.details or {})
            details["summary"] = {"modules": len(target_ids), "stages": len(sids), "records": int(rec_count)}
            raise AppError(exc.code, exc.message, exc.http_status, details) from None
        raise

    return _execute_cascade(
        uow,
        target_ids,
        sids,
        [{"kind": "module"}],
        "delete_modules",
    )


def create_stage(uow, data: dict) -> dict:
    r = validate_stage(data, modules=_all_module_ids(uow.conn))
    now = _now()
    sid = _check_new_id(uow, "stage", "stages", data, "stage")
    r["id"] = sid
    if data.get("order_no") is None and "order_no" not in data:
        r["order_no"] = repo.max_order_no(uow.conn, "stages", "module_id = ?", (r["module_id"],)) + 1
    if "seq" not in data or data.get("seq") is None:
        r["seq"] = int(r["order_no"]) or 1
    repo.insert_stage(uow, r, now)
    item = get_stage(uow.conn, sid)
    uow.add_audit("create_stage", "stage", sid, None, item)
    uow.add_outbox("stage.changed", {"ids": [sid], "module_id": r["module_id"]})
    return item


def update_stage(uow, stage_id: int, changes: dict) -> dict:
    if not ident(stage_id):
        raise field_error("id", "ID 须为正整数")
    prev = get_stage(uow.conn, stage_id)
    if prev is None:
        raise AppError("not_found", "阶段不存在", 404)
    r = validate_stage(changes, prev=prev, modules=_all_module_ids(uow.conn))
    repo.update_stage_row(uow, stage_id, r, _now())
    item = get_stage(uow.conn, stage_id)
    uow.add_audit("update_stage", "stage", stage_id, prev, item)
    uow.add_outbox("stage.changed", {"ids": [stage_id], "module_id": r["module_id"]})
    return item


def delete_stages(uow, ids: list[int], acknowledgements: list | None = None) -> dict:
    all_stages = list_stages(uow.conn)
    existing = [s["id"] for s in all_stages]
    target_ids = _validate_target_ids(ids, existing, "阶段")
    selected = set(target_ids)
    plan_items = [
        {
            "kind": "stage",
            "id": s["id"],
            "row": s,
            "parent_module_id": s["module_id"],
        }
        for s in all_stages
        if s["id"] in selected
    ]
    try:
        confirm_deletions(plan_items, _normalize_acks(acknowledgements, "stage"))
    except AppError as exc:
        if exc.code == "confirm_deletion":
            rec_count = uow.conn.execute(
                "SELECT COUNT(*) FROM records WHERE stage_id IN (SELECT value FROM json_each(?))",
                (json.dumps(target_ids),),
            ).fetchone()[0]
            details = dict(exc.details or {})
            details["summary"] = {"stages": len(target_ids), "records": int(rec_count)}
            raise AppError(exc.code, exc.message, exc.http_status, details) from None
        raise

    return _execute_cascade(
        uow,
        [],
        target_ids,
        [{"kind": "stage"}],
        "delete_stages",
    )


def reorder_entities(uow, kind: str, ids: list[int], parent_id: int | None = None) -> None:
    if kind not in ("module", "stage", "task"):
        raise field_error("kind", "不支持的重排类型")
    if not isinstance(ids, list) or not all(ident(i) for i in ids):
        raise field_error("ids", "ids 须为正整数数组")
    if len(set(ids)) != len(ids):
        raise field_error("ids", "顺序集合不能包含重复 ID")
    if parent_id is not None and not ident(parent_id):
        raise field_error("parent_id", "parent_id 须为正整数")

    if kind == "module":
        scope_ids = [r[0] for r in uow.conn.execute("SELECT id FROM modules WHERE kind = 'formal'").fetchall()]
        if parent_id is not None:
            raise field_error("parent_id", "模块重排不支持 parent_id")
        table = "modules"
        where, params = "", ()
    elif kind == "stage":
        if parent_id is not None:
            exists = uow.conn.execute("SELECT 1 FROM modules WHERE id = ? AND kind = 'formal'", (parent_id,)).fetchone()
            if not exists:
                raise field_error("parent_id", "所属模块不存在")
            scope_ids = [
                r[0]
                for r in uow.conn.execute("SELECT id FROM stages WHERE module_id = ?", (parent_id,)).fetchall()
            ]
            where, params = "module_id = ?", (parent_id,)
        else:
            scope_ids = [r[0] for r in uow.conn.execute("SELECT id FROM stages").fetchall()]
            where, params = "", ()
        table = "stages"
    else:
        if parent_id is not None:
            stage_hit = uow.conn.execute("SELECT 1 FROM stages WHERE id = ?", (parent_id,)).fetchone()
            mod_hit = uow.conn.execute("SELECT 1 FROM modules WHERE id = ? AND kind = 'formal'", (parent_id,)).fetchone()
            if stage_hit:
                where, params = "kind = 'task' AND stage_id = ?", (parent_id,)
            elif mod_hit:
                where, params = "kind = 'task' AND module_id = ?", (parent_id,)
            else:
                raise field_error("parent_id", "所属阶段或模块不存在")
        else:
            where, params = "kind = 'task'", ()
        scope_ids = [
            r[0] for r in uow.conn.execute(f"SELECT id FROM records WHERE {where}", params).fetchall()
        ]
        table = "records"

    if set(ids) != set(scope_ids) or len(ids) != len(scope_ids):
        raise field_error("ids", "顺序须完整覆盖目标范围内所有 ID")

    for pos, uid in enumerate(ids, start=1):
        uow.execute(f"UPDATE {table} SET order_no = ? WHERE id = ?", (pos, uid))
    if kind == "task":
        uow.add_outbox("record.changed", {"ids": ids[:200]})
    elif kind == "module":
        uow.add_outbox("module.changed", {"ids": ids[:200]})
    else:
        uow.add_outbox("stage.changed", {"ids": ids[:200]})
    uow.add_audit("reorder", kind, ",".join(str(i) for i in ids[:50]), None, {"count": len(ids)})


def create_stakeholder(uow, data: dict) -> dict:
    r = validate_stakeholder(data)
    sid = _check_new_id(uow, "stakeholder", "stakeholders", data, "stakeholder")
    uow.execute(
        "INSERT INTO stakeholders (id, name, role, email, note, enabled) VALUES (?, ?, ?, ?, ?, ?)",
        (sid, r["name"], r["role"], r["email"], r["note"], int(r["enabled"])),
    )
    item = repo.get_stakeholder(uow.conn, sid)
    uow.add_audit("create_stakeholder", "stakeholder", sid, None, item)
    uow.add_outbox("stakeholder.changed", {"ids": [sid]})
    return item


def update_stakeholder(uow, stakeholder_id: int, changes: dict) -> dict:
    prev = repo.get_stakeholder(uow.conn, stakeholder_id)
    if prev is None:
        raise AppError("not_found", "干系人不存在", 404)
    r = validate_stakeholder(changes, prev=prev)
    uow.execute(
        "UPDATE stakeholders SET name = ?, role = ?, email = ?, note = ?, enabled = ? WHERE id = ?",
        (r["name"], r["role"], r["email"], r["note"], int(r["enabled"]), stakeholder_id),
    )
    item = repo.get_stakeholder(uow.conn, stakeholder_id)
    uow.add_audit("update_stakeholder", "stakeholder", stakeholder_id, prev, item)
    uow.add_outbox("stakeholder.changed", {"ids": [stakeholder_id]})
    return item


def delete_stakeholder(uow, stakeholder_id: int) -> None:
    prev = repo.get_stakeholder(uow.conn, stakeholder_id)
    if prev is None:
        raise AppError("not_found", "干系人不存在", 404)
    uow.execute("DELETE FROM stakeholders WHERE id = ?", (stakeholder_id,))
    uow.add_tombstone("stakeholder", stakeholder_id, prev["name"])
    uow.add_audit("delete_stakeholder", "stakeholder", stakeholder_id, prev, None)
    uow.add_outbox("stakeholder.changed", {"ids": [stakeholder_id]})

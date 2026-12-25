"""SQL persistence helpers for module, stage, stakeholder commands and cascades."""

from __future__ import annotations

import json
from typing import Any

from app.modules.workspace.queries import get_module, get_stage, list_modules, list_stages

STAKEHOLDER_COLUMNS = "id, name, role, email, note, enabled"


def rows_as_dicts(cur) -> list[dict[str, Any]]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def module_ids(conn) -> set[int]:
    return {int(r[0]) for r in conn.execute("SELECT id FROM modules WHERE kind = 'formal'").fetchall()}


def max_order_no(conn, table: str, where: str = "", params: tuple = ()) -> int:
    sql = f"SELECT COALESCE(MAX(order_no), 0) FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return int(conn.execute(sql, params).fetchone()[0])


def insert_module(uow, r: dict, now: str) -> None:
    extra = r.get("extra_json") if isinstance(r.get("extra_json"), str) else "{}"
    if "keyFeatures" in r:
        extra = json.dumps({**json.loads(extra), "keyFeatures": r["keyFeatures"]}, ensure_ascii=False)
    uow.execute(
        "INSERT INTO modules (id, project_id, code, name, source, note, order_no, archived, "
        "extra_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            r["id"], 1, r.get("code"), r["name"], r.get("source"), r.get("note"),
            int(r.get("order_no", 0)), int(r.get("archived", 0)),
            extra, now, now,
        ),
    )


def update_module_row(uow, mid: int, r: dict, now: str) -> None:
    features = json.dumps(r["keyFeatures"], ensure_ascii=False) if "keyFeatures" in r else None
    uow.execute(
        "UPDATE modules SET code = ?, name = ?, source = ?, note = ?, order_no = ?, "
        "archived = ?, updated_at = ?, extra_json = CASE WHEN ? IS NULL THEN extra_json "
        "ELSE json_set(extra_json, '$.keyFeatures', json(?)) END WHERE id = ?",
        (
            r.get("code"), r["name"], r.get("source"), r.get("note"),
            int(r.get("order_no", 0)), int(r.get("archived", 0)), now, features, features, mid,
        ),
    )


def insert_stage(uow, r: dict, now: str) -> None:
    uow.execute(
        "INSERT INTO stages (id, module_id, seq, stage_key, name, status, plan_start, plan_end, "
        "actual_start, actual_end, progress, next_action, note, actual_end_source, is_estimated, "
        "archived, order_no, extra_json, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)",
        (
            r["id"], r["module_id"], int(r.get("seq") or 1), r["stage_key"], r["name"], r["status"],
            r.get("plan_start") or None, r.get("plan_end") or None,
            r.get("actual_start") or None, r.get("actual_end") or None,
            r["progress"], r.get("next_action"), r.get("note"), r.get("actual_end_source"),
            int(r.get("is_estimated", 0)), int(r.get("archived", 0)),
            int(r.get("order_no", 0)), now, now,
        ),
    )


def update_stage_row(uow, sid: int, r: dict, now: str) -> None:
    uow.execute(
        "UPDATE stages SET module_id = ?, seq = ?, stage_key = ?, name = ?, status = ?, "
        "plan_start = ?, plan_end = ?, actual_start = ?, actual_end = ?, progress = ?, "
        "next_action = ?, note = ?, actual_end_source = ?, is_estimated = ?, archived = ?, "
        "order_no = ?, updated_at = ? WHERE id = ?",
        (
            r["module_id"], int(r.get("seq") or 1), r["stage_key"], r["name"], r["status"],
            r.get("plan_start") or None, r.get("plan_end") or None,
            r.get("actual_start") or None, r.get("actual_end") or None,
            r["progress"], r.get("next_action"), r.get("note"), r.get("actual_end_source"),
            int(r.get("is_estimated", 0)), int(r.get("archived", 0)),
            int(r.get("order_no", 0)), now, sid,
        ),
    )


def get_stakeholder(conn, sid: int) -> dict | None:
    cur = conn.execute(f"SELECT {STAKEHOLDER_COLUMNS} FROM stakeholders WHERE id = ?", (sid,))
    rows = rows_as_dicts(cur)
    return rows[0] if rows else None


def reserve_explicit_id(uow, kind: str, uid: int, table: str) -> None:
    uow.ensure_id_available(kind, uid)
    exists = uow.conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (uid,)).fetchone()
    if exists:
        from app.errors import AppError

        raise AppError("conflict", "该 ID 已存在", 409, {"kind": kind, "id": uid})
    uow.execute(
        "INSERT INTO id_alloc (kind, next_id) VALUES (?, ?) "
        "ON CONFLICT(kind) DO UPDATE SET next_id = MAX(next_id, excluded.next_id)",
        (kind, uid + 1),
    )


def cascade_delete_targets(uow, module_ids_list: list[int], stage_ids: list[int]) -> dict:
    conn = uow.conn
    mids = list(dict.fromkeys(module_ids_list))
    sids = list(dict.fromkeys(stage_ids))
    m_payload = json.dumps(mids)
    s_payload = json.dumps(sids)

    rec_rows = rows_as_dicts(
        conn.execute(
            f"SELECT id, kind, title FROM records WHERE "
            f"({'module_id IN (SELECT value FROM json_each(?))' if mids else '0'}) OR "
            f"({'stage_id IN (SELECT value FROM json_each(?))' if sids else '0'})",
            tuple(p for p, cond in ((m_payload, mids), (s_payload, sids)) if cond),
        )
    )
    rec_ids = [int(r["id"]) for r in rec_rows]
    r_payload = json.dumps(rec_ids)

    req_rows: list[dict] = []
    if mids:
        req_rows = rows_as_dicts(
            conn.execute(
                "SELECT * FROM requirements WHERE module_id IN (SELECT value FROM json_each(?))",
                (m_payload,),
            )
        )
        uow.execute(
            "DELETE FROM requirements WHERE module_id IN (SELECT value FROM json_each(?))",
            (m_payload,),
        )

    if rec_ids:
        uow.execute(
            "DELETE FROM record_links WHERE "
            "(src_kind IN ('task','risk','agenda') AND src_id IN (SELECT value FROM json_each(?))) "
            "OR (dst_kind IN ('task','risk','agenda') AND dst_id IN (SELECT value FROM json_each(?)))",
            (r_payload, r_payload),
        )
        uow.execute(
            "DELETE FROM record_fts WHERE rowid IN (SELECT value FROM json_each(?))",
            (r_payload,),
        )
        uow.execute(
            "DELETE FROM agenda_task_links WHERE task_id IN (SELECT value FROM json_each(?)) "
            "OR agenda_id IN (SELECT value FROM json_each(?))",
            (r_payload, r_payload),
        )
        uow.execute(
            "DELETE FROM agenda_risk_links WHERE risk_id IN (SELECT value FROM json_each(?)) "
            "OR agenda_id IN (SELECT value FROM json_each(?))",
            (r_payload, r_payload),
        )
        uow.execute("DELETE FROM records WHERE id IN (SELECT value FROM json_each(?))", (r_payload,))

    if sids:
        uow.execute("DELETE FROM stages WHERE id IN (SELECT value FROM json_each(?))", (s_payload,))
    if mids:
        uow.execute("DELETE FROM modules WHERE id IN (SELECT value FROM json_each(?))", (m_payload,))

    return {"records": rec_rows, "requirements": req_rows, "stages": sids, "modules": mids}

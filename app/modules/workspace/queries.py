"""Read-only workspace queries shared across modules (accept an open sqlite3 connection)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

MODULE_COLUMNS = (
    "id, project_id, code, name, source, note, order_no, archived, created_at, updated_at, "
    "CASE WHEN json_valid(extra_json) THEN CASE WHEN json_type(extra_json, '$.keyFeatures') = 'array' "
    "THEN json_extract(extra_json, '$.keyFeatures') END END AS features_json"
)
STAGE_COLUMNS = (
    "id, module_id, seq, stage_key, name, status, plan_start, plan_end, actual_start, actual_end, "
    "progress, next_action, note, actual_end_source, is_estimated, archived, order_no, created_at, updated_at"
)


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _module(row: dict) -> dict:
    raw = row.pop("features_json")
    if raw:
        row["keyFeatures"] = json.loads(raw)
    return row


def list_modules(conn: sqlite3.Connection, *, include_archived: bool = True) -> list[dict[str, Any]]:
    sql = f"SELECT {MODULE_COLUMNS} FROM modules WHERE kind = 'formal' AND deleted = 0"
    if not include_archived:
        sql += " AND archived = 0"
    sql += " ORDER BY order_no ASC, id ASC"
    return [_module(row) for row in _rows(conn, sql)]


def get_module(conn: sqlite3.Connection, module_id: int) -> dict[str, Any] | None:
    rows = _rows(conn, f"SELECT {MODULE_COLUMNS} FROM modules WHERE id = ?", (module_id,))
    return _module(rows[0]) if rows else None


def list_stages(
    conn: sqlite3.Connection,
    module_id: int | None = None,
    *,
    include_archived: bool = True,
) -> list[dict[str, Any]]:
    sql = f"SELECT {STAGE_COLUMNS} FROM stages"
    where: list[str] = []
    params: list[Any] = []
    if module_id is not None:
        where.append("module_id = ?")
        params.append(module_id)
    if not include_archived:
        where.append("archived = 0")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY module_id ASC, order_no ASC, seq ASC, id ASC"
    return _rows(conn, sql, tuple(params))


def get_stage(conn: sqlite3.Connection, stage_id: int) -> dict[str, Any] | None:
    rows = _rows(conn, f"SELECT {STAGE_COLUMNS} FROM stages WHERE id = ?", (stage_id,))
    return rows[0] if rows else None


def list_stakeholders(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _rows(
        conn,
        "SELECT id, name, role, email, note, enabled FROM stakeholders ORDER BY name ASC, id ASC",
    )


def modules_map(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    return {m["id"]: m for m in list_modules(conn)}


def stages_map(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    return {s["id"]: s for s in list_stages(conn)}


def module_tree(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    modules = list_modules(conn)
    stages = list_stages(conn)
    counts = {
        int(row[0]): (int(row[1]), int(row[2]))
        for row in conn.execute(
            "SELECT stage_id, COUNT(*), "
            "SUM(CASE WHEN (kind='task' AND status='done') OR (kind='risk' AND status IN ('resolved','ignored')) "
            "OR (kind='agenda' AND status='done') THEN 1 ELSE 0 END) "
            "FROM records WHERE stage_id IS NOT NULL GROUP BY stage_id"
        ).fetchall()
    }
    by_mod: dict[int, list[dict[str, Any]]] = {}
    for s in stages:
        total, closed = counts.get(s["id"], (0, 0))
        node = dict(s)
        node["total_count"] = total
        node["done_count"] = closed or 0
        by_mod.setdefault(s["module_id"], []).append(node)
    out: list[dict[str, Any]] = []
    for m in modules:
        node = dict(m)
        node["stages"] = by_mod.get(m["id"], [])
        node["total_count"] = sum(s["total_count"] for s in node["stages"])
        node["done_count"] = sum(s["done_count"] for s in node["stages"])
        out.append(node)
    return out

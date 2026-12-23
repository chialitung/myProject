"""Read-only requirement pool queries shared across contexts."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.domain_common import clean_title


def _progress_map(conn: sqlite3.Connection, req_ids: set[str] | None = None) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for rid, eid, entry_date, body in conn.execute(
        "SELECT requirement_id, id, entry_date, body FROM requirement_progress ORDER BY seq ASC"
    ).fetchall():
        if req_ids is not None and rid not in req_ids:
            continue
        out.setdefault(rid, []).append({"id": eid, "date": entry_date, "body": body})
    return out


def _row_to_item(row, progress_map: dict[str, list[dict]]) -> dict:
    rid = row[0]
    return {
        "id": rid,
        "title": clean_title(row[1]),
        "requester": row[2],
        "proposed_at": row[3],
        "description": row[4],
        "status": row[5],
        "version": row[6],
        "reason": row[7],
        "module_id": row[8],
        "progress": progress_map.get(rid, []),
    }


_SELECT_COLS = "id, title, requester, proposed_at, description, status, version, reason, module_id"


def list_requirements(
    conn: sqlite3.Connection,
    module_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    if module_id is not None:
        where.append("module_id = ?")
        params.append(module_id)
    if status is not None:
        where.append("status = ?")
        params.append(status)
    sql = f"SELECT {_SELECT_COLS} FROM requirements"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY proposed_at DESC, id ASC"
    cur = conn.execute(sql, tuple(params))
    rows = cur.fetchall()
    pmap = _progress_map(conn)
    return [_row_to_item(r, pmap) for r in rows]


def get_requirement(conn: sqlite3.Connection, requirement_id: str) -> dict | None:
    cur = conn.execute(f"SELECT {_SELECT_COLS} FROM requirements WHERE id = ?", (requirement_id,))
    row = cur.fetchone()
    if row is None:
        return None
    return _row_to_item(row, _progress_map(conn, {requirement_id}))


def list_requirement_links(conn: sqlite3.Connection, requirement_id: str | None = None) -> list[dict]:
    if requirement_id is not None:
        cur = conn.execute(
            "SELECT src_id, dst_id, type FROM requirement_links "
            "WHERE src_id = ? OR dst_id = ? ORDER BY rowid ASC",
            (requirement_id, requirement_id),
        )
    else:
        cur = conn.execute("SELECT src_id, dst_id, type FROM requirement_links ORDER BY rowid ASC")
    return [{"from": a, "to": b, "type": t} for a, b, t in cur.fetchall()]

"""Parameterized read queries, whitelist filters/sort, keyset cursors and facets."""

from __future__ import annotations

import base64
import binascii
import json
import sqlite3
from typing import Any

from app.domain_common import valid_date
from app.errors import AppError
from app.modules.records.domain.validators import AGENDA_TYPES
from app.modules.records.infrastructure.repository import (
    DETAIL_SELECT,
    RECORD_KINDS,
    business_date_of,
    project_summary_row,
)

SORT_COLUMNS = {
    "order_no": "r.order_no",
    "due_date": "r.due_date",
    "plan_start": "r.plan_start",
    "title": "r.title",
    "updated_at": "r.updated_at",
    "status": "r.status",
    "created_at": "r.created_at",
}
GROUP_COLUMNS = {
    "module": "r.module_id",
    "stage": "r.stage_id",
    "status": "r.status",
    "owner": "r.owner",
}
FACET_COLUMNS = {"status": "r.status", "kind": "r.kind", "owner": "r.owner", "module_id": "r.module_id"}


def fts_query_expr(q: str) -> str:
    return '"' + q.replace('"', '""') + '"'


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _int_param(value: Any) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_filters(params: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    values: list[Any] = []

    kind = params.get("kind")
    if kind is not None and str(kind).strip() != "":
        parts = [p.strip() for p in str(kind).split(",") if p.strip()]
        valid = [p for p in parts if p in RECORD_KINDS]
        if len(valid) == 1:
            clauses.append("r.kind = ?")
            values.append(valid[0])
        elif valid:
            marks = ",".join("?" for _ in valid)
            clauses.append(f"r.kind IN ({marks})")
            values.extend(valid)
        else:
            clauses.append("r.kind = ?")
            values.append(str(kind))

    agenda_type = params.get("agenda_type")
    if agenda_type is not None and str(agenda_type).strip() != "":
        parts = [p.strip() for p in str(agenda_type).split(",") if p.strip()]
        valid = [p for p in parts if p in AGENDA_TYPES]
        if valid:
            marks = ",".join("?" for _ in valid)
            clauses.append(f"r.id IN (SELECT record_id FROM agenda_details WHERE agenda_type IN ({marks}))")
            values.extend(valid)
        else:
            clauses.append("1 = 0")

    status = params.get("status")
    if status is not None and str(status).strip() != "":
        parts = [p.strip() for p in str(status).split(",") if p.strip()]
        if len(parts) == 1:
            clauses.append("r.status = ?")
            values.append(parts[0])
        elif parts:
            marks = ",".join("?" for _ in parts)
            clauses.append(f"r.status IN ({marks})")
            values.extend(parts)

    for key, col in (("module_id", "r.module_id"), ("stage_id", "r.stage_id")):
        v = _int_param(params.get(key))
        if v is not None:
            clauses.append(f"{col} = ?")
            values.append(v)

    owner = params.get("owner")
    if owner is not None and str(owner) != "":
        clauses.append("r.owner = ?")
        values.append(str(owner))

    need_info = params.get("need_info")
    if need_info is not None and str(need_info) != "":
        ni = _int_param(need_info)
        if ni in (0, 1):
            clauses.append("r.need_info = ?")
            values.append(ni)

    q = str(params.get("q") or "").strip()
    if q:
        if len(q) >= 3:
            clauses.append("r.id IN (SELECT rowid FROM record_fts WHERE record_fts MATCH ?)")
            values.append(fts_query_expr(q))
        else:
            clauses.append("r.title LIKE ? ESCAPE '\\'")
            values.append(f"%{escape_like(q)}%")

    date_from = params.get("date_from")
    if date_from and valid_date(str(date_from), allow_empty=False):
        clauses.append("r.due_date >= ?")
        values.append(str(date_from))
    date_to = params.get("date_to")
    if date_to and valid_date(str(date_to), allow_empty=False):
        clauses.append("r.due_date <= ?")
        values.append(str(date_to))

    archived = params.get("archived")
    if archived is not None and str(archived) != "":
        av = _int_param(archived)
        if av == 0:
            clauses.append("(COALESCE(m.archived, 0) = 0 AND COALESCE(s.archived, 0) = 0)")
        elif av == 1:
            clauses.append("(COALESCE(m.archived, 0) = 1 OR COALESCE(s.archived, 0) = 1)")

    where_sql = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where_sql, values


def encode_cursor(last_sort_value: Any, last_id: int) -> str:
    raw = json.dumps({"v": last_sort_value, "id": last_id}, ensure_ascii=False, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[Any, int]:
    try:
        raw = base64.urlsafe_b64decode(str(cursor).encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        raise AppError("bad_request", "无效的分页游标", 400) from None
    if not isinstance(payload, dict) or type(payload.get("id")) is not int:
        raise AppError("bad_request", "无效的分页游标", 400)
    return payload.get("v"), payload["id"]


def keyset_clause(sort_col: str, desc: bool, last_val: Any, last_id: int) -> tuple[str, list[Any]]:
    op = "<" if desc else ">"
    if last_val is None:
        if desc:
            return f"({sort_col} IS NULL AND r.id < ?)", [last_id]
        return f"((({sort_col} IS NULL) AND r.id > ?) OR {sort_col} IS NOT NULL)", [last_id]
    if desc:
        return (
            f"({sort_col} < ? OR ({sort_col} = ? AND r.id < ?) OR {sort_col} IS NULL)",
            [last_val, last_val, last_id],
        )
    return (
        f"({sort_col} > ? OR ({sort_col} = ? AND r.id > ?))",
        [last_val, last_val, last_id],
    )


def _sort_value(item: dict, sort_key: str) -> Any:
    return item.get(sort_key)


def query_records(conn: sqlite3.Connection, params: dict) -> dict:
    params = params or {}
    raw_limit = _int_param(params.get("limit"))
    limit = 50 if raw_limit is None else min(max(raw_limit, 1), 200)

    sort_key = str(params.get("sort") or "order_no").strip()
    sort_col = SORT_COLUMNS.get(sort_key)
    if sort_col is None:
        sort_key, sort_col = "order_no", SORT_COLUMNS["order_no"]
    order = str(params.get("order") or "asc").strip().lower()
    desc = order == "desc"
    direction = "DESC" if desc else "ASC"

    where_sql, values = build_filters(params)
    page_clauses: list[str] = []
    page_params = list(values)
    cursor = params.get("cursor")
    if cursor is not None and str(cursor) != "":
        last_val, last_id = decode_cursor(str(cursor))
        ks_sql, ks_params = keyset_clause(sort_col, desc, last_val, last_id)
        page_clauses.append(ks_sql)
        page_params.extend(ks_params)

    page_where = where_sql
    if page_clauses:
        page_where += (" AND " if where_sql else " WHERE ") + " AND ".join(page_clauses)

    sql = f"{DETAIL_SELECT}{page_where} ORDER BY {sort_col} {direction}, r.id {direction} LIMIT ?"
    rows = conn.execute(sql, [*page_params, limit + 1]).fetchall()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [project_summary_row(r) for r in page_rows]
    next_cursor = None
    if has_more and page_rows:
        last = items[-1]
        next_cursor = encode_cursor(_sort_value(last, sort_key), int(last["id"]))

    facets: dict[str, Any] = {}
    if _truthy(params.get("include_facets")):
        for name, col in FACET_COLUMNS.items():
            fsql = f"SELECT {col} AS k, COUNT(*) AS c FROM records r"
            fsql += " LEFT JOIN modules m ON m.id = r.module_id LEFT JOIN stages s ON s.id = r.stage_id"
            fsql += f"{where_sql} GROUP BY {col}"
            facets[name] = {
                (str(r[0]) if r[0] is not None else ""): int(r[1])
                for r in conn.execute(fsql, values)
            }

    result: dict[str, Any] = {
        "items": items,
        "page": {"next_cursor": next_cursor, "has_more": has_more},
        "facets": facets,
    }
    group_by = str(params.get("group_by") or "").strip().lower()
    if group_by and group_by != "none" and group_by in GROUP_COLUMNS:
        gcol = GROUP_COLUMNS[group_by]
        gsql = (
            f"SELECT {gcol} AS k, COUNT(*) AS c FROM records r "
            "LEFT JOIN modules m ON m.id = r.module_id LEFT JOIN stages s ON s.id = r.stage_id"
            f"{where_sql} GROUP BY {gcol} ORDER BY c DESC, {gcol} ASC"
        )
        result["groups"] = [{"key": r[0], "count": int(r[1])} for r in conn.execute(gsql, values)]
    return result


def record_stats(conn: sqlite3.Connection) -> dict:
    by_kind: dict[str, int] = {k: 0 for k in RECORD_KINDS}
    by_status: dict[str, int] = {}
    total = 0
    for kind, status, cnt in conn.execute(
        "SELECT kind, status, COUNT(*) FROM records GROUP BY kind, status"
    ):
        c = int(cnt)
        total += c
        by_kind[str(kind)] = by_kind.get(str(kind), 0) + c
        by_status[str(status)] = by_status.get(str(status), 0) + c
    today = business_date_of(conn)
    overdue = int(conn.execute(
        "SELECT COUNT(*) FROM records WHERE due_date IS NOT NULL AND due_date != '' AND due_date < ? "
        "AND NOT ((kind = 'task' AND status = 'done') "
        "OR (kind = 'risk' AND status IN ('resolved', 'ignored')) "
        "OR (kind = 'agenda' AND status = 'done'))",
        (today,),
    ).fetchone()[0])
    return {
        "total": total,
        "by_kind": by_kind,
        "by_status": by_status,
        "overdue_count": overdue,
        "doing_count": by_status.get("doing", 0),
    }

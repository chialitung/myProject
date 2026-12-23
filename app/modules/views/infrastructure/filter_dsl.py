"""Whitelist filter/sort compiler and keyset cursor helpers for record queries.

Column names and operators only come from fixed dictionaries. User values are always
bound parameters, so SQL strings in field/op/value positions cannot inject SQL.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from typing import Any

from app.domain_common import field_error

FILTER_FIELDS: dict[str, str] = {
    "kind": "r.kind",
    "status": "r.status",
    "module_id": "r.module_id",
    "stage_id": "r.stage_id",
    "owner": "r.owner",
    "due_date": "r.due_date",
    "plan_start": "r.plan_start",
    "need_info": "r.need_info",
    "archived": "(CASE WHEN COALESCE(s.archived, 0) = 1 OR COALESCE(m.archived, 0) = 1 THEN 1 ELSE 0 END)",
}
OPS = ("eq", "ne", "in", "not_in", "contains", "gte", "lte", "is_empty", "not_empty")
SORT_FIELDS: dict[str, str] = {
    "order_no": "r.order_no",
    "due_date": "r.due_date",
    "plan_end": "r.due_date",
    "title": "r.title",
    "updated_at": "r.updated_at",
    "status": "r.status",
}
MAX_LIMIT = 200


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _conditions_list(spec: Any) -> list:
    if spec is None:
        return []
    if isinstance(spec, Mapping):
        if "field" in spec:
            return [spec]
        if "filters" in spec:
            inner = spec["filters"]
            if not isinstance(inner, list):
                raise field_error("filter", "filters 须为数组")
            return inner
        out = []
        for field, val in spec.items():
            if isinstance(val, Mapping):
                out.append({"field": field, **val})
            else:
                out.append({"field": field, "op": "eq", "value": val})
        return out
    if isinstance(spec, list):
        return spec
    raise field_error("filter", "filter 须为条件对象或数组")


def compile_filter(spec: Any) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for cond in _conditions_list(spec):
        if not isinstance(cond, Mapping):
            raise field_error("filter", "筛选条件须为对象")
        field = cond.get("field")
        op = cond.get("op", "eq")
        if not isinstance(field, str) or field not in FILTER_FIELDS:
            raise field_error("filter.field", f"不支持的筛选字段: {field}")
        if not isinstance(op, str) or op not in OPS:
            raise field_error("filter.op", f"不支持的筛选操作符: {op}")
        col = FILTER_FIELDS[field]
        value = cond.get("value")

        if op in ("eq", "ne"):
            if value is None:
                clauses.append(f"{col} IS NULL" if op == "eq" else f"{col} IS NOT NULL")
            else:
                clauses.append(f"{col} = ?" if op == "eq" else f"{col} != ?")
                params.append(value)
        elif op in ("in", "not_in"):
            if not isinstance(value, (list, tuple)):
                raise field_error("filter.value", "in/not_in 的值须为数组")
            if len(value) > 2000:
                raise field_error("filter.value", "in/not_in 数组过长")
            if not value:
                clauses.append("1 = 0" if op == "in" else "1 = 1")
            else:
                marks = ",".join("?" for _ in value)
                clauses.append(f"{col} {'IN' if op == 'in' else 'NOT IN'} ({marks})")
                params.extend(value)
        elif op == "contains":
            if not isinstance(value, str):
                raise field_error("filter.value", "contains 的值须为字符串")
            clauses.append(f"CAST({col} AS TEXT) LIKE ? ESCAPE '\\'")
            params.append(f"%{escape_like(value)}%")
        elif op == "gte":
            clauses.append(f"{col} >= ?")
            params.append(value)
        elif op == "lte":
            clauses.append(f"{col} <= ?")
            params.append(value)
        elif op == "is_empty":
            clauses.append(f"({col} IS NULL OR CAST({col} AS TEXT) = '')")
        elif op == "not_empty":
            clauses.append(f"({col} IS NOT NULL AND CAST({col} AS TEXT) <> '')")
    return (" AND ".join(clauses), params)


def compile_sort(sort: str = "order_no", direction: str = "asc") -> str:
    if not isinstance(sort, str) or sort not in SORT_FIELDS:
        raise field_error("sort", f"不支持的排序字段: {sort}")
    if not isinstance(direction, str) or direction.lower() not in ("asc", "desc"):
        raise field_error("direction", "排序方向须为 asc 或 desc")
    col = SORT_FIELDS[sort]
    d = direction.upper()
    return f"{col} {d}, r.id {d}"


def encode_cursor(last_sort_value: Any, last_id: int) -> str:
    raw = json.dumps({"last_sort_value": last_sort_value, "last_id": last_id}, ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(token: str) -> tuple[Any, int]:
    if not isinstance(token, str) or not token or len(token) > 2048:
        raise field_error("cursor", "无效的分页游标")
    try:
        pad = "=" * (-len(token) % 4)
        obj = json.loads(base64.urlsafe_b64decode((token + pad).encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeError):
        raise field_error("cursor", "无效的分页游标") from None
    if not isinstance(obj, dict) or "last_sort_value" not in obj or type(obj.get("last_id")) is not int:
        raise field_error("cursor", "无效的分页游标")
    return obj["last_sort_value"], obj["last_id"]


def cursor_condition(sort: str, direction: str, cursor: str | None) -> tuple[str, list[Any]]:
    if cursor is None or cursor == "":
        return "", []
    if sort not in SORT_FIELDS:
        raise field_error("sort", f"不支持的排序字段: {sort}")
    val, last_id = decode_cursor(cursor)
    col = SORT_FIELDS[sort]
    cmp_op = ">" if direction.lower() == "asc" else "<"
    return f"({col} {cmp_op} ? OR ({col} = ? AND r.id {cmp_op} ?))", [val, val, last_id]


def build_records_query(
    *,
    filter_spec: Any = None,
    sort: str = "order_no",
    direction: str = "asc",
    cursor: str | None = None,
    limit: int = 50,
) -> tuple[str, list[Any], str]:
    limit = max(1, min(int(limit), MAX_LIMIT))
    where_sql, params = compile_filter(filter_spec)
    c_sql, c_params = cursor_condition(sort, direction, cursor)
    parts = [p for p in (where_sql, c_sql) if p]
    where = ("WHERE " + " AND ".join(parts)) if parts else ""
    order_sql = compile_sort(sort, direction)
    sql = (
        "SELECT r.* FROM records r "
        "LEFT JOIN stages s ON s.id = r.stage_id "
        "LEFT JOIN modules m ON m.id = r.module_id "
        f"{where} ORDER BY {order_sql} LIMIT ?"
    )
    return sql, [*params, *c_params, limit + 1], direction.lower()

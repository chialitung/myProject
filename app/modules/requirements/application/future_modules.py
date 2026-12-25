"""Future module command and query helpers running inside a UnitOfWork or connection."""

from __future__ import annotations

from datetime import UTC, datetime

from app.domain_common import field_error
from app.errors import AppError

_ITEM_SELECT = "id, name, deleted"


def _row(row) -> dict:
    return {"id": int(row[0]), "name": str(row[1]), "deleted": bool(row[2])}


def _clean_name(value) -> str:
    if not isinstance(value, str):
        raise field_error("name", "模块名称须为文本")
    name = value.strip()
    if not (1 <= len(name) <= 100):
        raise field_error("name", "模块名称长度须为 1–100 个字符")
    return name


def _check_unique_name(conn, name: str, exclude_id: int | None = None) -> None:
    sql = "SELECT 1 FROM modules WHERE kind = 'future' AND deleted = 0 AND name = ? COLLATE NOCASE"
    params: tuple = (name,)
    if exclude_id is not None:
        sql += " AND id != ?"
        params = (name, exclude_id)
    if conn.execute(sql, params).fetchone() is not None:
        raise field_error("name", "同名未来模块已存在")


def _get_active_future(conn, module_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {_ITEM_SELECT} FROM modules WHERE id = ? AND kind = 'future' AND deleted = 0",
        (module_id,),
    ).fetchone()
    return _row(row) if row is not None else None


def list_future_modules(conn) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_ITEM_SELECT} FROM modules WHERE kind = 'future' "
        "ORDER BY deleted ASC, order_no ASC, id ASC"
    ).fetchall()
    return [_row(r) for r in rows]


def create_future_module(uow, body: dict) -> dict:
    name = _clean_name(body.get("name") if isinstance(body, dict) else None)
    _check_unique_name(uow.conn, name)
    mid = uow.alloc_id("module")
    uow.ensure_id_available("module", mid)
    now = datetime.now(UTC).isoformat()
    max_order = int(
        uow.conn.execute("SELECT COALESCE(MAX(order_no), 0) FROM modules").fetchone()[0]
    )
    uow.execute(
        "INSERT INTO modules (id, project_id, name, order_no, kind, deleted, created_at, updated_at) "
        "VALUES (?, 1, ?, ?, 'future', 0, ?, ?)",
        (mid, name, max_order + 1, now, now),
    )
    item = _get_active_future(uow.conn, mid)
    uow.add_audit("create_future_module", "future_module", mid, None, item)
    uow.add_outbox("future_module.changed", {"ids": [mid]})
    return item


def update_future_module(uow, module_id: int, body: dict) -> dict:
    prev = _get_active_future(uow.conn, module_id)
    if prev is None:
        raise AppError("not_found", "未来模块不存在", 404)
    changes = body.get("changes") if isinstance(body.get("changes"), dict) else body
    name = _clean_name(changes.get("name") if isinstance(changes, dict) else None)
    _check_unique_name(uow.conn, name, exclude_id=module_id)
    now = datetime.now(UTC).isoformat()
    uow.execute(
        "UPDATE modules SET name = ?, updated_at = ? WHERE id = ? AND kind = 'future' AND deleted = 0",
        (name, now, module_id),
    )
    item = _get_active_future(uow.conn, module_id)
    uow.add_audit("update_future_module", "future_module", module_id, prev, item)
    uow.add_outbox("future_module.changed", {"ids": [module_id]})
    return item


def delete_future_module(uow, module_id: int) -> dict:
    prev = _get_active_future(uow.conn, module_id)
    if prev is None:
        raise AppError("not_found", "未来模块不存在", 404)
    now = datetime.now(UTC).isoformat()
    uow.execute(
        "UPDATE modules SET deleted = 1, updated_at = ? WHERE id = ? AND kind = 'future' AND deleted = 0",
        (now, module_id),
    )
    uow.add_audit("delete_future_module", "future_module", module_id, prev, {"id": module_id, "deleted": True})
    uow.add_outbox("future_module.changed", {"ids": [module_id]})
    return {"id": module_id, "deleted": True}

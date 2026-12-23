"""Saved view CRUD command handlers."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from collections.abc import Mapping

from app.domain_common import bool01, field_error, nonempty
from app.errors import AppError
from app.modules.views import queries as vq

MAX_CONFIG_BYTES = 64 * 1024


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _validate_config(config) -> str:
    if config is None:
        raise field_error("config", "视图配置不能为空")
    try:
        raw = json.dumps(config, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        raise field_error("config", "视图配置须可 JSON 序列化") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise field_error("config", "视图配置序列化后不能超过 64KB")
    return raw.decode("utf-8")


def create_view(uow, data: dict) -> dict:
    if not isinstance(data, Mapping):
        raise field_error("$", "请求体须为对象")
    name = data.get("name")
    view_kind = data.get("view_kind")
    if not nonempty(name) or len(name) > 200:
        raise field_error("name", "视图名称不能为空且不超过 200 字符")
    if view_kind not in vq.VIEW_KINDS:
        raise field_error("view_kind", "未知的视图类型")
    config_json = _validate_config(data.get("config"))
    is_default = data.get("is_default", 0)
    if not bool01(is_default):
        raise field_error("is_default", "is_default 须为布尔值或 0、1")
    is_default = int(is_default)

    vid = uuid.uuid4().hex
    now = _now()
    if is_default:
        uow.execute("UPDATE saved_views SET is_default = 0 WHERE view_kind = ?", (view_kind,))
    uow.execute(
        "INSERT INTO saved_views (id, name, view_kind, config_json, is_default, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (vid, name.strip(), view_kind, config_json, is_default, now),
    )
    item = vq.get_saved_view(uow.conn, vid)
    uow.add_audit("create_view", "saved_view", vid, None, item)
    uow.add_outbox("view.changed", {"ids": [vid]})
    return item


def update_view(uow, view_id: str, changes: dict) -> dict:
    if not isinstance(changes, Mapping):
        raise field_error("$", "请求体须为对象")
    prev = vq.get_saved_view(uow.conn, view_id)
    if prev is None:
        raise AppError("not_found", "保存视图不存在", 404)

    name = changes.get("name", prev["name"])
    view_kind = changes.get("view_kind", prev["view_kind"])
    if not nonempty(name) or len(name) > 200:
        raise field_error("name", "视图名称不能为空且不超过 200 字符")
    if view_kind not in vq.VIEW_KINDS:
        raise field_error("view_kind", "未知的视图类型")
    config = changes["config"] if "config" in changes else prev["config"]
    config_json = _validate_config(config)
    is_default = changes.get("is_default", prev["is_default"])
    if not bool01(is_default):
        raise field_error("is_default", "is_default 须为布尔值或 0、1")
    is_default = int(is_default)

    if is_default:
        uow.execute(
            "UPDATE saved_views SET is_default = 0 WHERE view_kind = ? AND id != ?",
            (view_kind, view_id),
        )
    uow.execute(
        "UPDATE saved_views SET name = ?, view_kind = ?, config_json = ?, is_default = ?, updated_at = ? "
        "WHERE id = ?",
        (name.strip(), view_kind, config_json, is_default, _now(), view_id),
    )
    item = vq.get_saved_view(uow.conn, view_id)
    uow.add_audit("update_view", "saved_view", view_id, prev, item)
    uow.add_outbox("view.changed", {"ids": [view_id]})
    return item


def delete_view(uow, view_id: str) -> dict:
    prev = vq.get_saved_view(uow.conn, view_id)
    if prev is None:
        raise AppError("not_found", "保存视图不存在", 404)
    uow.execute("DELETE FROM saved_views WHERE id = ?", (view_id,))
    uow.add_audit("delete_view", "saved_view", view_id, prev, None)
    uow.add_outbox("view.changed", {"ids": [view_id], "deleted": True})
    return {"id": view_id, "deleted": True}

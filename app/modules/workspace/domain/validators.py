"""Pure validators for project, module, stage and stakeholder aggregates."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from app.domain_common import (
    STAGE_KEYS,
    STAGE_NAMES,
    bool01,
    check_date_field,
    check_range,
    check_str_field,
    field_error,
    ident,
    nonempty,
)

STAGE_STATUSES = ("not_started", "in_progress", "done", "blocked", "na")


def merge_patch(prev: dict | None, data: Mapping[str, Any]) -> dict:
    if not isinstance(data, Mapping):
        raise field_error("$", "须为对象")
    base = deepcopy(prev) if prev is not None else {}
    base.update(deepcopy(dict(data)))
    if prev is not None and "id" in data and data["id"] != prev.get("id"):
        raise field_error("id", "不能更改记录 ID")
    return base


def _exists(collection: Any, uid: int) -> bool:
    if collection is None:
        return True
    if isinstance(collection, Mapping):
        if uid in collection:
            return True
        return any(isinstance(v, Mapping) and v.get("id") == uid for v in collection.values())
    if isinstance(collection, (set, frozenset, list, tuple)):
        return any(
            (item.get("id") == uid if isinstance(item, Mapping) else item == uid)
            for item in collection
        )
    return False


def _bool_field(r: dict, field: str, default: int) -> None:
    value = r.get(field, default)
    if not bool01(value):
        raise field_error(field, "须为布尔值或 0、1")
    r[field] = int(value)


def validate_project(data: Mapping[str, Any], *, prev: dict | None = None) -> dict:
    r = merge_patch(prev, data)
    uid = r.get("id", 1)
    if not ident(uid) or uid != 1:
        raise field_error("id", "仅支持项目 1")
    r["id"] = 1
    if not nonempty(r.get("name")):
        raise field_error("name", "缺少名称")
    for f in ("name", "description", "status", "timezone"):
        check_str_field(r, f)
    r.setdefault("description", "")
    r.setdefault("status", "in_progress")
    r.setdefault("timezone", "UTC")
    for f in ("start_date", "end_date"):
        check_date_field(r, f)
    check_range(r.get("start_date"), r.get("end_date"), "start_date")
    return r


def validate_module(
    data: Mapping[str, Any], *, prev: dict | None = None, modules: Any = None
) -> dict:
    r = merge_patch(prev, data)
    if "id" in r and r["id"] is not None and not ident(r["id"]):
        raise field_error("id", "ID 须为正整数")
    pid = r.get("project_id", 1)
    if not ident(pid) or pid != 1:
        raise field_error("project_id", "仅支持项目 1")
    r["project_id"] = 1
    if not nonempty(r.get("name")):
        raise field_error("name", "缺少名称")
    if prev is None and "extra_json" in data:
        try:
            extra = json.loads(data["extra_json"])
        except (TypeError, ValueError):
            extra = None
        if not isinstance(extra, dict):
            raise field_error("extra_json", "模块扩展信息须为 JSON 对象")
        if "keyFeatures" in extra:
            r["keyFeatures"] = extra["keyFeatures"]
    if "keyFeatures" in r:
        points = r["keyFeatures"]
        if not isinstance(points, list) or any(
            not isinstance(point, str) or "\n" in point or "\r" in point for point in points
        ):
            raise field_error("keyFeatures", "关键功能须为单行文本列表")
        r["keyFeatures"] = [point.strip() for point in points if point.strip()]
    for f in ("code", "name", "source", "note"):
        check_str_field(r, f)
    for f in ("order_no",):
        if r.get(f) is not None and type(r[f]) is not int:
            raise field_error(f, "须为整数")
    r.setdefault("order_no", 0)
    _bool_field(r, "archived", 0)
    return r


def validate_stage(
    data: Mapping[str, Any], *, prev: dict | None = None, modules: Any = None
) -> dict:
    r = merge_patch(prev, data)
    if "id" in r and r["id"] is not None and not ident(r["id"]):
        raise field_error("id", "ID 须为正整数")
    if r.get("stage_key") not in STAGE_KEYS:
        raise field_error("stage_key", "未知阶段类型")
    mid = r.get("module_id")
    if not ident(mid):
        raise field_error("module_id", "缺少所属模块")
    if modules is not None and not _exists(modules, mid):
        raise field_error("module_id", "所属模块不存在")
    if r.get("name") in (None, ""):
        r["name"] = STAGE_NAMES[r["stage_key"]]
    for f in ("name", "next_action", "note", "actual_end_source"):
        check_str_field(r, f)
    if r.get("status", "not_started") not in STAGE_STATUSES:
        raise field_error("status", "未知状态")
    r["status"] = r.get("status", "not_started")
    progress = r.get("progress", 0)
    if type(progress) not in (int, float) or not math.isfinite(progress) or not 0 <= progress <= 100:
        raise field_error("progress", "进度须在 0 到 100 之间")
    r["progress"] = progress
    for f in ("order_no", "seq"):
        if r.get(f) is not None and type(r[f]) is not int:
            raise field_error(f, "须为整数")
    for f in ("plan_start", "plan_end", "actual_start", "actual_end", "due_date"):
        if f in r:
            check_date_field(r, f)
    check_range(r.get("plan_start"), r.get("plan_end"), "plan_start")
    check_range(r.get("actual_start"), r.get("actual_end"), "actual_start")
    check_range(r.get("plan_start"), r.get("due_date"), "plan_start")
    _bool_field(r, "archived", 0)
    _bool_field(r, "is_estimated", 0)

    dates = (r.get("plan_start") or None, r.get("plan_end") or None)
    if prev is None:
        if not all(dates):
            raise field_error("plan_start", "新增阶段须填写完整排期；编辑时可同时清空")
    else:
        prev_dates = (prev.get("plan_start") or None, prev.get("plan_end") or None)
        if dates != prev_dates:
            if not (all(dates) or not any(dates)):
                raise field_error("plan_start", "新增阶段须填写完整排期；编辑时可同时清空")
            r["is_estimated"] = 0
    return r


def validate_stakeholder(data: Mapping[str, Any], *, prev: dict | None = None) -> dict:
    r = merge_patch(prev, data)
    if "id" in r and r["id"] is not None and not ident(r["id"]):
        raise field_error("id", "ID 须为正整数")
    if not nonempty(r.get("name")):
        raise field_error("name", "缺少名称")
    for f in ("role", "email", "note"):
        r.setdefault(f, "")
        if r[f] is None:
            r[f] = ""
        if not isinstance(r[f], str):
            raise field_error(f, "须为文字")
    if r["note"] == "[]":
        r["note"] = ""
    _bool_field(r, "enabled", 1)
    return r


def check_tombstone(tombstones: Iterable | Mapping, kind: str, entity_id: int) -> None:
    from app.errors import AppError

    hit = False
    if isinstance(tombstones, Mapping):
        hit = (kind, entity_id) in tombstones
    else:
        for item in tombstones:
            if isinstance(item, Mapping):
                if item.get("kind") == kind and item.get("entity_id", item.get("id")) == entity_id:
                    hit = True
                    break
            elif isinstance(item, (tuple, list)) and len(item) == 2 and tuple(item) == (kind, entity_id):
                hit = True
                break
    if hit:
        raise AppError("retired_id", "不能复用已删除的 ID", 409, {"kind": kind, "id": entity_id})

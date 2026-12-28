"""Pure requirement pool domain rules (plan section 4.2, snake_case fields)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
from typing import Any

from app.domain_common import MAX_ROWS, clean_title, field_error, ident, nonempty, valid_date

FIELDS = frozenset(
    {
        "id",
        "title",
        "requester",
        "proposed_at",
        "description",
        "status",
        "version",
        "reason",
        "module_id",
        "progress",
    }
)
TYPES = ("contains", "depends", "evolves", "replaces", "duplicate")
STATUSES = ("review", "scheduled", "deferred", "discarded")

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def _valid_proposed(value: Any) -> bool:
    if not isinstance(value, str) or len(value) < 10:
        return False
    day = value[:10]
    if not valid_date(day, allow_empty=False):
        return False
    if len(value) == 10:
        return True
    if len(value) < 16 or value[10] not in ("T", " "):
        return False
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        return False


def _module_known(module_ids: Any, mid: int) -> bool:
    if module_ids is None:
        return True
    if isinstance(module_ids, Mapping):
        if mid in module_ids:
            return True
        return any(isinstance(v, Mapping) and v.get("id") == mid for v in module_ids.values())
    if isinstance(module_ids, (set, frozenset, list, tuple)):
        for item in module_ids:
            if (item.get("id") == mid) if isinstance(item, Mapping) else (item == mid):
                return True
        return False
    return False


def _validate_progress(entries: Any) -> list[dict]:
    if not isinstance(entries, list) or not (1 <= len(entries) <= MAX_ROWS):
        raise field_error("progress", "须保留初版进展")
    out: list[dict] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        loc = f"progress[{i}]"
        if not isinstance(entry, dict):
            raise field_error(loc, "进展须为对象")
        if not {"id", "date", "body"}.issubset(entry.keys()):
            raise field_error(loc, "进展须包含 id、date、body")
        eid = entry.get("id")
        if not valid_id(eid) or eid in seen:
            raise field_error(f"{loc}.id", "进展编号无效或重复")
        if i == 0 and eid != "initial":
            raise field_error(f"{loc}.id", "首条进展编号必须为 initial")
        seen.add(eid)
        if not valid_date(entry.get("date"), allow_empty=False):
            raise field_error(f"{loc}.date", "日期必须是真实的 YYYY-MM-DD")
        if not nonempty(entry.get("body")):
            raise field_error(f"{loc}.body", "进展内容不能为空")
        out.append({"id": eid, "date": entry["date"], "body": entry["body"]})
    return out


def validate_item(
    item: Mapping[str, Any],
    prev: Mapping[str, Any] | None = None,
    create: bool = False,
    module_ids: Any = None,
) -> dict:
    if not isinstance(item, Mapping):
        raise field_error("item", "需求须为对象")
    extra = set(item.keys()) - FIELDS
    if extra:
        raise field_error(sorted(extra)[0], "未知需求字段")

    base: dict[str, Any] = dict(prev) if prev is not None and not create else {}
    merged = {**base, **item}
    uid = merged.get("id")
    if not valid_id(uid):
        raise field_error("id", "需求编号须为 1–64 位字母、数字、下划线或短横线")
    if prev is not None and not create and uid != prev.get("id"):
        raise field_error("id", "不能更改需求编号")

    mid = merged.get("module_id")
    if mid is not None and (not ident(mid) or not _module_known(module_ids, mid)):
        raise field_error("module_id", "请选择有效的所属模块")

    if isinstance(merged.get("title"), str):
        merged["title"] = clean_title(merged["title"])
    requester = merged.get("requester")
    if requester is not None and not isinstance(requester, str):
        raise field_error("requester", "提出人须为文本")
    merged["requester"] = (requester or "").strip()
    for f in ("title", "description"):
        if not nonempty(merged.get(f)):
            raise field_error(f, {"title": "请填写需求标题", "description": "请填写需求描述"}[f])
    for f in ("version", "reason"):
        if merged.get(f) is None and f not in item and f not in base:
            merged[f] = ""
        if not isinstance(merged.get(f), str):
            raise field_error(f, "需求字段须为文本")
    merged["version"] = merged.get("version") or ""
    merged["reason"] = merged.get("reason") or ""

    if not _valid_proposed(merged.get("proposed_at")):
        raise field_error("proposed_at", "请填写有效的提出日期")
    proposed_day = merged["proposed_at"][:10]

    status = merged.get("status")
    if status not in STATUSES:
        raise field_error("status", "需求状态无效")
    if status == "scheduled" and not merged["version"].strip():
        raise field_error("version", "请填写目标版本")
    if status != "scheduled" and merged["version"]:
        raise field_error("version", "当前状态不适用该字段")
    if status == "discarded" and not merged["reason"].strip():
        raise field_error("reason", "请填写废弃原因")
    if status != "discarded" and merged["reason"]:
        raise field_error("reason", "当前状态不适用该字段")

    if create:
        client_progress = item.get("progress")
        if client_progress is not None and client_progress != [] and client_progress != "":
            raise field_error("progress", "初版由系统创建")
        progress = [{"id": "initial", "date": proposed_day, "body": merged["description"]}]
    else:
        progress = _validate_progress(merged.get("progress"))

    return {
        "id": uid,
        "title": merged["title"],
        "requester": merged["requester"],
        "proposed_at": proposed_day,
        "description": merged["description"],
        "status": status,
        "version": merged["version"],
        "reason": merged["reason"],
        "module_id": mid,
        "progress": progress,
    }


def validate_pool(items: list, links: list, module_ids: Any = None) -> dict:
    if not isinstance(items, list) or len(items) > MAX_ROWS:
        raise field_error("items", "需求列表无效")
    if not isinstance(links, list) or len(links) > MAX_ROWS:
        raise field_error("links", "需求关系列表无效")

    normalized_items: list[dict] = []
    ids: set[str] = set()
    for r in items:
        clean = validate_item(r, create=False, module_ids=module_ids)
        if clean["id"] in ids:
            raise field_error("id", "需求编号重复")
        ids.add(clean["id"])
        normalized_items.append(clean)

    graphs = {t: TopologicalSorter() for t in TYPES}
    triples: set[tuple[str, str, str]] = set()
    normalized_links: list[dict] = []
    for i, edge in enumerate(links):
        loc = f"links[{i}]"
        if not isinstance(edge, Mapping) or not {"from", "to", "type"}.issubset(edge.keys()):
            raise field_error(loc, "需求关系须包含 from、to、type")
        a, b, t = edge["from"], edge["to"], edge["type"]
        if not valid_id(a) or not valid_id(b) or a not in ids or b not in ids or a == b or t not in TYPES:
            raise field_error(loc, "关系类型或关联需求无效")
        if (a, b, t) in triples:
            raise field_error(loc, "该关系已存在")
        triples.add((a, b, t))
        graphs[t].add(a, b)
        normalized_links.append({"from": a, "to": b, "type": t})

    for graph in graphs.values():
        try:
            graph.prepare()
        except CycleError:
            raise field_error("links", "同一种需求关系不能形成循环") from None

    return {"items": normalized_items, "links": normalized_links}

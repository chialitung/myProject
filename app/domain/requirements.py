"""Requirements use the project revision but never inherit task lifecycle rules."""

import re
from datetime import date, datetime
from graphlib import CycleError, TopologicalSorter

from app.domain.checks import MAX_ROWS, check, ident

FIELDS = {
    "id",
    "title",
    "requester",
    "proposedAt",
    "description",
    "status",
    "version",
    "reason",
    "moduleId",
    "progress",
}
TYPES = ("contains", "depends", "evolves", "replaces", "duplicate")


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)


def valid_date(value, *, allow_time=False):
    try:
        if not allow_time or len(value) == 10:
            return date.fromisoformat(value).isoformat() == value
        return len(value) >= 16 and value[10] == "T" and datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return False


def validate(pool, modules):
    check(
        isinstance(pool, dict) and set(pool) == {"items", "links"}, "requirementPool", "需求池结构无效"
    )
    items, links = pool["items"], pool["links"]
    check(
        all(isinstance(a, list) and len(a) <= MAX_ROWS for a in (items, links)),
        "requirementPool",
        "需求列表或关系无效",
    )
    ids = set()
    for r in items:
        check(isinstance(r, dict) and set(r) == FIELDS, "requirement", "需求字段不完整")
        check(valid_id(r["id"]) and r["id"] not in ids, "id", "需求编号无效或重复")
        ids.add(r["id"])
        check(ident(r["moduleId"]) and r["moduleId"] in modules, "moduleId", "请选择有效的所属模块")
        for k in FIELDS - {"moduleId", "progress"}:
            check(isinstance(r[k], str), k, "需求字段须为文本")
        check(r["title"].strip(), "title", "请填写需求标题")
        check(r["requester"].strip(), "requester", "请填写提出人")
        check(valid_date(r["proposedAt"], allow_time=True), "proposedAt", "请填写有效的提出日期")
        check(r["description"].strip(), "description", "请填写需求描述")
        check(r["status"] in ("review", "scheduled", "deferred", "discarded"), "status", "需求状态无效")
        for key, status, message in [
            ("version", "scheduled", "请填写目标版本"),
            ("reason", "discarded", "请填写废弃原因"),
        ]:
            if r["status"] == status:
                check(r[key].strip(), key, message)
            else:
                check(not r[key], key, "当前状态不适用该字段")
        entries = r["progress"]
        check(isinstance(entries, list) and 0 < len(entries) <= MAX_ROWS, "progress", "须保留初版进展")
        seen = set()
        for i, p in enumerate(entries):
            check(
                isinstance(p, dict)
                and set(p) == {"id", "date", "body"}
                and valid_id(p["id"])
                and p["id"] not in seen
                and (i != 0 or p["id"] == "initial"),
                "progress",
                "初版或进展编号无效",
            )
            seen.add(p["id"])
            check(
                valid_date(p["date"]) and isinstance(p["body"], str) and p["body"].strip(),
                "progress",
                "请填写有效的进展日期和内容",
            )
    graphs = {k: TopologicalSorter() for k in TYPES}
    edges = set()
    for edge in links:
        check(isinstance(edge, dict) and set(edge) == {"from", "to", "type"}, "links", "需求关系无效")
        a, b, k = edge["from"], edge["to"], edge["type"]
        check(
            valid_id(a) and valid_id(b) and a in ids and b in ids and a != b and k in TYPES,
            "links",
            "关系类型或关联需求无效",
        )
        check((a, b, k) not in edges, "links", "该关系已存在")
        edges.add((a, b, k))
        graphs[k].add(a, b)
    for graph in graphs.values():
        try:
            graph.prepare()
        except CycleError:
            check(False, "links", "同一种需求关系不能形成循环")


def save(board, data):
    pool = board.setdefault("requirementPool", {"items": [], "links": []})
    check(
        set(data) == {"item", "links", "create"}
        and isinstance(data["item"], dict)
        and isinstance(data["links"], list),
        "requirement",
        "保存内容无效",
    )
    item = data["item"]
    uid = item.get("id")
    old = next((r for r in pool["items"] if r["id"] == uid), None)
    check(data["create"] is (old is None), "id", "需求已变更，请重新加载")
    proposed = item.get("proposedAt")
    check(isinstance(proposed, str) and valid_date(proposed, allow_time=True),
          "proposedAt", "请填写有效的提出日期")
    # Keep the original calendar day for older clients that send a timestamp.
    if old is None or proposed != old.get("proposedAt"):
        item["proposedAt"] = proposed[:10]
    if old is None:
        check("progress" not in item, "progress", "初版由系统创建")
        item["progress"] = [
            {"id": "initial", "date": item["proposedAt"], "body": item.get("description")}
        ]
        pool["items"].append(item)
    else:
        old.clear()
        old.update(item)
    check(
        all(isinstance(e, dict) and uid in (e.get("from"), e.get("to")) for e in data["links"]),
        "links",
        "只能编辑本需求的关联",
    )
    related = [e for e in pool["links"] if uid in (e["from"], e["to"])]
    if related != data["links"]:
        pool["links"] = [e for e in pool["links"] if uid not in (e["from"], e["to"])] + data["links"]

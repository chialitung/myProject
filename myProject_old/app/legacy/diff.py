"""Read-only comparison of normalized imports. Never return free text or arbitrary keys."""

from app.domain.checks import REC, TABLES, json_equal
from app.legacy import signature

# Only these labels can appear in the preview; extension keys can themselves be private.
_LABELS = {
    "title": "标题",
    "name": "名称",
    "stageKey": "阶段类型",
    "type": "类型",
    "status": "状态",
    "orderNo": "顺序",
    "seq": "顺序",
    "priority": "优先级",
    "planStart": "计划开始",
    "planEnd": "计划结束",
    "dueDate": "计划完成",
    "actualStart": "实际开始",
    "actualEnd": "实际结束",
    "actualDate": "实际完成",
    "due": "目标日期",
    "resolvedAt": "解决日期",
    "doneDate": "完成日期",
    "date": "日期",
    "createdAt": "创建时间",
    "owner": "负责人",
    "contact": "联系人",
    "body": "进展正文",
    "desc": "描述",
    "detail": "详情",
    "description": "描述",
    "result": "结果",
    "conclusion": "结论",
    "action": "措施",
    "notes": "备注",
    "moduleId": "模块归属",
    "stageId": "阶段归属",
    "progress": "进展",
    "isEstimated": "预计标记",
    "project": "项目信息",
}


def _compare(old, new, key, *, numeric_id=False):
    before, after = ({key(row): row for row in rows} for rows in (old, new))
    group = {"added": 0, "modified": 0, "removed": 0, "samples": []}
    common = before.keys() & after.keys()
    group["reordered"] = [k for k in before if k in common] != [k for k in after if k in common]
    for action, rows in (("removed", before), ("modified", after), ("added", after)):
        for index, (pk, row) in enumerate(rows.items(), 1):
            if (pk in common) != (action == "modified"):
                continue
            if action == "modified" and json_equal(before[pk], row):
                continue
            group[action] += 1
            if group[action] > 3:
                continue
            sample = {"action": action, "id" if numeric_id else "position": pk if numeric_id else index}
            if action == "modified":
                prior = before[pk]
                fields = {
                    _LABELS.get(k, "其他字段")
                    for k in prior.keys() | row.keys()
                    if k not in row or k not in prior or not json_equal(row[k], prior[k])
                }
                sample["fields"] = sorted(fields)
            group["samples"].append(sample)
    return group


def _progress(board):
    for kind in REC:
        for row in board[TABLES[kind]]:
            for item in row.get("progress", []):
                yield {**item, "id": (kind, row["id"], item["id"])}


def import_changes(old, new):
    """ID or relationship identity, never title matching. No double count for legacy link projections."""

    def metadata(board):
        return {
            k: v
            for k, v in board.items()
            if k not in (*TABLES.values(), "links", "recordLinks", "requirementPool")
        }

    result = {
        table: _compare(old[table], new[table], lambda row: row["id"], numeric_id=True)
        for table in TABLES.values()
    }
    result["recordLinks"] = _compare(old["recordLinks"], new["recordLinks"], signature)
    result["progress"] = _compare(_progress(old), _progress(new), lambda row: row["id"])
    for name, field, key in [
        ("requirements", "items", lambda r: r["id"]),
        ("requirementLinks", "links", signature),
    ]:
        result[name] = _compare(
            old.get("requirementPool", {}).get(field, []),
            new.get("requirementPool", {}).get(field, []),
            key,
        )
    result["metadata"] = _compare([metadata(old)], [metadata(new)], lambda _: 1)
    return {k: g for k, g in result.items() if g["samples"] or g["reordered"]}

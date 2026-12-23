"""Validation shared by migration, the typed command API and the JS compatibility adapter."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20000
TABLES = dict(module="modules", stage="stages", task="tasks", risk="risks", agenda="agenda")
REC = ("task", "risk", "agenda")
STAGE_NAMES = dict(
    product="产品设计",
    ui="UI设计",
    fs="FS编写",
    dev="开发实施",
    st="系统测试",
    uat="用户验收",
    deploy="部署上线",
)
STATES = dict(
    stage=("not_started", "in_progress", "done", "blocked", "na"),
    task=("todo", "doing", "done"),
    risk=("open", "resolved", "ignored"),
    agenda=("open", "done"),
)
DATES = {
    "project": ("startDate", "endDate"),
    "module": (),
    "stage": ("planStart", "planEnd", "actualStart", "actualEnd"),
    "task": ("planStart", "dueDate", "actualDate", "riskDue"),
    "risk": ("due", "createdAt", "resolvedAt"),
    "agenda": ("createdAt", "dueDate", "doneDate"),
}
STRINGS = dict(
    project="name description status",
    module="code name source note",
    stage="name nextAction note actualEndSource",
    task="title detail owner result riskDesc riskAction riskOwner",
    risk="title desc action owner note",
    agenda="title detail owner conclusion",
)


class BoardError(Exception):
    def __init__(self, code, message, status=422, *, fields=None, revision=None):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.fields = fields or []
        self.revision = revision


def check(ok, path, message):
    if not ok:
        raise BoardError(
            "invalid_data", f"{path}: {message}", fields=[{"path": path, "message": message}]
        )


def dump(v):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def json_equal(a, b):
    """Compare JSON trees without silently treating 1, 1.0 and true as identical."""
    if a is b:
        return True
    if type(a) is not type(b) or a != b:
        return False
    if isinstance(a, dict):
        return all(json_equal(value, b[k]) for k, value in a.items())
    if isinstance(a, list):
        return all(json_equal(x, y) for x, y in zip(a, b))
    return True


def check_exportable(board):
    # Reserve more than the fixed UTC exportedAt field and final newline.
    check(len(dump(board).encode()) <= MAX_BYTES - 128, "$", "看板规范化后超过 8 MiB，无法安全回导")


def export_bytes(board):
    pretty = json.dumps(board, ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n"
    return pretty if len(pretty) <= MAX_BYTES else dump(board).encode()


def digest(v):
    return hashlib.sha256(v if isinstance(v, bytes) else dump(v).encode()).hexdigest()


_SURROGATE = re.compile(r"[\ud800-\udfff]")


def verify_size(v, n=0):
    check(n <= 24, "$", "JSON 嵌套层级超限")
    if isinstance(v, dict):
        for k, val in v.items():
            check(
                isinstance(k, str)
                and k not in ("__proto__", "constructor", "prototype")
                and len(k) <= 256,
                "$",
                "非法字段名",
            )
            verify_size(k, n + 1)
            verify_size(val, n + 1)
    elif isinstance(v, list):
        check(len(v) <= MAX_ROWS, "$", "数组条数超限")
        for x in v:
            verify_size(x, n + 1)
    elif isinstance(v, str):
        check(
            len(v) <= 200_000 and "\x00" not in v and (v.isascii() or not _SURROGATE.search(v)),
            "$",
            "非法或过长的文字",
        )
    elif isinstance(v, (int, float)):
        check(abs(v) <= 2**53 - 1 and math.isfinite(v), "$", "非法或过大的数值")


def decode(raw):
    check(len(raw) <= MAX_BYTES, "$", "请求超过 8 MiB")

    def pairs(values):
        d = dict(values)
        check(len(values) == len(d), "$", "包含重复的字段名")
        return d

    try:
        d = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs)
        check(isinstance(d, dict), "$", "请求须为 JSON 对象")
        verify_size(d)
        return d
    except (ValueError, OverflowError, RecursionError, UnicodeError) as exc:
        raise BoardError("invalid_json", "无法解析为有效 UTF-8 JSON") from exc


def ident(v):
    return type(v) is int and 0 < v <= 2**53 - 1


def valid_date(v, path):
    if v in (None, ""):
        return
    try:
        if isinstance(v, str) and date.fromisoformat(v).isoformat() == v:
            return
    except ValueError:
        pass
    check(False, path, "日期必须是真实的 YYYY-MM-DD")


def valid_creation(value, path):
    """New timestamps may be a project date or a full ISO datetime."""
    if isinstance(value, str) and value[10:11] in ("T", " "):
        try:
            datetime.fromisoformat(value)
            return
        except ValueError:
            check(False, path, "无效的创建时间")
    valid_date(value, path)


def nonempty(v):
    return isinstance(v, str) and bool(v.strip())


def unique_ids(items, path):
    check(isinstance(items, list), path, "须为数组")
    result = {}
    for i, r in enumerate(items):
        check(isinstance(r, dict) and ident(r.get("id")), f"{path}[{i}].id", "须为正整数 ID")
        check(r["id"] not in result, f"{path}[{i}].id", "ID 重复: " + str(r["id"]))
        result[r["id"]] = r
    return result


def validate_row(r, kind, path, ids):
    for field in STRINGS[kind].split():
        if field in r:
            check(r[field] is None or isinstance(r[field], str), path + "." + field, "须为文字")
    for field in DATES[kind]:
        validator = valid_creation if field == "createdAt" else valid_date
        validator(r.get(field), path + "." + field)
    for a, b in (
        ("planStart", "planEnd"),
        ("planStart", "dueDate"),
        ("actualStart", "actualEnd"),
        ("startDate", "endDate"),
    ):
        if a in DATES[kind] and b in DATES[kind] and r.get(a) and r.get(b):
            check(r[a] <= r[b], path + "." + a, "开始日不能晚于结束日")
    for field in ("orderNo", "seq", "funcCount"):
        if r.get(field) is not None:
            check(type(r[field]) is int, path + "." + field, "须为整数")
    for field in ("isEstimated", "needInfo", "completionTaskPending", "isRisk"):
        if (v := r.get(field)) is not None:
            check(isinstance(v, int) and v in (0, 1), path + "." + field, "须为布尔值或 0、1")
    if kind in STATES:
        check(r.get("status") in STATES[kind], path + ".status", "未知状态")
    if kind in ("project", "module"):
        check(nonempty(r.get("name")), path + ".name", "缺少名称")
    if kind in ("task", "agenda"):
        check(nonempty(r.get("title")), path + ".title", "缺少标题")
    if kind == "module" and r.get("projectId") is not None:
        check(ident(r["projectId"]) and r["projectId"] == 1, path + ".projectId", "仅支持项目 1")
    if kind == "stage":
        check(r.get("stageKey") in tuple(STAGE_NAMES), path + ".stageKey", "未知阶段类型")
        if r.get("progress") is not None:
            check(
                type(r["progress"]) in (float, int) and 0 <= r["progress"] <= 100,
                path + ".progress",
                "进度须在 0 到 100 之间",
            )
        check(ident(r.get("moduleId")), path + ".moduleId", "缺少所属模块")
    if kind == "agenda":
        check(r.get("type") in ("report", "communicate", "decide"), path + ".type", "未知事项类型")
        for f, k in [("taskIds", "task"), ("riskIds", "risk")]:
            arr = r.get(f)
            check(
                isinstance(arr, list) and all(ident(i) and i in ids[k] for i in arr),
                path + "." + f,
                "关联 ID 无效",
            )
            check(len(set(arr)) == len(arr), path + "." + f, "重复关联")
    refs = dict(
        stage={"moduleId": "module"},
        task={"moduleId": "module", "stageId": "stage"},
        risk={"moduleId": "module", "stageId": "stage", "taskId": "task"},
        agenda={"moduleId": "module", "stageId": "stage", "completionTaskId": "task"},
    )
    for f, k in refs.get(kind, {}).items():
        v = r.get(f)
        if v is not None:
            check(ident(v) and v in ids[k], path + "." + f, "引用不存在或跨项目")
    if kind in REC:
        stage_id = r.get("stageId")
        # taskId here is the legacy *owning* task, not a generic relation.
        # recordLinks can connect any pair, including across modules and stages.
        if kind == "risk" and r.get("taskId"):
            task = ids["task"][r["taskId"]]
            check(
                not stage_id or stage_id == task.get("stageId"),
                path + ".taskId",
                "风险工作项与阶段不匹配",
            )
            stage_id = task.get("stageId")
        if stage_id and r.get("moduleId"):
            check(
                r["moduleId"] == ids["stage"][stage_id]["moduleId"],
                path + ".moduleId",
                "所选阶段不属于该模块",
            )


def progress_ids(record, path):
    result = set()
    rows = record.get("progress", [])
    check(isinstance(rows, list), path + ".progress", "须为进展数组")
    for i, p in enumerate(rows):
        loc = f"{path}.progress[{i}]"
        check(
            isinstance(p, dict) and nonempty(p.get("id")) and len(p["id"]) <= 160,
            loc,
            "进展 ID 必须是字符串",
        )
        check(p["id"] not in result, loc, "进展 ID 重复")
        check(nonempty(p.get("body")), loc + ".body", "进展正文不能为空")
        check(
            p.get("createdSeq") is None or type(p["createdSeq"]) is int, loc + ".createdSeq", "须为整数"
        )
        valid_date(p.get("date"), loc + ".date")
        result.add(p["id"])
    return result

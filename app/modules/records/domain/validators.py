"""Pure validators for task, risk and agenda records and progress entries."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domain_common import (
    bool01,
    check_date_field,
    check_range,
    check_str_field,
    clean_title,
    field_error,
    ident,
    json_equal,
    nonempty,
    parse_acknowledgements,
    valid_creation,
    valid_date,
)
from app.modules.records.domain.agenda import complete_work
from app.modules.records.domain.context import RecordContext
from app.modules.records.domain.relations import link_endpoints
from app.modules.records.domain.validators_merge import merge_patch

TASK_STATUSES = ("todo", "doing", "done")
RISK_STATUSES = ("open", "doing", "resolved", "ignored")
AGENDA_STATUSES = ("open", "doing", "done")
AGENDA_TYPES = ("report", "communicate", "decide")
RECORD_KINDS = ("task", "risk", "agenda")
DONE_PREREQ_STATUSES = ("done", "resolved", "ignored")


def _has_source_progress(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def validate_progress_entries(
    entries: list | None,
    *,
    prev: list | None = None,
    path: str = "progress",
) -> list:
    if not isinstance(entries, list):
        raise field_error(path, "须为进展数组")
    prior_map = {
        p["id"]: p for p in (prev or [])
        if isinstance(p, dict) and isinstance(p.get("id"), str)
    }
    result: list[dict] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        loc = f"{path}[{i}]"
        if not isinstance(entry, dict):
            raise field_error(loc, "进展须为对象")
        eid = entry.get("id")
        if not isinstance(eid, str) or not (1 <= len(eid) <= 160):
            raise field_error(f"{loc}.id", "进展 ID 必须是 1–160 字符的字符串")
        if eid in seen:
            raise field_error(f"{loc}.id", "进展 ID 重复")
        seen.add(eid)
        if not nonempty(entry.get("body")):
            raise field_error(f"{loc}.body", "进展正文不能为空")
        seq = entry.get("created_seq")
        if seq is not None and type(seq) is not int:
            raise field_error(f"{loc}.created_seq", "须为整数")
        item = dict(entry)
        prior = prior_map.get(eid)
        unchanged_legacy = prior is not None and json_equal(item, prior)
        if unchanged_legacy:
            if item.get("date") not in (None, "") and not valid_date(item.get("date")):
                raise field_error(f"{loc}.date", "日期必须是真实的 YYYY-MM-DD")
        else:
            if not nonempty(item.get("date")):
                raise field_error(f"{loc}.date", "请选择进展日期")
            if not valid_date(item.get("date"), allow_empty=False):
                raise field_error(f"{loc}.date", "日期必须是真实的 YYYY-MM-DD")
        result.append(item)
    return result


validate_progress = validate_progress_entries


def unfinished_dependency_endpoints(
    task_id: int, links, rctx: RecordContext
) -> list[str]:
    pending: list[str] = []
    for edge in links or []:
        if not isinstance(edge, Mapping) or edge.get("type") != "depends":
            continue
        try:
            sk, si, dk, di = link_endpoints(edge)
        except Exception:
            continue
        if (sk, si) != ("task", task_id):
            continue
        target = rctx.get(dk, di)
        status = target.get("status") if target else None
        if status not in DONE_PREREQ_STATUSES:
            endpoint = f"{dk}:{di}"
            if endpoint not in pending:
                pending.append(endpoint)
    return pending


def validate_record(
    kind: str,
    data: Mapping[str, Any],
    *,
    prev: dict | None = None,
    ctx: Mapping | RecordContext | None = None,
    modules=None,
    stages=None,
    tasks=None,
    risks=None,
    agendas=None,
    records=None,
    links=None,
    progress=None,
    business_date: str | None = None,
    acknowledgements: list | None = None,
    defer_assignment: bool = False,
) -> dict:
    if kind not in RECORD_KINDS:
        raise field_error("kind", "记录类型须为 task、risk 或 agenda")
    r = merge_patch(prev, data)
    rctx = ctx if isinstance(ctx, RecordContext) else RecordContext(
        ctx,
        modules=modules, stages=stages, tasks=tasks, risks=risks, agendas=agendas,
        records=records, links=links, progress=progress,
    )
    if links is not None:
        rctx.links = links

    if "id" in r and r["id"] is not None and not ident(r["id"]):
        raise field_error("id", "ID 须为正整数")
    if "module_id" in r and r["module_id"] is not None:
        mid = r["module_id"]
        if not ident(mid) or not rctx.exists("module", mid):
            raise field_error("module_id", "引用不存在或跨项目")
    if "stage_id" in r and r["stage_id"] is not None:
        sid = r["stage_id"]
        if not ident(sid) or not rctx.exists("stage", sid):
            raise field_error("stage_id", "引用不存在或跨项目")

    string_fields = {
        "task": "title detail owner result risk_desc risk_action risk_owner",
        "risk": "title desc description action owner note",
        "agenda": "title detail owner conclusion",
    }[kind].split()
    for f in string_fields:
        if f in r:
            check_str_field(r, f)
    if isinstance(r.get("title"), str):
        r["title"] = clean_title(r["title"])
    for f in ("plan_start", "due_date", "actual_date", "done_date"):
        check_date_field(r, f)
    check_range(r.get("plan_start"), r.get("due_date"), "plan_start")

    if "need_info" in r or kind == "task":
        ni = r.get("need_info", 0)
        if not bool01(ni):
            raise field_error("need_info", "须为布尔值或 0、1")
        r["need_info"] = int(ni)
    if r.get("source_progress") is not None and not isinstance(r["source_progress"], (dict, str)):
        raise field_error("source_progress", "来源进展字段无效")

    if "created_at" in r and r["created_at"] not in (None, "") and not valid_creation(r["created_at"]):
        raise field_error("created_at", "无效的创建时间")
    prev_created = prev.get("created_at") if prev else None
    if prev_created not in (None, "") and r.get("created_at") != prev_created:
        raise field_error("created_at", "已有 created_at 不可篡改")
    if r.get("created_at") in (None, "") and business_date:
        if not valid_date(business_date, allow_empty=False):
            raise field_error("business_date", "业务日期无效")
        r["created_at"] = business_date

    if kind == "task":
        r = _validate_task_fields(r, prev, rctx, acknowledgements, defer_assignment)
    elif kind == "risk":
        r = _validate_risk_fields(r, prev, rctx)
        if defer_assignment and not prev:
            r["module_id"] = r["stage_id"] = None
    else:
        r = _validate_agenda_fields(r, prev, rctx)

    if "progress" in r and r["progress"] is not None:
        r["progress"] = validate_progress_entries(
            r["progress"], prev=(prev or {}).get("progress"), path="progress"
        )
    return r


def _check_stage_module_consistency(r: dict, rctx: RecordContext) -> None:
    sid, mid = r.get("stage_id"), r.get("module_id")
    if sid and mid and rctx.provided.get("stage"):
        stage = rctx.get("stage", sid)
        if stage is not None and stage.get("module_id") is not None and stage["module_id"] != mid:
            raise field_error("module_id", "所选阶段不属于该模块")


def _validate_task_fields(
    r: dict, prev: dict | None, rctx: RecordContext, acknowledgements: list | None, defer_assignment: bool
) -> dict:
    if r.get("status", "todo") not in TASK_STATUSES:
        raise field_error("status", "未知状态")
    r["status"] = r.get("status", "todo")
    if not nonempty(r.get("title")):
        raise field_error("title", "缺少标题")

    if (not prev and not defer_assignment) or (prev and prev.get("stage_id")):
        if not ident(r.get("stage_id")):
            raise field_error("stage_id", "请选择所属阶段")
        if not rctx.exists("stage", r["stage_id"]):
            raise field_error("stage_id", "所属阶段不存在")
    if r.get("stage_id") and r.get("module_id") is None:
        stage = rctx.get("stage", r["stage_id"])
        if stage and stage.get("module_id") is not None:
            r["module_id"] = stage["module_id"]
    _check_stage_module_consistency(r, rctx)

    skip_owner_due = bool(r.get("need_info")) or _has_source_progress(r.get("source_progress"))
    for field in ("detail", "owner", "due_date"):
        if field != "detail" and skip_owner_due:
            continue
        if not prev or prev.get(field):
            if not nonempty(r.get(field)):
                raise field_error(field, "请补充工作项信息")
    if nonempty(r.get("owner")) and r.get("due_date") and r.get("need_info"):
        r["need_info"] = 0

    acks = parse_acknowledgements(acknowledgements)
    if r["status"] == "done":
        prev_status = prev.get("status") if prev else None
        fields_changed = prev is not None and any(
            r.get(f) != prev.get(f) for f in ("actual_date", "result")
        )
        if prev_status != "done" or fields_changed:
            if not nonempty(r.get("actual_date")) or not nonempty(r.get("result")):
                raise field_error("actual_date", "完成时须填写完成日期和结果")
        if prev_status != "done" and r.get("id") is not None:
            tid = r["id"]
            pending = unfinished_dependency_endpoints(tid, rctx.links, rctx)
            if pending and ("dependencies", tid) not in acks:
                from app.errors import AppError

                raise AppError(
                    "unfinished_dependencies",
                    "仍有未完成依赖，请确认是否继续",
                    409,
                    {
                        "pending": pending,
                        "endpoints": pending,
                        "task_id": tid,
                        "confirmations": [{"type": "dependencies", "id": tid}],
                    },
                )
    return r


def _validate_risk_fields(r: dict, prev: dict | None, rctx: RecordContext) -> dict:
    if r.get("status", "open") not in RISK_STATUSES:
        raise field_error("status", "未知状态")
    r["status"] = r.get("status", "open")
    if r.get("desc") is None and r.get("description") is not None:
        r["desc"] = r["description"]
    if not prev or prev.get("title"):
        if not nonempty(r.get("title")):
            raise field_error("title", "请填写风险标题")
    if not prev or prev.get("desc") or prev.get("description"):
        if not nonempty(r.get("desc")):
            raise field_error("desc", "请填写风险描述")
    check_date_field(r, "due")

    task_id = r.get("task_id")
    if task_id is not None:
        if not ident(task_id) or not rctx.exists("task", task_id):
            raise field_error("task_id", "归属工作项不存在")
        task = rctx.get("task", task_id)
        if task is not None:
            tstage = task.get("stage_id")
            if r.get("stage_id") and r.get("stage_id") != tstage:
                raise field_error("task_id", "风险工作项与阶段不匹配")
            if not r.get("stage_id"):
                r["stage_id"] = tstage
            if r.get("module_id") is None and task.get("module_id") is not None:
                r["module_id"] = task.get("module_id")
    _check_stage_module_consistency(r, rctx)
    return r


def _validate_agenda_fields(r: dict, prev: dict | None, rctx: RecordContext) -> dict:
    r.setdefault("completion_task_id", None)
    r.setdefault("completion_task_pending", False)
    if not bool01(r["completion_task_pending"]):
        raise field_error("completion_task_pending", "须为布尔值或 0、1")
    if r.get("agenda_type") is None and r.get("type") is not None:
        r["agenda_type"] = r["type"]
    if r.get("agenda_type") not in AGENDA_TYPES:
        raise field_error("agenda_type", "未知事项类型")
    if r.get("status", "open") not in AGENDA_STATUSES:
        raise field_error("status", "未知状态")
    r["status"] = r.get("status", "open")
    if not nonempty(r.get("title")):
        raise field_error("title", "缺少标题")

    for field, rkind in (("task_ids", "task"), ("risk_ids", "risk")):
        arr = r.get(field, [])
        if arr is None:
            arr = []
        if not isinstance(arr, list):
            raise field_error(field, "须为数组")
        for item in arr:
            if not ident(item) or not rctx.exists(rkind, item):
                raise field_error(field, "关联 ID 无效")
        if len(set(arr)) != len(arr):
            raise field_error(field, "重复关联")
        r[field] = list(arr)

    ref = r.get("completion_task_id")
    if ref is not None and (not ident(ref) or not rctx.exists("task", ref)):
        raise field_error("completion_task_id", "补录工作项不存在")
    _check_stage_module_consistency(r, rctx)

    reopened = False
    if ref is not None:
        task = rctx.get("task", ref)
        newly_set = prev is None or prev.get("completion_task_id") != ref
        if newly_set:
            if r["status"] != "done" or task is None or not complete_work(task):
                raise field_error(
                    "completion_task_id",
                    "补录工作须完成、经办人和结果齐全、实际与计划完成日期相同",
                )
        elif task is not None and not complete_work(task):
            ref = None
            r["completion_task_id"] = None
            reopened = True

    if r["status"] == "done":
        if ref is not None:
            r["completion_task_pending"] = False
            if ref not in r["task_ids"]:
                r["task_ids"].append(ref)
        else:
            mark_pending = (
                prev is None
                or prev.get("status") != "done"
                or prev.get("completion_task_id") is not None
                or reopened
            )
            needs_fields = (
                prev is None
                or prev.get("status") != "done"
                or (prev.get("completion_task_id") is not None and not reopened)
                or any(
                    prev is not None and r.get(f) != prev.get(f)
                    for f in ("done_date", "conclusion")
                )
            )
            if needs_fields and (
                not nonempty(r.get("done_date")) or not nonempty(r.get("conclusion"))
            ):
                raise field_error("done_date", "已完成事项须填写完成日期与结论")
            r["completion_task_pending"] = bool(r.get("completion_task_pending", True)) if not mark_pending else True
    else:
        r["completion_task_id"] = None
        r["completion_task_pending"] = False
    return r


def validate_task(data: Mapping[str, Any], **kwargs) -> dict:
    return validate_record("task", data, **kwargs)


def validate_risk(data: Mapping[str, Any], **kwargs) -> dict:
    return validate_record("risk", data, **kwargs)


def validate_agenda(data: Mapping[str, Any], **kwargs) -> dict:
    return validate_record("agenda", data, **kwargs)

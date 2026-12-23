"""Agenda completion-work closure and task reopen linkage rules."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.domain_common import nonempty


def complete_work(task: dict[str, Any] | None) -> bool:
    if not isinstance(task, dict):
        return False
    return (
        task.get("status") == "done"
        and nonempty(task.get("owner"))
        and nonempty(task.get("result"))
        and bool(task.get("actual_date"))
        and task.get("actual_date") == task.get("due_date")
    )


def on_task_reopened(agenda: dict, task_before: dict, task_after: dict) -> dict:
    r = deepcopy(agenda)
    ref = r.get("completion_task_id")
    tid = task_after.get("id")
    if ref is not None and ref == tid and complete_work(task_before) and not complete_work(task_after):
        r["completion_task_id"] = None
        r["completion_task_pending"] = True
    return r


def reconcile_agendas_for_task(agendas: list[dict], task_after: dict, task_before: dict | None = None) -> list[dict]:
    before = task_before or {}
    out: list[dict] = []
    for a in agendas:
        ref = a.get("completion_task_id")
        if ref is not None and ref == task_after.get("id") and complete_work(before) and not complete_work(task_after):
            r = deepcopy(a)
            r["completion_task_id"] = None
            r["completion_task_pending"] = True
            out.append(r)
        else:
            out.append(deepcopy(a))
    return out

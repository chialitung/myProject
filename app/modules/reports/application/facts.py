"""Batch SQL weekly report facts builder (no N+1 queries)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

from app.domain_common import clean_title
from app.modules.records.queries import record_stats
from app.modules.reports.application.context_store import load_report_context_for_conn
from app.modules.workspace.queries import list_modules, list_stages


def resolve_business_date(conn: sqlite3.Connection, report_date: str, business_date: str | None = None) -> str:
    if business_date:
        return business_date
    row = conn.execute("SELECT business_date FROM workspace_meta WHERE id = 1").fetchone()
    if row and row[0]:
        return str(row[0])
    return report_date


def build_facts(conn: sqlite3.Connection, report_date: str, business_date: str | None = None) -> dict:
    rdate = date.fromisoformat(report_date)
    biz = resolve_business_date(conn, report_date, business_date)
    window_end = (rdate + timedelta(days=7)).isoformat()
    stage_window_end = (rdate + timedelta(days=14)).isoformat()

    modules = list_modules(conn, include_archived=False)
    stages = list_stages(conn, include_archived=False)
    project_row = conn.execute("SELECT name FROM projects WHERE id = 1").fetchone()
    project_name = str(project_row[0]) if project_row and project_row[0] else "项目进展"

    mods_by_id: dict[int, dict] = {}
    for m in modules:
        mods_by_id[int(m["id"])] = {
            "id": int(m["id"]),
            "name": str(m["name"]),
            "code": m.get("code") or "",
            "stage_count": 0,
            "stage_done": 0,
            "stage_blocked": 0,
            "status_counts": {},
            "avg_progress": 0.0,
            "_progress_sum": 0.0,
        }

    progress_total = 0.0
    active_stage_count = 0
    upcoming_stage_rows: list[dict] = []
    for s in stages:
        mid = s.get("module_id")
        if mid not in mods_by_id:
            continue
        status = str(s["status"])
        if status == "na":
            continue
        slot = mods_by_id[mid]
        slot["stage_count"] += 1
        slot["status_counts"][status] = slot["status_counts"].get(status, 0) + 1
        if status == "done":
            slot["stage_done"] += 1
        elif status == "blocked":
            slot["stage_blocked"] += 1
        prog = float(s.get("progress") or 0)
        slot["_progress_sum"] += prog
        progress_total += prog
        active_stage_count += 1
        pend = s.get("plan_end")
        if pend and rdate.isoformat() <= str(pend) <= stage_window_end and status != "done":
            upcoming_stage_rows.append(
                {"id": int(s["id"]), "module": slot["name"], "name": str(s["name"]), "plan_end": str(pend), "status": status}
            )

    mod_list = list(mods_by_id.values())
    for slot in mod_list:
        cnt = slot["stage_count"]
        slot["avg_progress"] = round(slot.pop("_progress_sum") / cnt, 1) if cnt else 0.0
        slot["status_counts"] = dict(sorted(slot["status_counts"].items()))
    mod_list.sort(key=lambda x: (x["name"], x["id"]))

    agg_rows = conn.execute(
        "SELECT kind, status, COUNT(*), "
        "SUM(CASE WHEN due_date IS NOT NULL AND due_date != '' AND due_date < ? "
        "AND status NOT IN ('done','resolved','ignored') THEN 1 ELSE 0 END) "
        "FROM records GROUP BY kind, status",
        (biz,),
    ).fetchall()
    by_kind: dict[str, int] = {"task": 0, "risk": 0, "agenda": 0}
    by_status: dict[str, int] = {}
    overdue_count = 0
    for kind, status, cnt, overdue in agg_rows:
        c = int(cnt)
        by_kind[str(kind)] = by_kind.get(str(kind), 0) + c
        by_status[str(status)] = by_status.get(str(status), 0) + c
        overdue_count += int(overdue or 0)
    total_records = sum(by_kind.values())
    stats = {
        "total": total_records,
        "by_kind": by_kind,
        "by_status": dict(sorted(by_status.items())),
        "overdue_count": overdue_count,
    }
    if not agg_rows:
        # Keep record_stats contract fields populated consistently when workspace has no rows.
        stats.update(record_stats(conn))

    risk_rows = conn.execute(
        "SELECT id, title, owner, due_date, status FROM records "
        "WHERE kind = 'risk' AND status = 'open' ORDER BY COALESCE(due_date, '9999') ASC, id ASC LIMIT 50"
    ).fetchall()
    open_risks = [
        {"id": int(r[0]), "title": clean_title(str(r[1])), "owner": r[2] or "", "due_date": r[3], "status": r[4]}
        for r in risk_rows
    ]
    open_risk_total = int(
        conn.execute("SELECT COUNT(*) FROM records WHERE kind = 'risk' AND status = 'open'").fetchone()[0]
    )

    next_rows = conn.execute(
        "SELECT id, title, owner, due_date, status FROM records "
        "WHERE kind = 'task' AND status != 'done' AND due_date IS NOT NULL AND due_date != '' "
        "AND due_date >= ? AND due_date <= ? ORDER BY due_date ASC, id ASC LIMIT 50",
        (rdate.isoformat(), window_end),
    ).fetchall()
    next_tasks = [
        {"id": int(r[0]), "title": clean_title(str(r[1])), "owner": r[2] or "", "due_date": r[3], "status": r[4]}
        for r in next_rows
    ]
    next_task_total = int(
        conn.execute(
            "SELECT COUNT(*) FROM records WHERE kind = 'task' AND status != 'done' "
            "AND due_date IS NOT NULL AND due_date != '' AND due_date >= ? AND due_date <= ?",
            (rdate.isoformat(), window_end),
        ).fetchone()[0]
    )
    upcoming_stage_total = len(upcoming_stage_rows)
    upcoming_stage_rows.sort(key=lambda x: (x["plan_end"], x["id"]))

    avg_progress = round(progress_total / active_stage_count, 1) if active_stage_count else 0.0
    metrics = [
        {"fact_id": "F-MODULE-COUNT", "label": "模块数", "value": len(mod_list)},
        {"fact_id": "F-STAGE-COUNT", "label": "阶段数", "value": active_stage_count},
        {"fact_id": "F-STAGE-DONE", "label": "已完成阶段", "value": sum(m["stage_done"] for m in mod_list)},
        {"fact_id": "F-STAGE-BLOCKED", "label": "阻塞阶段", "value": sum(m["stage_blocked"] for m in mod_list)},
        {"fact_id": "F-AVG-PROGRESS", "label": "平均进度(%)", "value": avg_progress},
        {"fact_id": "F-RECORD-TOTAL", "label": "工作项总数", "value": stats["total"]},
        {"fact_id": "F-TASK-TOTAL", "label": "任务总数", "value": by_kind.get("task", 0)},
        {"fact_id": "F-TASK-DONE", "label": "已完成任务", "value": by_status.get("done", 0)},
        {"fact_id": "F-TASK-DOING", "label": "进行中任务", "value": by_status.get("doing", 0)},
        {"fact_id": "F-RISK-OPEN", "label": "未关闭风险", "value": open_risk_total},
        {"fact_id": "F-OVERDUE-COUNT", "label": "逾期未关闭项", "value": overdue_count},
    ]

    return {
        "version": 1,
        "project_name": project_name,
        "report_date": report_date,
        "business_date": biz,
        "metrics": metrics,
        "record_stats": stats,
        "modules": mod_list,
        "open_risks": open_risks,
        "open_risk_total": open_risk_total,
        "next_tasks": next_tasks,
        "next_task_total": next_task_total,
        "upcoming_stages": upcoming_stage_rows[:50],
        "upcoming_stage_total": upcoming_stage_total,
        "report_context": load_report_context_for_conn(conn),
    }


def facts_cutoff_date(facts: dict) -> str:
    return str(facts.get("business_date") or facts.get("report_date") or datetime.now(UTC).date().isoformat())

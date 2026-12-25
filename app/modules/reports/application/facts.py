"""Batch SQL weekly report facts builder (no N+1 queries)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from heapq import nsmallest

from app.domain_common import clean_title
from app.modules.records.queries import record_stats
from app.modules.reports.application.context_store import load_report_context_for_conn
from app.modules.reports.domain.weekly import build_weekly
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
    rdate_iso = rdate.isoformat()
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

    mod_stats = {mid: [0, 0, 0, 0.0, {}] for mid in mods_by_id}
    agg = {
        "mods": mod_stats,
        "totals": [0.0, 0, 0],
        "upcoming": [],
        "window_end": stage_window_end,
        "win_start": rdate_iso,
        "mod_names": {mid: slot["name"] for mid, slot in mods_by_id.items()},
    }
    weekly_view = _load_weekly_view(conn, project_name, modules, stages)
    weekly_snapshot = build_weekly(weekly_view, report_date, biz, agg)
    del weekly_view, stages

    mod_list = list(mods_by_id.values())
    for slot in mod_list:
        st = mod_stats[slot["id"]]
        cnt = st[0]
        slot["stage_count"] = cnt
        slot["stage_done"] = st[1]
        slot["stage_blocked"] = st[2]
        slot["avg_progress"] = round(st[3] / cnt, 1) if cnt else 0.0
        slot["status_counts"] = st[4]
    progress_total = agg["totals"][0]
    active_stage_count = agg["totals"][1]
    upcoming_stage_total = agg["totals"][2]
    upcoming_rows_tuples = nsmallest(50, agg["upcoming"])
    upcoming_stage_rows = [
        {"id": int(t[1]), "module": t[4], "name": t[2], "plan_end": t[0], "status": t[3]}
        for t in upcoming_rows_tuples
    ]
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
        "upcoming_stages": upcoming_stage_rows,
        "upcoming_stage_total": upcoming_stage_total,
        "weekly": weekly_snapshot,
        "report_context": load_report_context_for_conn(conn),
    }


def _load_weekly_view(conn: sqlite3.Connection, project_name: str, modules: list[dict], stages: list[dict]) -> dict:
    rec_rows = conn.execute(
        "SELECT r.id, r.kind, r.title, r.status, r.module_id, r.stage_id, r.owner, r.order_no, "
        "r.plan_start, r.due_date, r.actual_date, r.extra_json, "
        "td.detail AS td_detail, td.result AS td_result, "
        "rd.description AS rd_description, rd.action AS rd_action, rd.note AS rd_note, "
        "rd.due AS rd_due, rd.resolved_at, "
        "ad.agenda_type, ad.detail AS ad_detail, ad.conclusion, ad.done_date, "
        "ad.completion_task_id, ad.completion_task_pending "
        "FROM records r "
        "LEFT JOIN task_details td ON td.record_id = r.id AND r.kind = 'task' "
        "LEFT JOIN risk_details rd ON rd.record_id = r.id AND r.kind = 'risk' "
        "LEFT JOIN agenda_details ad ON ad.record_id = r.id AND r.kind = 'agenda' "
        "ORDER BY r.id ASC"
    ).fetchall()

    progress_by_record: dict[int, list[dict]] = {}
    for rid, entry_date, body, created_seq in conn.execute(
        "SELECT record_id, entry_date, body, created_seq FROM progress_entries "
        "ORDER BY record_id ASC, COALESCE(created_seq, 0) ASC, rowid ASC"
    ).fetchall():
        progress_by_record.setdefault(int(rid), []).append(
            {"date": entry_date, "body": body, "created_seq": created_seq or 0}
        )

    records: list[dict] = []
    for row in rec_rows:
        (rid, kind, title, status, mid, sid, owner, order_no, plan_start, due_date, actual_date, extra_raw,
         td_detail, td_result, rd_desc, rd_action, rd_note, rd_due, rd_resolved,
         ag_type, ad_detail, ag_concl, ag_done, ag_task, ag_pending) = row
        rec = {
            "id": int(rid),
            "kind": kind,
            "title": title or "",
            "status": status,
            "module_id": mid,
            "stage_id": sid,
            "owner": owner or "",
            "order_no": order_no or 0,
            "plan_start": plan_start,
            "due_date": due_date,
            "actual_date": actual_date,
        }
        if kind == "task":
            rec["detail"] = td_detail or ""
            rec["result"] = td_result or ""
        elif kind == "risk":
            rec["desc"] = rd_desc or ""
            rec["action"] = rd_action or ""
            rec["note"] = rd_note or ""
            rec["due"] = rd_due or due_date
            rec["resolved_at"] = rd_resolved or (actual_date if status == "resolved" else None)
            if extra_raw and extra_raw != "{}":
                try:
                    extra = json.loads(extra_raw)
                    if isinstance(extra, dict):
                        for key in ("priority", "impact", "severity"):
                            if extra.get(key):
                                rec["priority"] = extra[key]
                                break
                except ValueError:
                    pass
        elif kind == "agenda":
            rec["type"] = ag_type
            rec["detail"] = ad_detail or ""
            rec["conclusion"] = ag_concl or ""
            rec["done_date"] = ag_done or (actual_date if status == "done" else None)
            rec["completion_task_id"] = ag_task
            rec["completion_task_pending"] = bool(ag_pending)
        if kind == "task" and int(rid) in progress_by_record:
            rec["progress"] = progress_by_record[int(rid)]
        records.append(rec)

    links = [
        {"from": f"{sk}:{int(si)}", "to": f"{dk}:{int(di)}", "type": ltype}
        for sk, si, dk, di, ltype in conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id, type FROM record_links "
            "WHERE type IN ('depends', 'next') ORDER BY id ASC"
        ).fetchall()
    ]
    return {
        "project_name": project_name,
        "modules": modules,
        "stages": stages,
        "records": records,
        "links": links,
    }


def facts_cutoff_date(facts: dict) -> str:
    return str(facts.get("business_date") or facts.get("report_date") or datetime.now(UTC).date().isoformat())

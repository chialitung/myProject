"""Read-model snapshot shaped like 1.0's in-memory board object for faithful view rendering."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.domain_common import clean_title
from app.modules.workspace.queries import list_stakeholders


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _clean_extra(extra_raw: str | None, base: dict) -> dict:
    out = dict(base)
    if extra_raw:
        try:
            extra = json.loads(extra_raw)
        except ValueError:
            extra = {}
        if isinstance(extra, dict):
            for k, v in extra.items():
                if k not in out:
                    out[k] = v
    return out


def home_board_data(conn: sqlite3.Connection) -> dict:
    project = conn.execute("SELECT * FROM projects WHERE id = 1").fetchone()
    pcols = [d[0] for d in conn.execute("SELECT * FROM projects LIMIT 1").description]
    p = dict(zip(pcols, project)) if project else {}
    tz = p.get("timezone") or "UTC"
    try:
        today = datetime.now(ZoneInfo(tz)).date().isoformat()
    except Exception:
        tz, today = "UTC", datetime.now(ZoneInfo("UTC")).date().isoformat()

    proj_out = {
        "id": 1,
        "name": p.get("name") or "",
        "description": p.get("description") or "",
        "status": p.get("status") or "in_progress",
        "startDate": p.get("start_date"),
        "endDate": p.get("end_date"),
        "timezone": tz,
    }

    modules = []
    for m in _rows(conn, "SELECT * FROM modules WHERE kind = 'formal' ORDER BY order_no ASC, id ASC"):
        base = {
            "id": m["id"],
            "projectId": m["project_id"],
            "code": m.get("code"),
            "name": m["name"],
            "source": m.get("source"),
            "note": m.get("note"),
            "orderNo": m["order_no"],
            "archived": bool(m["archived"]),
        }
        modules.append(_clean_extra(m.get("extra_json"), base))

    stages = []
    for s in _rows(conn, "SELECT * FROM stages ORDER BY module_id ASC, order_no ASC, seq ASC, id ASC"):
        base = {
            "id": s["id"],
            "moduleId": s["module_id"],
            "seq": s["seq"],
            "stageKey": s["stage_key"],
            "name": s["name"],
            "status": s["status"],
            "planStart": s.get("plan_start"),
            "planEnd": s.get("plan_end"),
            "actualStart": s.get("actual_start"),
            "actualEnd": s.get("actual_end"),
            "progress": s["progress"],
            "isEstimated": s["is_estimated"],
            "nextAction": s.get("next_action"),
            "note": s.get("note"),
            "archived": bool(s["archived"]),
            "orderNo": s["order_no"],
        }
        stages.append(_clean_extra(s.get("extra_json"), base))

    rec_sql = (
        "SELECT r.*, t.detail AS t_detail, t.result AS t_result, t.risk_desc AS t_risk_desc, "
        "t.risk_action AS t_risk_action, t.risk_owner AS t_risk_owner, t.risk_due AS t_risk_due, "
        "d.description AS r_desc, d.action AS r_action, d.note AS r_note, d.due AS r_due, d.resolved_at AS r_resolved_at, "
        "g.agenda_type AS g_type, g.detail AS g_detail, g.conclusion AS g_conclusion, "
        "g.done_date AS g_done_date, g.completion_task_id AS g_completion_task_id, "
        "g.completion_task_pending AS g_completion_task_pending "
        "FROM records r "
        "LEFT JOIN task_details t ON r.kind = 'task' AND t.record_id = r.id "
        "LEFT JOIN risk_details d ON r.kind = 'risk' AND d.record_id = r.id "
        "LEFT JOIN agenda_details g ON r.kind = 'agenda' AND g.record_id = r.id "
        "ORDER BY r.order_no ASC, r.id ASC"
    )
    records = _rows(conn, rec_sql)

    progress_map: dict[int, list[dict]] = {}
    for pr in conn.execute(
        "SELECT record_id, id, entry_date, body, created_seq FROM progress_entries ORDER BY rowid"
    ).fetchall():
        item = {"id": pr[1], "date": pr[2], "body": pr[3]}
        if pr[4] is not None:
            item["createdSeq"] = pr[4]
        progress_map.setdefault(pr[0], []).append(item)

    agenda_tasks: dict[int, list[int]] = {}
    for aid, tid in conn.execute("SELECT agenda_id, task_id FROM agenda_task_links ORDER BY task_id").fetchall():
        agenda_tasks.setdefault(aid, []).append(tid)
    agenda_risks: dict[int, list[int]] = {}
    for aid, rid in conn.execute("SELECT agenda_id, risk_id FROM agenda_risk_links ORDER BY risk_id").fetchall():
        agenda_risks.setdefault(aid, []).append(rid)

    tasks: list[dict] = []
    risks: list[dict] = []
    agendas: list[dict] = []
    for r in records:
        extra = {}
        if r.get("extra_json"):
            try:
                parsed = json.loads(r["extra_json"])
                if isinstance(parsed, dict):
                    extra = parsed
            except ValueError:
                pass
        sp = r.get("source_progress")
        source_progress = None
        if isinstance(sp, str) and sp.strip():
            try:
                source_progress = json.loads(sp)
            except ValueError:
                source_progress = sp
        elif sp is not None and not isinstance(sp, str):
            source_progress = sp

        common_extra = {k: v for k, v in extra.items() if k not in ("task_id", "func_count")}
        if r["kind"] == "task":
            base = {
                "id": r["id"], "moduleId": r["module_id"], "stageId": r["stage_id"],
                "title": clean_title(r["title"]), "detail": r.get("t_detail") or "", "status": r["status"],
                "owner": r.get("owner") or "", "planStart": r.get("plan_start"),
                "dueDate": r.get("due_date"), "actualDate": r.get("actual_date"),
                "result": r.get("t_result") or "", "needInfo": r["need_info"],
                "orderNo": r["order_no"], "createdAt": r.get("created_at"),
                "progress": progress_map.get(r["id"], []),
            }
            for k in ("risk_desc", "risk_action", "risk_owner", "risk_due"):
                if r.get("t_" + k) is not None:
                    camel = "risk" + k[4:].capitalize() if k != "risk_desc" else "riskDesc"
                    if k == "risk_due":
                        camel = "riskDue"
                    elif k == "risk_owner":
                        camel = "riskOwner"
                    elif k == "risk_action":
                        camel = "riskAction"
                    base[camel] = r["t_" + k]
            if source_progress is not None:
                base["sourceProgress"] = source_progress
            item = _clean_extra(None, {**common_extra, **base})
            tasks.append(item)
        elif r["kind"] == "risk":
            base = {
                "id": r["id"], "moduleId": r["module_id"], "stageId": r["stage_id"],
                "taskId": extra.get("task_id"), "title": clean_title(r["title"]),
                "desc": r.get("r_desc") or "", "action": r.get("r_action") or "",
                "owner": r.get("owner") or "", "due": r.get("r_due"),
                "status": r["status"], "note": r.get("r_note") or "",
                "createdAt": r.get("created_at"), "resolvedAt": r.get("r_resolved_at"),
            }
            risks.append(_clean_extra(None, {**common_extra, **base}))
        elif r["kind"] == "agenda":
            base = {
                "id": r["id"], "moduleId": r["module_id"], "stageId": r["stage_id"],
                "type": r.get("g_type") or "report", "title": clean_title(r["title"]),
                "detail": r.get("g_detail") or "", "status": r["status"],
                "owner": r.get("owner") or "", "dueDate": r.get("due_date"),
                "doneDate": r.get("g_done_date"), "conclusion": r.get("g_conclusion") or "",
                "completionTaskId": r.get("g_completion_task_id"),
                "completionTaskPending": r.get("g_completion_task_pending") or 0,
                "createdAt": r.get("created_at"),
                "taskIds": agenda_tasks.get(r["id"], []),
                "riskIds": agenda_risks.get(r["id"], []),
            }
            agendas.append(_clean_extra(None, {**common_extra, **base}))

    record_links = []
    links_next = []
    for lk in _rows(conn, "SELECT * FROM record_links ORDER BY id"):
        edge = {
            "from": f"{lk['src_kind']}:{lk['src_id']}",
            "to": f"{lk['dst_kind']}:{lk['dst_id']}",
            "type": lk["type"],
        }
        if lk.get("progress_id"):
            edge["progressId"] = lk["progress_id"]
        record_links.append(edge)
        if lk["type"] == "next" and lk["src_kind"] == "task" and lk["dst_kind"] == "task":
            links_next.append({
                "id": len(links_next) + 1,
                "from": lk["src_id"],
                "to": lk["dst_id"],
            })

    stakeholders = [
        {
            "id": s["id"], "name": s["name"], "role": s.get("role") or "",
            "email": s.get("email") or "", "active": bool(s.get("enabled", 1)),
            "enabled": s.get("enabled", 1),
        }
        for s in list_stakeholders(conn)
    ]

    return {
        "today": today,
        "project": proj_out,
        "modules": modules,
        "stages": stages,
        "tasks": tasks,
        "risks": risks,
        "agenda": agendas,
        "recordLinks": record_links,
        "links": links_next,
        "stakeholders": stakeholders,
    }

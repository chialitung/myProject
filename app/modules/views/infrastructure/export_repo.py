"""Full business snapshot loader for exports (runs on a read connection)."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.domain_common import clean_title
from app.modules.requirements.queries import list_requirement_links, list_requirements
from app.modules.views import queries as vq
from app.modules.workspace.queries import list_modules, list_stages, list_stakeholders


def _dicts(cur) -> list[dict[str, Any]]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def load_export_snapshot(conn: sqlite3.Connection, revision: int) -> dict:
    project_cur = conn.execute("SELECT * FROM projects WHERE id = 1")
    prow = project_cur.fetchone()
    project = dict(zip([d[0] for d in project_cur.description], prow)) if prow else None

    modules = list_modules(conn)
    stages = list_stages(conn)
    stakeholders = list_stakeholders(conn)

    progress_by_rec: dict[int, list[dict]] = {}
    for rid, eid, entry_date, body in conn.execute(
        "SELECT record_id, id, entry_date, body FROM progress_entries ORDER BY record_id ASC, COALESCE(created_seq, 0) ASC, rowid ASC"
    ).fetchall():
        progress_by_rec.setdefault(rid, []).append({"id": eid, "date": entry_date, "body": body})

    base_fields = (
        "r.id, r.kind, r.title, r.status, r.module_id, r.stage_id, r.owner, r.order_no, "
        "r.plan_start, r.due_date, r.actual_date, r.created_at, r.updated_at, r.need_info"
    )

    tasks = []
    for r in _dicts(
        conn.execute(
            f"SELECT {base_fields}, COALESCE(td.detail, '') AS detail, COALESCE(td.result, '') AS result, "
            "td.risk_desc, td.risk_action, td.risk_owner, td.risk_due FROM records r "
            "LEFT JOIN task_details td ON td.record_id = r.id WHERE r.kind = 'task' ORDER BY r.order_no ASC, r.id ASC"
        )
    ):
        r["progress"] = progress_by_rec.get(r["id"], [])
        tasks.append(r)

    risks = []
    for r in _dicts(
        conn.execute(
            f"SELECT {base_fields}, COALESCE(rd.description, '') AS description, COALESCE(rd.action, '') AS action, "
            "COALESCE(rd.note, '') AS note, rd.due, rd.resolved_at FROM records r "
            "LEFT JOIN risk_details rd ON rd.record_id = r.id WHERE r.kind = 'risk' ORDER BY r.id ASC"
        )
    ):
        r["desc"] = r["description"]
        r["progress"] = progress_by_rec.get(r["id"], [])
        risks.append(r)

    task_links: dict[int, list[int]] = {}
    for aid, tid in conn.execute("SELECT agenda_id, task_id FROM agenda_task_links ORDER BY task_id").fetchall():
        task_links.setdefault(aid, []).append(tid)
    risk_links: dict[int, list[int]] = {}
    for aid, rid in conn.execute("SELECT agenda_id, risk_id FROM agenda_risk_links ORDER BY risk_id").fetchall():
        risk_links.setdefault(aid, []).append(rid)

    agenda = []
    for r in _dicts(
        conn.execute(
            f"SELECT {base_fields}, COALESCE(ad.agenda_type, 'report') AS agenda_type, "
            "COALESCE(ad.detail, '') AS detail, COALESCE(ad.conclusion, '') AS conclusion, "
            "ad.done_date, ad.completion_task_id, COALESCE(ad.completion_task_pending, 0) AS completion_task_pending "
            "FROM records r LEFT JOIN agenda_details ad ON ad.record_id = r.id "
            "WHERE r.kind = 'agenda' ORDER BY r.id ASC"
        )
    ):
        r["task_ids"] = task_links.get(r["id"], [])
        r["risk_ids"] = risk_links.get(r["id"], [])
        r["progress"] = progress_by_rec.get(r["id"], [])
        agenda.append(r)

    record_links = []
    for r in _dicts(
        conn.execute(
            "SELECT id, src_kind, src_id, dst_kind, dst_id, type, progress_id, created_at "
            "FROM record_links ORDER BY id ASC"
        )
    ):
        r["from"] = f"{r['src_kind']}:{r['src_id']}"
        r["to"] = f"{r['dst_kind']}:{r['dst_id']}"
        record_links.append(r)

    req_items = list_requirements(conn)
    req_links = list_requirement_links(conn)
    requirement_pool = {"items": req_items, "links": req_links}

    for row in (*tasks, *risks, *agenda):
        row["title"] = clean_title(row["title"])

    return {
        "schema_version": 1,
        "revision": revision,
        "project": project,
        "modules": modules,
        "stages": stages,
        "stakeholders": stakeholders,
        "tasks": tasks,
        "risks": risks,
        "agenda": agenda,
        "record_links": record_links,
        "recordLinks": record_links,
        "requirement_pool": requirement_pool,
        "requirementPool": requirement_pool,
        "saved_views": vq.list_saved_views(conn),
    }

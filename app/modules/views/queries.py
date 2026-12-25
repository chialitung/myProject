"""Read-only queries for gantt, graph, search, saved views and dashboard aggregates."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from typing import Any

from app.domain_common import clean_title, field_error, ident, valid_date
from app.errors import AppError
from app.modules.views.infrastructure.filter_dsl import escape_like

NODE_KINDS = ("task", "risk", "agenda")
LINK_TYPES = ("related", "depends", "progress", "next")
VIEW_KINDS = ("workbench", "kanban", "table", "gantt", "graph", "dashboard")
MAX_GRAPH_NODES = 600
MAX_GRAPH_EDGES = 1500

_NODE_COLS = "id, kind, title, status, module_id, stage_id"


def _dicts(cur) -> list[dict]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _node_dict(row: dict) -> dict:
    key = f"{row['kind']}:{row['id']}"
    title = clean_title(row["title"])
    return {
        "key": key,
        "id": row["id"],
        "kind": row["kind"],
        "label": title,
        "title": title,
        "status": row["status"],
        "module_id": row["module_id"],
        "stage_id": row["stage_id"],
    }


def _edge_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "from": f"{row['src_kind']}:{row['src_id']}",
        "to": f"{row['dst_kind']}:{row['dst_id']}",
        "type": row["type"],
        "progress_id": row["progress_id"],
    }


def _in_clause(rows: list) -> str:
    return ",".join("?" for _ in rows)


def gantt_data(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    module_id: int | None = None,
    status: str | None = None,
) -> dict:
    today = date.today()
    start = start or (today - timedelta(days=7)).isoformat()
    end = end or (today + timedelta(days=28)).isoformat()
    if not valid_date(start, allow_empty=False) or not valid_date(end, allow_empty=False):
        raise field_error("start", "start/end 须为有效的 YYYY-MM-DD 日期")
    if start > end:
        raise field_error("start", "start 不能晚于 end")
    if module_id is not None and not ident(module_id):
        raise field_error("module_id", "module_id 须为正整数")

    mod_params: list[Any] = []
    mod_sql = "SELECT id, name, code, order_no, archived FROM modules WHERE archived = 0 AND kind = 'formal'"
    if module_id is not None:
        mod_sql += " AND id = ?"
        mod_params.append(module_id)
    mod_sql += " ORDER BY order_no ASC, id ASC"
    modules = _dicts(conn.execute(mod_sql, tuple(mod_params)))
    mod_ids = [m["id"] for m in modules]
    if not mod_ids:
        return {"rows": [], "dependencies": [], "range": {"start": start, "end": end}}

    st_params: list[Any] = []
    st_sql = (
        "SELECT id, module_id, stage_key, name, status, plan_start, plan_end, progress, order_no "
        "FROM stages WHERE archived = 0"
    )
    if module_id is not None:
        st_sql += " AND module_id = ?"
        st_params.append(module_id)
    st_sql += " ORDER BY order_no ASC, seq ASC, id ASC"
    stages = _dicts(conn.execute(st_sql, tuple(st_params)))
    stage_ids = {s["id"] for s in stages}

    t_where = [
        "kind = 'task'",
        "(COALESCE(plan_start, due_date, actual_date) <= ? AND COALESCE(due_date, actual_date, plan_start) >= ?)",
    ]
    t_params: list[Any] = [end, start]
    if module_id is not None:
        t_where.append("module_id = ?")
        t_params.append(module_id)
    if status:
        t_where.append("status = ?")
        t_params.append(status)
    t_sql = (
        "SELECT id, module_id, stage_id, title, status, owner, order_no, plan_start, due_date, actual_date "
        "FROM records WHERE " + " AND ".join(t_where) + " ORDER BY order_no ASC, id ASC"
    )
    tasks = _dicts(conn.execute(t_sql, tuple(t_params)))
    visible_task_ids = {t["id"] for t in tasks}

    rows: list[dict] = []
    stages_by_mod: dict[int, list[dict]] = {}
    for s in stages:
        stages_by_mod.setdefault(s["module_id"], []).append(s)
    tasks_by_parent: dict[tuple, list[dict]] = {}
    for t in tasks:
        sid = t["stage_id"] if t["stage_id"] in stage_ids else None
        tasks_by_parent.setdefault((t["module_id"], sid), []).append(t)

    for m in modules:
        mid = m["id"]
        m_stages = stages_by_mod.get(mid, [])
        st_ends = [s["plan_end"] for s in m_stages if s["plan_end"]]
        st_starts = [s["plan_start"] for s in m_stages if s["plan_start"]]
        m_start = min(st_starts) if st_starts else start
        m_end = max(st_ends) if st_ends else end
        rows.append(
            {
                "key": f"module:{mid}",
                "kind": "module",
                "id": mid,
                "parent_key": None,
                "module_id": mid,
                "title": m["name"],
                "name": m["name"],
                "start": m_start,
                "end": m_end,
                "plan_start": m_start,
                "plan_end": m_end,
            }
        )
        for s in m_stages:
            rows.append(
                {
                    "key": f"stage:{s['id']}",
                    "kind": "stage",
                    "id": s["id"],
                    "parent_key": f"module:{mid}",
                    "module_id": mid,
                    "stage_id": s["id"],
                    "stage_key": s["stage_key"],
                    "title": s["name"],
                    "name": s["name"],
                    "status": s["status"],
                    "progress": s["progress"],
                    "start": s["plan_start"],
                    "end": s["plan_end"],
                    "plan_start": s["plan_start"],
                    "plan_end": s["plan_end"],
                }
            )
            for t in tasks_by_parent.pop((mid, s["id"]), []):
                rows.append(_gantt_task_row(t, f"stage:{s['id']}"))
        for t in tasks_by_parent.pop((mid, None), []):
            rows.append(_gantt_task_row(t, f"module:{mid}"))

    dependencies: list[dict] = []
    for lid, src_id, dst_id in conn.execute(
        "SELECT id, src_id, dst_id FROM record_links WHERE type = 'depends' AND src_kind = 'task' AND dst_kind = 'task'"
    ).fetchall():
        if src_id in visible_task_ids and dst_id in visible_task_ids:
            dependencies.append({"id": lid, "from": f"task:{src_id}", "to": f"task:{dst_id}"})

    return {
        "rows": rows,
        "dependencies": dependencies,
        "range": {"start": start, "end": end},
    }


def _gantt_task_row(t: dict, parent_key: str) -> dict:
    dates = [d for d in (t["plan_start"], t["due_date"], t["actual_date"]) if d]
    start = min(dates) if dates else None
    end = max(dates) if dates else None
    return {
        "key": f"task:{t['id']}",
        "kind": "task",
        "id": t["id"],
        "parent_key": parent_key,
        "module_id": t["module_id"],
        "stage_id": t["stage_id"],
        "title": clean_title(t["title"]),
        "name": clean_title(t["title"]),
        "status": t["status"],
        "owner": t["owner"],
        "progress": 100 if t["status"] == "done" else 0,
        "plan_start": t["plan_start"],
        "due_date": t["due_date"],
        "actual_date": t["actual_date"],
        "start": start,
        "end": end,
        "order_no": t["order_no"],
    }


def graph_data(conn: sqlite3.Connection, module_id: int | None = None, limit: int = 600) -> dict:
    limit = max(1, min(int(limit), 2000))
    params: list[Any] = []
    where = ""
    if module_id is not None:
        where = "WHERE module_id = ?"
        params.append(module_id)
    nodes_rows = _dicts(
        conn.execute(
            f"SELECT {_NODE_COLS} FROM records {where} ORDER BY id DESC LIMIT ?",
            tuple([*params, limit + 1]),
        )
    )
    truncated = len(nodes_rows) > limit
    nodes_rows = nodes_rows[:limit]
    nodes = [_node_dict(r) for r in nodes_rows]
    if not nodes:
        return {"nodes": [], "edges": [], "truncated": False}

    node_keys = {n["key"] for n in nodes}
    node_ids_json = json.dumps([n["id"] for n in nodes])
    link_rows = _dicts(
        conn.execute(
            "SELECT id, src_kind, src_id, dst_kind, dst_id, type, progress_id FROM record_links "
            "WHERE src_id IN (SELECT value FROM json_each(?)) "
            "OR dst_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY id ASC LIMIT ?",
            (node_ids_json, node_ids_json, MAX_GRAPH_EDGES * 20),
        )
    )
    edges = []
    for r in link_rows:
        e = _edge_dict(r)
        if e["from"] in node_keys and e["to"] in node_keys:
            edges.append(e)
            if len(edges) > MAX_GRAPH_EDGES:
                break
    if len(edges) > MAX_GRAPH_EDGES:
        edges = edges[:MAX_GRAPH_EDGES]
        truncated = True
    return {"nodes": nodes, "edges": edges, "truncated": truncated}


def neighborhood_data(
    conn: sqlite3.Connection,
    root: str,
    depth: int = 1,
    types: str | list | tuple | None = None,
) -> dict:
    if not isinstance(root, str) or ":" not in root:
        raise field_error("root", "根节点格式应为 kind:id，例如 task:12")
    kind, _, raw_id = root.partition(":")
    if kind not in NODE_KINDS or not raw_id.isdigit() or not ident(int(raw_id)):
        raise field_error("root", "根节点格式应为 task:<id>、risk:<id> 或 agenda:<id>")
    depth = max(1, min(int(depth), 2))

    if types is None or types == "" or types == ():
        type_set: set[str] | None = None
    else:
        type_list = types.split(",") if isinstance(types, str) else list(types)
        for t in type_list:
            if t not in LINK_TYPES:
                raise field_error("types", f"不支持的关系类型: {t}")
        type_set = set(type_list) or None

    root_rows = _dicts(
        conn.execute(f"SELECT {_NODE_COLS} FROM records WHERE kind = ? AND id = ?", (kind, int(raw_id)))
    )
    if not root_rows:
        raise AppError("not_found", "根节点不存在", 404)

    root_node = _node_dict(root_rows[0])
    nodes_by_key: dict[str, dict] = {root_node["key"]: root_node}
    pair_to_key: dict[tuple[str, int], str] = {(kind, root_node["id"]): root_node["key"]}
    edges_by_id: dict[int, dict] = {}
    truncated = False

    frontier_pairs: list[tuple[str, int]] = [(kind, root_node["id"])]
    for _level in range(depth):
        if not frontier_pairs:
            break
        f_ids = sorted({pid for _, pid in frontier_pairs})
        ids_json = json.dumps(f_ids)
        sql = (
            "SELECT id, src_kind, src_id, dst_kind, dst_id, type, progress_id FROM record_links "
            "WHERE (src_id IN (SELECT value FROM json_each(?)) OR dst_id IN (SELECT value FROM json_each(?)))"
        )
        if type_set:
            sorted_types = sorted(type_set)
            sql += f" AND type IN ({_in_clause(sorted_types)})"
            link_rows = _dicts(conn.execute(sql, (ids_json, ids_json, *sorted_types)))
        else:
            link_rows = _dicts(conn.execute(sql, (ids_json, ids_json)))

        candidate_pairs: set[tuple[str, int]] = set()
        for r in link_rows:
            e = _edge_dict(r)
            edges_by_id[e["id"]] = e
            for pair in ((r["src_kind"], r["src_id"]), (r["dst_kind"], r["dst_id"])):
                if pair not in pair_to_key and pair[0] in NODE_KINDS:
                    candidate_pairs.add(pair)

        next_frontier: list[tuple[str, int]] = []
        if candidate_pairs and not truncated:
            cand_list = sorted(candidate_pairs)
            id_list = sorted({pid for _, pid in cand_list})
            fetched = _dicts(
                conn.execute(
                    f"SELECT {_NODE_COLS} FROM records WHERE id IN ({_in_clause(id_list)})",
                    tuple(id_list),
                )
            )
            fetched_by_pair = {(r["kind"], r["id"]): r for r in fetched}
            remaining = MAX_GRAPH_NODES - len(nodes_by_key)
            for pair in cand_list:
                nr = fetched_by_pair.get(pair)
                if nr is None:
                    continue
                if remaining <= 0:
                    truncated = True
                    break
                nd = _node_dict(nr)
                nodes_by_key[nd["key"]] = nd
                pair_to_key[pair] = nd["key"]
                next_frontier.append(pair)
                remaining -= 1
        frontier_pairs = next_frontier

    node_list = sorted(nodes_by_key.values(), key=lambda n: (n["key"] != root_node["key"], n["kind"], n["id"]))
    present_keys = set(nodes_by_key.keys())
    all_edges = [e for e in edges_by_id.values() if e["from"] in present_keys and e["to"] in present_keys]
    all_edges.sort(key=lambda e: e["id"])
    if len(all_edges) > MAX_GRAPH_EDGES:
        truncated = True
    return {"nodes": node_list, "edges": all_edges[:MAX_GRAPH_EDGES], "truncated": truncated}


def _snippet(text: str, needle: str, width: int = 80) -> str:
    text = " ".join((text or "").split())
    if not text:
        return ""
    pos = text.lower().find(needle.lower()) if needle else -1
    if pos < 0:
        return text[:width]
    start = max(0, pos - 20)
    end = min(len(text), pos + len(needle) + width // 2)
    return text[start:end]


def search_data(conn: sqlite3.Connection, q: str | None, limit: int = 20) -> dict:
    limit = max(1, min(int(limit), 100))
    query = (q or "").strip()
    if not query:
        return {"records": [], "modules": [], "stages": [], "requirements": []}

    records_out: list[dict] = []
    base_select = (
        "SELECT r.id, r.kind, r.title, r.status, r.module_id, r.stage_id, "
        "COALESCE(td.detail, rd.description, ad.detail, '') AS body "
        "FROM records r "
        "LEFT JOIN task_details td ON r.kind = 'task' AND td.record_id = r.id "
        "LEFT JOIN risk_details rd ON r.kind = 'risk' AND rd.record_id = r.id "
        "LEFT JOIN agenda_details ad ON r.kind = 'agenda' AND ad.record_id = r.id "
    )
    if len(query) >= 3:
        match_expr = '"' + query.replace('"', '""') + '"'
        sql = (
            base_select.replace("FROM records r", "FROM record_fts f JOIN records r ON r.id = f.rowid")
            + "WHERE record_fts MATCH ? ORDER BY bm25(record_fts, 10.0, 1.0, 0.5) ASC, r.id DESC LIMIT ?"
        )
        rows = _dicts(conn.execute(sql, (match_expr, limit)))
        for r in rows:
            title_hit = query.lower() in r["title"].lower()
            records_out.append(
                {
                    "key": f"{r['kind']}:{r['id']}",
                    "id": r["id"],
                    "kind": r["kind"],
                    "title": clean_title(r["title"]),
                    "snippet": _snippet(r["body"], query) if not title_hit else _snippet(r["title"], query),
                    "score": 1.0 if r["title"] == query else (0.8 if title_hit else 0.6),
                    "status": r["status"],
                    "module_id": r["module_id"],
                    "stage_id": r["stage_id"],
                }
            )
    else:
        like = f"%{escape_like(query)}%"
        sql = (
            base_select
            + "WHERE (r.title LIKE ? ESCAPE '\\' OR COALESCE(td.detail, rd.description, ad.detail, '') LIKE ? ESCAPE '\\') "
            "ORDER BY (r.title LIKE ? ESCAPE '\\') DESC, r.id DESC LIMIT ?"
        )
        rows = _dicts(conn.execute(sql, (like, like, like, limit)))
        for r in rows:
            title_hit = query.lower() in r["title"].lower()
            records_out.append(
                {
                    "key": f"{r['kind']}:{r['id']}",
                    "id": r["id"],
                    "kind": r["kind"],
                    "title": clean_title(r["title"]),
                    "snippet": _snippet(r["title"] if title_hit else r["body"], query),
                    "score": 0.8 if title_hit else 0.5,
                    "status": r["status"],
                    "module_id": r["module_id"],
                    "stage_id": r["stage_id"],
                }
            )

    like = f"%{escape_like(query)}%"
    modules_out = [
        {
            "key": f"module:{r['id']}",
            "id": r["id"],
            "kind": "module",
            "title": r["name"],
            "name": r["name"],
            "snippet": _snippet(r["note"] or "", query) or r["name"],
            "score": 0.9 if query.lower() in r["name"].lower() else 0.4,
            "archived": r["archived"],
        }
        for r in _dicts(
            conn.execute(
                "SELECT id, name, note, archived FROM modules WHERE kind = 'formal' AND (name LIKE ? ESCAPE '\\' OR COALESCE(note, '') LIKE ? ESCAPE '\\') "
                "ORDER BY archived ASC, order_no ASC LIMIT ?",
                (like, like, limit),
            )
        )
    ]
    stages_out = [
        {
            "key": f"stage:{r['id']}",
            "id": r["id"],
            "kind": "stage",
            "title": r["name"],
            "name": r["name"],
            "module_id": r["module_id"],
            "snippet": r["name"],
            "score": 0.9 if query.lower() in r["name"].lower() else 0.4,
        }
        for r in _dicts(
            conn.execute(
                "SELECT id, name, module_id FROM stages WHERE name LIKE ? ESCAPE '\\' ORDER BY module_id ASC, order_no ASC LIMIT ?",
                (like, limit),
            )
        )
    ]
    requirements_out = [
        {
            "key": f"requirement:{r['id']}",
            "id": r["id"],
            "kind": "requirement",
            "title": clean_title(r["title"]),
            "snippet": _snippet(r["title"] if query.lower() in r["title"].lower() else r["description"], query),
            "score": 0.9 if query.lower() in r["title"].lower() else 0.5,
            "status": r["status"],
            "module_id": r["module_id"],
        }
        for r in _dicts(
            conn.execute(
                "SELECT id, title, description, status, module_id FROM requirements "
                "WHERE title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\' ORDER BY proposed_at DESC, id ASC LIMIT ?",
                (like, like, limit),
            )
        )
    ]
    return {
        "records": records_out,
        "modules": modules_out,
        "stages": stages_out,
        "requirements": requirements_out,
    }


def list_saved_views(conn: sqlite3.Connection, view_kind: str | None = None) -> list[dict]:
    sql = "SELECT id, name, view_kind, config_json, is_default, updated_at FROM saved_views"
    params: tuple = ()
    if view_kind is not None:
        if view_kind not in VIEW_KINDS:
            raise field_error("view_kind", "未知的视图类型")
        sql += " WHERE view_kind = ?"
        params = (view_kind,)
    sql += " ORDER BY updated_at DESC, id ASC"
    return [_view_dict(r) for r in _dicts(conn.execute(sql, params))]


def get_saved_view(conn: sqlite3.Connection, view_id: str) -> dict | None:
    rows = _dicts(
        conn.execute(
            "SELECT id, name, view_kind, config_json, is_default, updated_at FROM saved_views WHERE id = ?",
            (view_id,),
        )
    )
    return _view_dict(rows[0]) if rows else None


def _view_dict(r: dict) -> dict:
    try:
        config = json.loads(r["config_json"])
    except ValueError:
        config = {}
    return {
        "id": r["id"],
        "name": r["name"],
        "view_kind": r["view_kind"],
        "config": config,
        "is_default": r["is_default"],
        "updated_at": r["updated_at"],
    }


def dashboard_summary(conn: sqlite3.Connection, module_id: int | None = None) -> dict:
    today = date.today()
    today_s = today.isoformat()
    end_s = (today + timedelta(days=13)).isoformat()

    where_h = "WHERE module_id = ?" if module_id is not None else ""
    h = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN kind = 'task' THEN 1 ELSE 0 END) AS task_count, "
        "SUM(CASE WHEN kind = 'task' AND status = 'done' THEN 1 ELSE 0 END) AS done_task_count, "
        "SUM(CASE WHEN kind = 'task' AND status = 'doing' THEN 1 ELSE 0 END) AS doing_count, "
        "SUM(CASE WHEN kind = 'task' AND status != 'done' AND due_date IS NOT NULL AND due_date < ? THEN 1 ELSE 0 END) AS overdue_count, "
        "SUM(CASE WHEN kind = 'risk' AND status = 'open' THEN 1 ELSE 0 END) AS open_risk_count, "
        "SUM(CASE WHEN kind = 'agenda' AND status = 'open' THEN 1 ELSE 0 END) AS open_agenda_count "
        f"FROM records {where_h}",
        tuple([today_s, module_id]) if module_id is not None else (today_s,),
    ).fetchone()
    task_count = int(h[1] or 0)
    done_count = int(h[2] or 0)
    health = {
        "total": int(h[0] or 0),
        "task_count": task_count,
        "done_task_count": done_count,
        "completion_rate": round(done_count / task_count, 4) if task_count else 0.0,
        "doing_count": int(h[3] or 0),
        "overdue_count": int(h[4] or 0),
        "open_risk_count": int(h[5] or 0),
        "open_agenda_count": int(h[6] or 0),
    }

    stage_status = [
        {"status": r[0], "count": int(r[1])}
        for r in conn.execute(
            "SELECT status, COUNT(*) FROM stages GROUP BY status ORDER BY status ASC"
        ).fetchall()
    ]
    risk_where = "kind = 'risk'" + (" AND module_id = ?" if module_id is not None else "")
    risk_status = [
        {"status": r[0], "count": int(r[1])}
        for r in conn.execute(
            f"SELECT status, COUNT(*) FROM records WHERE {risk_where} GROUP BY status ORDER BY status ASC",
            (module_id,) if module_id is not None else (),
        ).fetchall()
    ]
    owner_where = "kind = 'task' AND status != 'done'" + (" AND module_id = ?" if module_id is not None else "")
    owner_load = [
        {"owner": r[0], "count": int(r[1]), "doing_count": int(r[2] or 0)}
        for r in conn.execute(
            "SELECT COALESCE(NULLIF(TRIM(owner), ''), '未分配') AS owner_name, COUNT(*), "
            f"SUM(CASE WHEN status = 'doing' THEN 1 ELSE 0 END) FROM records WHERE {owner_where} "
            "GROUP BY owner_name ORDER BY COUNT(*) DESC, owner_name ASC LIMIT 10",
            (module_id,) if module_id is not None else (),
        ).fetchall()
    ]

    due_params: list[Any] = [today_s, end_s]
    due_sql = (
        "SELECT due_date, COUNT(*) FROM records WHERE kind = 'task' AND status != 'done' "
        "AND due_date >= ? AND due_date <= ?"
    )
    if module_id is not None:
        due_sql += " AND module_id = ?"
        due_params.append(module_id)
    due_sql += " GROUP BY due_date ORDER BY due_date ASC"
    due_map = {r[0]: int(r[1]) for r in conn.execute(due_sql, tuple(due_params)).fetchall()}
    due_trend = [
        {
            "date": (today + timedelta(days=i)).isoformat(),
            "count": due_map.get((today + timedelta(days=i)).isoformat(), 0),
        }
        for i in range(14)
    ]

    recent_audit = _dicts(
        conn.execute(
            "SELECT id, workspace_revision, actor, source, command_type, entity_kind, entity_id, created_at "
            "FROM audit_log ORDER BY id DESC LIMIT 20"
        )
    )
    return {
        "health": health,
        "stage_status": stage_status,
        "risk_status": risk_status,
        "owner_load": owner_load,
        "due_trend": due_trend,
        "recent_audit": recent_audit,
    }

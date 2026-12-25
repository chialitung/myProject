"""Read-only Copilot tools with strict Pydantic args and bounded result sizes."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.records.queries import get_record_detail, query_records
from app.modules.requirements.queries import list_requirements

MAX_TOOL_LIMIT = 50


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _clamp_limit(cls, v, info):
        if info.field_name == "limit" and v is not None:
            try:
                return max(1, min(MAX_TOOL_LIMIT, int(v)))
            except (TypeError, ValueError):
                return 20
        return v


class SearchRecordsArgs(_StrictArgs):
    query: str = ""
    kind: Literal["task", "risk", "agenda"] | None = None
    status: str | None = None
    limit: int = 20


class GetRecordDetailArgs(_StrictArgs):
    ref: str = Field(min_length=3, max_length=64)

    @field_validator("ref")
    @classmethod
    def _valid_ref(cls, v: str) -> str:
        parts = v.split(":")
        if len(parts) != 2 or parts[0] not in ("task", "risk", "agenda") or not parts[1].isdigit():
            raise ValueError("ref 格式须为 task:12 / risk:3 / agenda:5")
        return v


class GetNeighborsArgs(GetRecordDetailArgs):
    depth: int = 1


class SummarizeRisksArgs(_StrictArgs):
    module_id: int | None = None
    horizon_days: int = 14


class GetGanttWindowArgs(_StrictArgs):
    start: str
    end: str
    module_id: int | None = None
    limit: int = 50

    @field_validator("start", "end")
    @classmethod
    def _iso_date(cls, v: str) -> str:
        if date.fromisoformat(str(v)).isoformat() != str(v):
            raise ValueError("日期须为 YYYY-MM-DD")
        return v


class SearchRequirementsArgs(_StrictArgs):
    query: str | None = None
    status: str | None = None
    limit: int = 20


class GetWeeklyFactsArgs(_StrictArgs):
    report_date: str

    @field_validator("report_date")
    @classmethod
    def _iso_date(cls, v: str) -> str:
        if date.fromisoformat(str(v)).isoformat() != str(v):
            raise ValueError("日期须为 YYYY-MM-DD")
        return v


TOOL_ARG_MODELS = {
    "search_records": SearchRecordsArgs,
    "get_record_detail": GetRecordDetailArgs,
    "get_neighbors": GetNeighborsArgs,
    "summarize_risks": SummarizeRisksArgs,
    "get_gantt_window": GetGanttWindowArgs,
    "search_requirements": SearchRequirementsArgs,
    "get_weekly_facts": GetWeeklyFactsArgs,
}


def _ref_of(kind: str, rid: Any) -> str:
    return f"{kind}:{rid}"


def _compact_record(d: dict) -> dict:
    out = {
        "ref": _ref_of(d["kind"], d["id"]),
        "kind": d["kind"],
        "id": d["id"],
        "title": d["title"],
        "status": d.get("status"),
        "module_id": d.get("module_id"),
        "stage_id": d.get("stage_id"),
        "owner": d.get("owner"),
        "due_date": d.get("due_date"),
    }
    for k in ("detail", "desc", "description", "conclusion", "result", "action", "agenda_type"):
        if d.get(k) not in (None, ""):
            out[k] = str(d[k])[:240]
    if d.get("progress"):
        out["progress"] = [
            {"date": p.get("date"), "body": str(p.get("body") or "")[:160]}
            for p in d["progress"][-5:]
        ]
    return out


def _search_records(conn: sqlite3.Connection, a: SearchRecordsArgs) -> dict:
    params: dict[str, Any] = {"limit": min(a.limit, 50)}
    if a.kind:
        params["kind"] = a.kind
    if a.status:
        params["status"] = a.status
    if a.query.strip():
        params["q"] = a.query.strip()
    res = query_records(conn, params)
    items = []
    for row in (res.get("items") or [])[: a.limit]:
        items.append(_compact_record(row))
    truncated = bool((res.get("page") or {}).get("has_more")) or len(res.get("items") or []) > a.limit
    return {
        "items": items,
        "count": len(items),
        "truncated": truncated,
        "refs": [it["ref"] for it in items],
    }


def _get_record_detail_tool(conn: sqlite3.Connection, a: GetRecordDetailArgs) -> dict:
    kind, sid = a.ref.split(":", 1)
    detail = get_record_detail(conn, kind, int(sid))
    if detail is None:
        return {"error": f"记录不存在：{a.ref}", "items": [], "refs": []}
    item = _compact_record(detail)
    return {"item": item, "items": [item], "count": 1, "truncated": False, "refs": [item["ref"]]}


def _get_neighbors(conn: sqlite3.Connection, a: GetNeighborsArgs) -> dict:
    depth = max(1, min(2, int(a.depth)))
    visited: set[str] = {a.ref}
    frontier: list[str] = [a.ref]
    edges: list[dict] = []
    nodes: dict[str, dict] = {}

    for ref in list(frontier):
        kind, sid = ref.split(":", 1)
        d = get_record_detail(conn, kind, int(sid))
        if d is not None:
            nodes[ref] = _compact_record(d)

    for _level in range(depth):
        next_frontier: list[str] = []
        for ref in frontier[:50]:
            kind, sid = ref.split(":", 1)
            rows = conn.execute(
                "SELECT src_kind, src_id, dst_kind, dst_id, type FROM record_links "
                "WHERE (src_kind = ? AND src_id = ?) OR (dst_kind = ? AND dst_id = ?) LIMIT 60",
                (kind, int(sid), kind, int(sid)),
            ).fetchall()
            for sk, si, dk, di, ltype in rows:
                src_ref, dst_ref = f"{sk}:{si}", f"{dk}:{di}"
                edges.append({"from": src_ref, "to": dst_ref, "type": ltype})
                for other_ref in (src_ref, dst_ref):
                    if other_ref not in visited and len(visited) < MAX_TOOL_LIMIT:
                        visited.add(other_ref)
                        next_frontier.append(other_ref)
                        okind, osid = other_ref.split(":", 1)
                        od = get_record_detail(conn, okind, int(osid))
                        if od is not None:
                            nodes[other_ref] = _compact_record(od)
        frontier = next_frontier
        if not frontier or len(nodes) >= MAX_TOOL_LIMIT:
            break

    items = list(nodes.values())[:MAX_TOOL_LIMIT]
    return {
        "items": items,
        "nodes": items,
        "edges": edges[:100],
        "count": len(items),
        "truncated": len(nodes) > MAX_TOOL_LIMIT,
        "refs": [it["ref"] for it in items],
    }


def _summarize_risks(conn: sqlite3.Connection, a: SummarizeRisksArgs) -> dict:
    horizon = max(1, min(365, int(a.horizon_days)))
    today_row = conn.execute("SELECT business_date FROM workspace_meta WHERE id = 1").fetchone()
    today_s = (today_row[0] if today_row and today_row[0] else date.today().isoformat())[:10]
    base_date = date.fromisoformat(today_s)
    limit_s = (base_date + timedelta(days=horizon)).isoformat()
    where = ["r.kind = 'risk'"]
    params: list[Any] = []
    if a.module_id is not None:
        where.append("r.module_id = ?")
        params.append(int(a.module_id))
    sql = (
        "SELECT r.id FROM records r WHERE " + " AND ".join(where)
        + " ORDER BY CASE WHEN r.status = 'open' THEN 0 ELSE 1 END, r.due_date IS NULL, r.due_date LIMIT ?"
    )
    params.append(MAX_TOOL_LIMIT)
    rows = conn.execute(sql, params).fetchall()
    items = []
    for (rid,) in rows:
        d = get_record_detail(conn, "risk", int(rid))
        if d is not None:
            items.append(_compact_record(d))
    in_horizon = [
        it for it in items
        if it.get("due_date") and str(it["due_date"]) <= limit_s and it.get("status") == "open"
    ]
    return {
        "items": items[:MAX_TOOL_LIMIT],
        "open_count": sum(1 for it in items if it.get("status") == "open"),
        "due_within_horizon_count": len(in_horizon),
        "horizon_days": horizon,
        "truncated": len(items) >= MAX_TOOL_LIMIT,
        "refs": [it["ref"] for it in items[:MAX_TOOL_LIMIT]],
    }


def _get_gantt_window(conn: sqlite3.Connection, a: GetGanttWindowArgs) -> dict:
    sql = (
        "SELECT s.id, s.module_id, s.stage_key, s.name, s.status, s.plan_start, s.plan_end, s.progress, m.name AS module_name "
        "FROM stages s LEFT JOIN modules m ON m.id = s.module_id WHERE "
    )
    conds = ["s.plan_end >= ?", "s.plan_start <= ?"]
    qparams: list[Any] = [a.start, a.end]
    if a.module_id is not None:
        conds.append("s.module_id = ?")
        qparams.append(int(a.module_id))
    lim = min(a.limit, MAX_TOOL_LIMIT)
    qparams.append(lim + 1)
    rows = conn.execute(sql + " AND ".join(conds) + " ORDER BY s.plan_start, s.id LIMIT ?", qparams).fetchall()
    items = []
    for r in rows[:lim]:
        items.append({
            "ref": f"stage:{r[0]}",
            "stage_id": int(r[0]),
            "module_id": r[1],
            "stage_key": r[2],
            "name": r[3],
            "status": r[4],
            "plan_start": r[5],
            "plan_end": r[6],
            "progress": r[7],
            "module_name": r[8],
        })
    return {
        "items": items,
        "count": len(items),
        "truncated": len(rows) > lim,
        "refs": [it["ref"] for it in items],
    }


def _search_requirements(conn: sqlite3.Connection, a: SearchRequirementsArgs) -> dict:
    rows = list_requirements(conn, status=a.status)
    q = (a.query or "").strip()
    if q:
        rows = [r for r in rows if q in str(r.get("title") or "") or q in str(r.get("description") or "") or q in str(r.get("id") or "")]
    lim = min(a.limit, MAX_TOOL_LIMIT)
    items = []
    for r in rows[:lim]:
        items.append({
            "ref": f"requirement:{r['id']}",
            "id": r["id"],
            "title": r["title"],
            "status": r["status"],
            "module_id": r.get("module_id"),
            "version": r.get("version"),
            "requester": r.get("requester"),
            "description": str(r.get("description") or "")[:200],
        })
    return {
        "items": items,
        "count": len(items),
        "truncated": len(rows) > lim,
        "refs": [it["ref"] for it in items],
    }


def _get_weekly_facts(conn: sqlite3.Connection, a: GetWeeklyFactsArgs) -> dict:
    d0 = date.fromisoformat(a.report_date)
    week_start = (d0 - timedelta(days=d0.weekday())).isoformat()
    task_rows = query_records(conn, {"kind": "task", "limit": 50}).get("items") or []
    risk_rows = query_records(conn, {"kind": "risk", "status": "open", "limit": 50}).get("items") or []
    done_tasks = [t for t in task_rows if t.get("status") == "done"]
    overdue_tasks = [t for t in task_rows if t.get("status") != "done" and t.get("due_date") and t["due_date"] < d0.isoformat()]
    modules = [
        {"ref": f"module:{r[0]}", "module_id": int(r[0]), "name": r[1]}
        for r in conn.execute("SELECT id, name FROM modules WHERE archived = 0 AND kind = 'formal' ORDER BY order_no, id LIMIT 30").fetchall()
    ]
    items = [
        _compact_record(t) for t in (done_tasks[:15] + overdue_tasks[:15])
    ]
    refs = list(dict.fromkeys([it["ref"] for it in items] + [m["ref"] for m in modules]))
    return {
        "week_start": week_start,
        "report_date": a.report_date,
        "done_tasks_count": len(done_tasks),
        "open_risks_count": len(risk_rows),
        "overdue_tasks_count": len(overdue_tasks),
        "modules_count": len(modules),
        "modules": modules,
        "items": items[:MAX_TOOL_LIMIT],
        "refs": refs[:MAX_TOOL_LIMIT],
    }


_DISPATCH = {
    "search_records": _search_records,
    "get_record_detail": _get_record_detail_tool,
    "get_neighbors": _get_neighbors,
    "summarize_risks": _summarize_risks,
    "get_gantt_window": _get_gantt_window,
    "search_requirements": _search_requirements,
    "get_weekly_facts": _get_weekly_facts,
}


def execute_tool(conn: sqlite3.Connection, tool_name: str, args: dict | None) -> dict[str, Any]:
    if tool_name not in TOOL_ARG_MODELS:
        return {"error": f"未知工具：{tool_name}", "refs": [], "items": []}
    model_cls = TOOL_ARG_MODELS[tool_name]
    try:
        parsed = model_cls.model_validate(args or {})
    except Exception as exc:
        return {"error": f"工具参数校验失败：{type(exc).__name__}", "refs": [], "items": []}
    try:
        out = _DISPATCH[tool_name](conn, parsed)
    except Exception as exc:
        return {"error": f"工具执行失败：{type(exc).__name__}", "refs": [], "items": []}
    refs = [r for r in (out.get("refs") or []) if isinstance(r, str)]
    out["refs"] = list(dict.fromkeys(refs))[:MAX_TOOL_LIMIT]
    return out

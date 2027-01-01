"""Pure-synthetic 1.0 SQLite backup + camelCase JSON builders (no 1.0 code imported)."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

MAP = {
    "project": "name description startDate endDate status",
    "module": "orderNo name note code source funcCount",
    "stage": "moduleId stageKey name seq planStart planEnd actualStart actualEnd status progress isEstimated nextAction note",
    "task": "stageId detail owner planStart dueDate actualDate result status orderNo needInfo",
    "risk": "moduleId stageId taskId desc action owner due status note createdAt resolvedAt",
    "agenda": "type detail status owner createdAt doneDate conclusion completionTaskId completionTaskPending",
    "progress": "date body createdSeq",
}


def pack(kind: str, r: dict) -> dict:
    fields = {k: ("description" if k == "desc" else re.sub(r"([A-Z])", r"_\1", k).lower()) for k in MAP[kind].split()}
    skip = {"id"} | set(fields)
    if kind in ("task", "risk", "agenda"):
        skip |= {"title", "progress", "sourceProgress"}
    if kind == "agenda":
        skip |= {"taskIds", "riskIds"}
    shape = {
        "fields": [k for k in fields if k in r],
        "bool": [k for k in fields if type(r.get(k)) is bool],
        "blank": [k for k in fields if r.get(k) == ""],
    }
    if kind == "stage" and type(r.get("progress")) is float:
        shape["float_progress"] = True
    if kind in ("task", "risk", "agenda"):
        shape.update(progress="progress" in r, null_source="sourceProgress" in r and not r["sourceProgress"])
    values = {col: (r.get(k) if r.get(k) != "" else None) for k, col in fields.items()}
    return {**values, "shape": json.dumps(shape, ensure_ascii=False), "legacy_extra": json.dumps({k: v for k, v in r.items() if k not in skip}, ensure_ascii=False)}


def create_synthetic_schema(conn: sqlite3.Connection) -> None:
    """Only the offline snapshot columns exercised by the 2.0 importer."""
    for table, kind, keys in (
        ("projects", "project", "id PRIMARY KEY, board_revision, timezone, envelope"),
        ("modules", "module", "project_id, legacy_id, position"),
        ("stages", "stage", "project_id, legacy_id, position"),
        ("tasks", "task", "project_id, legacy_id, position"),
        ("risks", "risk", "project_id, legacy_id, position"),
        ("agenda", "agenda", "project_id, legacy_id, position"),
        ("progress_entries", "progress", "project_id, kind, owner_id, progress_id, position"),
    ):
        columns = ", ".join(pack(kind, {}))
        conn.execute(f"CREATE TABLE {table} ({keys}, {columns})")
    conn.executescript("""
        CREATE TABLE records (project_id, kind, legacy_id, title, revision, modified_at);
        CREATE TABLE progress_record_links (project_id, kind, legacy_id, source_kind, source_id, progress_id, legacy_extra);
        CREATE TABLE agenda_tasks (project_id, agenda_id, task_id, position);
        CREATE TABLE agenda_risks (project_id, agenda_id, risk_id, position);
        CREATE TABLE record_links (project_id, from_kind, from_id, to_kind, to_id, position, type, progress_id, signature, legacy_extra);
        CREATE TABLE requirements (id PRIMARY KEY, project_id, module_id, title, requester, proposed_at, description, status, target_version, reason);
        CREATE TABLE requirement_progress (owner, id, date, body);
        CREATE TABLE requirement_links (source, target, type);
        CREATE TABLE sequences (kind PRIMARY KEY, next_id);
    """)


def sample_v1_json() -> dict:
    """camelCase snapshot with cross-kind duplicate IDs (task 1 == risk 1 == agenda 1)."""
    return {
        "version": 2, "_riskV2": 1, "_relV2": 1,
        "project": {"id": 1, "name": "合成迁移项目", "description": "离线合成数据", "status": "in_progress", "startDate": "2026-12-01", "endDate": "2026-12-30"},
        "modules": [
            {"id": 1, "projectId": 1, "name": "合成模块甲", "code": "MA", "orderNo": 1, "note": ""},
            {"id": 2, "projectId": 1, "name": "合成模块乙", "orderNo": 2},
        ],
        "stages": [
            {"id": 1, "moduleId": 1, "seq": 1, "stageKey": "dev", "name": "开发实施", "status": "in_progress", "planStart": "2026-12-01", "planEnd": "2026-12-20", "progress": 50},
            {"id": 2, "moduleId": 1, "seq": 2, "stageKey": "st", "name": "系统测试", "status": "not_started", "planStart": "2026-12-21", "planEnd": "2026-12-25", "progress": 0},
            {"id": 3, "moduleId": 2, "seq": 1, "stageKey": "uat", "name": "用户验收", "status": "in_progress", "planStart": "2026-12-10", "planEnd": "2026-12-28", "progress": 20.5},
        ],
        "tasks": [
            {
                "id": 1, "stageId": 1, "title": "工作项甲", "detail": "详情甲", "owner": "张三",
                "planStart": "2026-12-02", "dueDate": "2026-12-15", "status": "todo", "orderNo": 1,
                "progress": [{"id": "p1", "date": "2026-12-05", "body": "任务甲进展"}, {"id": "p-nodate", "body": "缺日期历史进展正文"}],
            },
            {
                "id": 2, "stageId": 1, "title": "工作项乙", "detail": "详情乙", "owner": "赵六",
                "planStart": "2026-12-03", "dueDate": "2026-12-16", "status": "doing", "orderNo": 2,
                "progress": [],
                "sourceProgress": {"record": "risk:1", "progressId": "rp1"},
            },
        ],
        "risks": [
            {
                "id": 1, "moduleId": 1, "stageId": 1, "title": "风险甲", "desc": "风险描述甲", "action": "应对措施甲",
                "owner": "李四", "due": "2026-12-18", "status": "open", "createdAt": "2026-12-01",
                "progress": [{"id": "rp1", "date": "2026-12-06", "body": "风险跟踪进展"}],
            },
            {
                "id": 2, "moduleId": 2, "stageId": 3, "title": "风险乙", "desc": "风险描述乙", "action": "措施乙",
                "owner": "王五", "status": "resolved", "resolvedAt": "2026-12-19", "progress": [],
            },
        ],
        "agenda": [
            {
                "id": 1, "moduleId": 1, "stageId": 1, "title": "事项甲", "type": "decide", "detail": "决策议题",
                "status": "open", "owner": "王五", "createdAt": "2026-12-01", "taskIds": [1], "riskIds": [1],
                "completionTaskId": None, "completionTaskPending": False, "progress": [],
            },
            {
                "id": 2, "moduleId": 2, "stageId": 3, "title": "事项乙", "type": "report", "detail": "汇报事项",
                "status": "done", "owner": "赵六", "doneDate": "2026-12-12", "conclusion": "已汇报",
                "taskIds": [], "riskIds": [2], "progress": [],
            },
        ],
        "recordLinks": [
            {"type": "depends", "from": "task:2", "to": "task:1"},
            {"type": "related", "from": "risk:1", "to": "task:1"},
            {"type": "next", "from": "agenda:1", "to": "risk:1"},
            {"type": "progress", "from": "task:1", "to": "task:2", "progressId": "p1"},
        ],
        "links": [],
        "requirementPool": {
            "items": [
                {
                    "id": "REQ-A", "moduleId": 1, "title": "需求甲", "requester": "客户甲",
                    "proposedAt": "2026-12-02", "description": "需求描述甲", "status": "review",
                    "version": "", "reason": "",
                    "progress": [{"id": "initial", "date": "2026-12-02", "body": "需求描述甲"}],
                },
                {
                    "id": "REQ-B", "moduleId": 2, "title": "需求乙", "requester": "客户乙",
                    "proposedAt": "2026-12-03", "description": "需求描述乙", "status": "scheduled",
                    "version": "v2.1", "reason": "",
                    "progress": [{"id": "initial", "date": "2026-12-03", "body": "需求描述乙"}],
                },
            ],
            "links": [{"from": "REQ-B", "to": "REQ-A", "type": "contains"}],
        },
    }


def build_v1_sqlite(path: Path, board: dict | None = None) -> Path:
    board = board or sample_v1_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        create_synthetic_schema(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('0002_requirements')")

        p = board["project"]
        pk = pack("project", p)
        conn.execute(
            f"INSERT INTO projects (id, board_revision, timezone, envelope, {', '.join(pk.keys())}) "
            f"VALUES (1, 7, 'UTC', ?, {', '.join('?' * len(pk))})",
            (json.dumps({}), *pk.values()),
        )
        for pos, m in enumerate(board["modules"]):
            row = pack("module", m)
            conn.execute(
                f"INSERT INTO modules (project_id, legacy_id, position, {', '.join(row.keys())}) "
                f"VALUES (1, ?, ?, {', '.join('?' * len(row))})",
                (m["id"], pos, *row.values()),
            )
        for pos, s in enumerate(board["stages"]):
            row = pack("stage", s)
            conn.execute(
                f"INSERT INTO stages (project_id, legacy_id, position, {', '.join(row.keys())}) "
                f"VALUES (1, ?, ?, {', '.join('?' * len(row))})",
                (s["id"], pos, *row.values()),
            )
        for kind, table in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
            for pos, r in enumerate(board.get(table) or []):
                conn.execute(
                    "INSERT INTO records (project_id, kind, legacy_id, title, revision, modified_at) VALUES (1, ?, ?, ?, 7, '2026-12-10T00:00:00+00:00')",
                    (kind, r["id"], r.get("title"),),
                )
                row = pack(kind, r)
                cols = ["project_id", "legacy_id", "position", *row.keys()]
                vals = [1, r["id"], pos, *row.values()]
                conn.execute(
                    f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    vals,
                )
                for ppos, prog in enumerate(r.get("progress") or []):
                    pr = pack("progress", prog)
                    conn.execute(
                        f"INSERT INTO progress_entries (project_id, kind, owner_id, progress_id, position, {', '.join(pr.keys())}) "
                        f"VALUES (1, ?, ?, ?, ?, {', '.join('?' * len(pr))})",
                        (kind, r["id"], prog["id"], ppos, *pr.values()),
                    )
                if r.get("sourceProgress"):
                    sp = r["sourceProgress"]
                    sk, sid = sp["record"].split(":")
                    extra = {k: v for k, v in sp.items() if k not in ("record", "progressId")}
                    conn.execute(
                        "INSERT INTO progress_record_links (project_id, kind, legacy_id, source_kind, source_id, progress_id, legacy_extra) VALUES (1, ?, ?, ?, ?, ?, ?)",
                        (kind, r["id"], sk, int(sid), sp["progressId"], json.dumps(extra, ensure_ascii=False)),
                    )
            for r in board.get(table) or []:
                if kind == "agenda":
                    for tpos, tid in enumerate(r.get("taskIds") or []):
                        conn.execute("INSERT INTO agenda_tasks VALUES (1, ?, ?, ?)", (r["id"], tid, tpos))
                    for rpos, rid in enumerate(r.get("riskIds") or []):
                        conn.execute("INSERT INTO agenda_risks VALUES (1, ?, ?, ?)", (r["id"], rid, rpos))

        for epos, e in enumerate(board.get("recordLinks") or []):
            fk, fi = e["from"].split(":")
            tk, ti = e["to"].split(":")
            conn.execute(
                "INSERT INTO record_links (project_id, from_kind, from_id, to_kind, to_id, position, type, progress_id, signature, legacy_extra) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, '{}')",
                (fk, int(fi), tk, int(ti), epos, e["type"], e.get("progressId"), f"sig-{epos}"),
            )

        pool = board.get("requirementPool") or {}
        for it in pool.get("items") or []:
            conn.execute(
                "INSERT INTO requirements (id, project_id, module_id, title, requester, proposed_at, description, status, target_version, reason) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (it["id"], it["moduleId"], it["title"], it["requester"], it["proposedAt"], it["description"], it["status"], it.get("version") or "", it.get("reason") or ""),
            )
            for p in it.get("progress") or []:
                conn.execute("INSERT INTO requirement_progress VALUES (?, ?, ?, ?)", (it["id"], p["id"], p["date"], p["body"]))
        for le in pool.get("links") or []:
            conn.execute("INSERT INTO requirement_links VALUES (?, ?, ?)", (le["from"], le["to"], le["type"]))

        conn.execute("INSERT INTO sequences VALUES ('task', 50), ('risk', 40), ('agenda', 30), ('module', 5), ('stage', 9)")
        conn.commit()
    finally:
        conn.close()
    return path

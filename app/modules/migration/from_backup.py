"""Read 1.0 offline SQLite backups (immutable read-only) and normalize JSON snapshots.

Never imports 1.0 application code and never opens 1.0 live state files for writing.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.errors import AppError

SQLITE_MAGIC = b"SQLite format 3\x00"
LIVE_MESSAGE = "请先在 1.0 配置页导出离线备份后再迁移，禁止直接读取运行库"
LIVE_STATE_DIRS = tuple(
    dict.fromkeys(
        [
            Path("/home/chialitung/.local/state/tm-board"),
            Path.home() / ".local/state/tm-board",
        ]
    )
)

_V1_FIELDS = {
    "project": "name description startDate endDate status",
    "module": "orderNo name note code source funcCount",
    "stage": "moduleId stageKey name seq planStart planEnd actualStart actualEnd status progress isEstimated nextAction note",
    "task": "stageId detail owner planStart dueDate actualDate result status orderNo needInfo",
    "risk": "moduleId stageId taskId desc action owner due status note createdAt resolvedAt",
    "agenda": "type detail status owner createdAt doneDate conclusion completionTaskId completionTaskPending",
    "progress": "date body createdSeq",
}


def _v1_col(k: str) -> str:
    if k == "desc":
        return "description"
    out = []
    for ch in k:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


_V1_MAP = {
    kind: {k: _v1_col(k) for k in words.split()} for kind, words in _V1_FIELDS.items()
}

_COMMON_FIELD_MAP = {
    "stageKey": "stage_key",
    "moduleId": "module_id",
    "stageId": "stage_id",
    "taskId": "task_id",
    "dueDate": "due_date",
    "planStart": "plan_start",
    "planEnd": "plan_end",
    "actualStart": "actual_start",
    "actualEnd": "actual_end",
    "actualDate": "actual_date",
    "doneDate": "done_date",
    "createdAt": "created_at",
    "updatedAt": "updated_at",
    "taskIds": "task_ids",
    "riskIds": "risk_ids",
    "completionTaskId": "completion_task_id",
    "completionTaskPending": "completion_task_pending",
    "needInfo": "need_info",
    "sourceProgress": "source_progress",
    "orderNo": "order_no",
    "progressId": "progress_id",
    "progressKey": "progress_key",
    "isEstimated": "is_estimated",
    "riskDesc": "risk_desc",
    "riskAction": "risk_action",
    "riskOwner": "risk_owner",
    "riskDue": "risk_due",
    "proposedAt": "proposed_at",
    "targetVersion": "version",
    "target_version": "version",
    "funcCount": "func_count",
    "startDate": "start_date",
    "endDate": "end_date",
    "createdSeq": "created_seq",
    "projectId": "project_id",
}

MODULE_KNOWN = {
    "id", "code", "name", "source", "note", "order_no", "archived", "created_at", "updated_at",
}
STAGE_KNOWN = {
    "id", "module_id", "seq", "stage_key", "name", "status", "plan_start", "plan_end",
    "actual_start", "actual_end", "progress", "next_action", "note", "actual_end_source",
    "is_estimated", "archived", "order_no", "created_at", "updated_at",
}
RECORD_KNOWN = {
    "id", "title", "status", "module_id", "stage_id", "owner", "order_no", "plan_start",
    "due_date", "actual_date", "created_at", "updated_at", "source_progress", "need_info",
    "revision", "detail", "result", "risk_desc", "risk_action", "risk_owner", "risk_due",
    "desc", "description", "action", "note", "due", "resolved_at", "agenda_type", "type",
    "conclusion", "done_date", "completion_task_id", "completion_task_pending",
    "task_ids", "risk_ids", "progress", "task_id",
}


def _snake_keys(d: dict, known: set[str] | None = None) -> dict:
    out = {}
    for k, v in d.items():
        nk = _COMMON_FIELD_MAP.get(k, k)
        out[nk] = v
    if known is not None:
        for nk in list(out):
            if nk not in known:
                # Preserve unknown legacy extension fields via extra_json-compatible key.
                continue
    return out


def _json_load(value: Any, default: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    if isinstance(value, (dict, list)):
        return value
    return default


def _unpack_v1_row(kind: str, row: sqlite3.Row | dict) -> dict:
    """Reproduce 1.0 mapper.unpack from columns + shape metadata + legacy_extra.

    Also tolerates synthetic backups where `shape` holds a full camelCase dict.
    """
    r = dict(row)
    shape = _json_load(r.get("shape"), {})
    extra = _json_load(r.get("legacy_extra"), {})
    if not isinstance(extra, dict):
        extra = {}

    if isinstance(shape, dict) and "fields" in shape:
        data: dict[str, Any] = dict(extra)
        fields = shape.get("fields") or []
        bools = set(shape.get("bool") or [])
        blanks = set(shape.get("blank") or [])
        mapping = _V1_MAP[kind]
        for k in fields:
            col = mapping.get(k)
            if col is None:
                continue
            value = r.get(col)
            if k in bools:
                data[k] = bool(value)
            elif k in blanks:
                data[k] = ""
            else:
                data[k] = value
        if shape.get("float_progress") and data.get("progress") is not None:
            data["progress"] = float(data["progress"])
        if kind in ("task", "risk", "agenda"):
            if shape.get("progress"):
                data["progress"] = []
            if shape.get("null_source"):
                data["sourceProgress"] = None
        return data

    if isinstance(shape, dict):
        data = {**extra, **_snake_keys(shape)}
        mapping = _V1_MAP[kind]
        for ck, col in mapping.items():
            if r.get(col) is not None and _COMMON_FIELD_MAP.get(ck, ck) not in data:
                data[_COMMON_FIELD_MAP.get(ck, ck)] = r.get(col)
        return data

    data = {**extra}
    for ck, col in _V1_MAP[kind].items():
        if r.get(col) is not None:
            data[ck] = r.get(col)
    return data


def is_live_state_path(resolved: Path) -> bool:
    for d in LIVE_STATE_DIRS:
        dl = d.resolve(strict=False)
        if resolved == dl or resolved.is_relative_to(dl):
            return True
    for name in ("board.sqlite3", "board.test.sqlite3"):
        if resolved.name == name and resolved.parent == Path("/home/chialitung/.local/state/tm-board"):
            return True
    return False


def validate_backup_file(path: str | Path) -> Path:
    if path is None or not str(path).strip():
        raise AppError("invalid_backup_source", "必须指定 1.0 离线备份文件", 400)
    raw = Path(path).expanduser()
    try:
        resolved = raw.resolve(strict=False)
    except OSError as exc:
        raise AppError("invalid_backup_source", f"无法解析备份路径: {exc}", 400) from exc
    if is_live_state_path(resolved):
        raise AppError("live_backup_forbidden", LIVE_MESSAGE, 403)
    if raw.is_symlink() or os.path.islink(raw):
        raise AppError("invalid_backup_source", "离线备份路径不能是符号链接", 400)
    try:
        st = os.lstat(raw)
    except OSError as exc:
        raise AppError("invalid_backup_source", f"离线备份文件不存在或不可读: {exc}", 400) from exc
    if not stat.S_ISREG(st.st_mode):
        raise AppError("invalid_backup_source", "离线备份必须是普通文件", 400)
    if st.st_nlink != 1:
        raise AppError("invalid_backup_source", "离线备份不能是硬链接别名（链接数须为 1）", 400)
    with open(resolved, "rb") as fh:
        header = fh.read(16)
    if header != SQLITE_MAGIC:
        raise AppError("invalid_backup_source", "文件不是有效的 SQLite 数据库（文件头不匹配）", 400)
    return resolved


def open_backup_readonly(path: str | Path) -> sqlite3.Connection:
    resolved = validate_backup_file(path)
    uri = f"file:{quote(str(resolved), safe='/')}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def read_backup_snapshot(path: str | Path) -> dict[str, Any]:
    """Extract a camelCase 1.0 board snapshot from an offline 1.0 SQLite backup."""
    resolved = validate_backup_file(path)
    before_sha = sha256_file(resolved)
    conn = open_backup_readonly(resolved)
    try:
        if _table_exists(conn, "schema_migrations") and not _table_exists(conn, "legacy_extra"):
            has_legacy = any(
                r[1] == "legacy_id"
                for r in conn.execute("PRAGMA table_info(modules)").fetchall()
            ) if _table_exists(conn, "modules") else False
            if not has_legacy:
                from app.modules.views.infrastructure.export_repo import load_export_snapshot

                snap = load_export_snapshot(conn, int(conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()[0]))
                snap["_source_kind"] = "v2_backup"
                after_sha = sha256_file(resolved)
                if after_sha != before_sha:
                    raise AppError("source_changed", "读取期间源备份文件发生变化", 409)
                return snap
        if not _table_exists(conn, "projects") or not _table_exists(conn, "modules"):
            raise AppError("invalid_backup_source", "备份库缺少 1.0 核心表，无法识别为看板离线备份", 400)

        board: dict[str, Any] = {
            "version": 2, "_riskV2": 1, "_relV2": 1,
            "modules": [], "stages": [], "tasks": [], "risks": [], "agenda": [],
            "recordLinks": [], "links": [],
        }
        prow = conn.execute("SELECT * FROM projects WHERE id=1").fetchone()
        project = _unpack_v1_row("project", prow) if prow else {}
        project["id"] = 1
        board["project"] = project
        envelope = _json_load(prow["envelope"], {}) if prow and "envelope" in prow.keys() else {}
        if isinstance(envelope, dict) and isinstance(envelope.get("timezone"), str):
            project.setdefault("timezone", envelope["timezone"])

        for r in conn.execute("SELECT * FROM modules ORDER BY position, legacy_id"):
            item = _unpack_v1_row("module", r)
            item["id"] = int(r["legacy_id"])
            board["modules"].append(item)

        for r in conn.execute("SELECT * FROM stages ORDER BY position, legacy_id"):
            item = _unpack_v1_row("stage", r)
            item["id"] = int(r["legacy_id"])
            item["moduleId"] = int(r["module_id"])
            board["stages"].append(item)

        record_map: dict[tuple[str, int], dict] = {}
        for kind, table in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
            join = f" JOIN records rec ON rec.project_id={table}.project_id AND rec.kind='{kind}' AND rec.legacy_id={table}.legacy_id" if _table_exists(conn, "records") else ""
            title_expr = "rec.title" if join else "NULL"
            for r in conn.execute(f"SELECT {table}.*, {title_expr} AS _rec_title FROM {table}{join} ORDER BY {table}.position, {table}.legacy_id"):
                item = _unpack_v1_row(kind, r)
                item["id"] = int(r["legacy_id"])
                if join and r["_rec_title"] is not None:
                    item["title"] = r["_rec_title"]
                if kind == "task":
                    if "stage_id" in item and "stageId" not in item:
                        item["stageId"] = item.pop("stage_id")
                    item.setdefault("stageId", r["stage_id"])
                item.setdefault("progress", [])
                board[{"task": "tasks", "risk": "risks", "agenda": "agenda"}[kind]].append(item)
                record_map[(kind, item["id"])] = item

        if _table_exists(conn, "agenda_tasks"):
            for r in conn.execute("SELECT agenda_id, task_id FROM agenda_tasks ORDER BY position"):
                rec = record_map.get(("agenda", int(r[0])))
                if rec is not None:
                    rec.setdefault("taskIds", []).append(int(r[1]))
        if _table_exists(conn, "agenda_risks"):
            for r in conn.execute("SELECT agenda_id, risk_id FROM agenda_risks ORDER BY position"):
                rec = record_map.get(("agenda", int(r[0])))
                if rec is not None:
                    rec.setdefault("riskIds", []).append(int(r[1]))
        for item in board["agenda"]:
            item.setdefault("taskIds", [])
            item.setdefault("riskIds", [])

        if _table_exists(conn, "progress_entries"):
            for r in conn.execute("SELECT * FROM progress_entries ORDER BY position, rowid"):
                rec = record_map.get((str(r["kind"]), int(r["owner_id"])))
                if rec is not None:
                    p = _unpack_v1_row("progress", r)
                    p["id"] = str(r["progress_id"])
                    if "date" not in p and r["date"] is not None:
                        p["date"] = r["date"]
                    rec.setdefault("progress", []).append(p)

        if _table_exists(conn, "progress_record_links"):
            for r in conn.execute("SELECT * FROM progress_record_links"):
                rec = record_map.get((str(r["kind"]), int(r["legacy_id"])))
                if rec is not None:
                    extra = _json_load(r["legacy_extra"], {})
                    if not isinstance(extra, dict):
                        extra = {}
                    rec["sourceProgress"] = {
                        **extra,
                        "record": f"{r['source_kind']}:{r['source_id']}",
                        "progressId": r["progress_id"],
                    }

        if _table_exists(conn, "record_links"):
            for r in conn.execute("SELECT * FROM record_links ORDER BY position, rowid"):
                extra = _json_load(r["legacy_extra"], {})
                if not isinstance(extra, dict):
                    extra = {}
                e = {
                    **extra,
                    "from": f"{r['from_kind']}:{r['from_id']}",
                    "to": f"{r['to_kind']}:{r['to_id']}",
                    "type": r["type"],
                }
                if r["progress_id"]:
                    e["progressId"] = r["progress_id"]
                board["recordLinks"].append(e)

        pool = {"items": [], "links": []}
        if _table_exists(conn, "requirements"):
            pmap: dict[str, list] = {}
            if _table_exists(conn, "requirement_progress"):
                for pr in conn.execute("SELECT * FROM requirement_progress ORDER BY rowid"):
                    p = {"id": pr["id"], "date": pr["date"], "body": pr["body"]}
                    pmap.setdefault(str(pr["owner"]), []).append(p)
            for rr in conn.execute("SELECT * FROM requirements ORDER BY rowid"):
                keys = rr.keys()
                item = {
                    "id": rr["id"],
                    "moduleId": rr["module_id"],
                    "title": rr["title"],
                    "requester": rr["requester"],
                    "proposedAt": rr["proposed_at"],
                    "description": rr["description"],
                    "status": rr["status"],
                    "version": rr["target_version"] if "target_version" in keys else (rr["version"] if "version" in keys else ""),
                    "reason": rr["reason"],
                    "progress": pmap.get(str(rr["id"]), []),
                }
                pool["items"].append(item)
            if _table_exists(conn, "requirement_links"):
                for lr in conn.execute("SELECT * FROM requirement_links ORDER BY rowid"):
                    lk = lr.keys()
                    src = lr["source"] if "source" in lk else lr["src_id"]
                    dst = lr["target"] if "target" in lk else lr["dst_id"]
                    pool["links"].append({"from": src, "to": dst, "type": lr["type"]})
            if pool["items"]:
                board["requirementPool"] = pool

        sequences = {}
        if _table_exists(conn, "sequences"):
            for sr in conn.execute("SELECT kind, next_id FROM sequences"):
                sequences[str(sr[0])] = int(sr[1])
        if sequences:
            board["_sequences"] = sequences
    finally:
        conn.close()

    after_sha = sha256_file(resolved)
    if after_sha != before_sha:
        raise AppError("source_changed", "读取期间源备份文件 SHA-256 发生变化", 409)
    board["_source_sha256"] = before_sha
    board["_source_file"] = resolved.name
    return board


def sha256_file(path: str | Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha256(obj: Any) -> str:
    import hashlib

    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def detect_json_format(obj: dict[str, Any]) -> str:
    if not isinstance(obj, dict):
        raise AppError("validation_error", "json_data 必须是 JSON 对象", 422)
    if (
        "schema_version" in obj
        or "requirement_pool" in obj
        or "record_links" in obj
        or "saved_views" in obj
    ):
        return "v2"
    for s in obj.get("stages") or []:
        if isinstance(s, dict) and "stage_key" in s and "stageKey" not in s:
            return "v2"
    for t in obj.get("tasks") or []:
        if isinstance(t, dict) and "stage_id" in t and "stageId" not in t:
            return "v2"
    return "v1"


def validate_json_structure(obj: Any) -> None:
    if not isinstance(obj, dict):
        raise AppError("validation_error", "json_data 必须是 JSON 对象", 422)
    for key in ("modules", "stages"):
        if not isinstance(obj.get(key), list):
            raise AppError(
                "validation_error", f"json_data 缺少关键数组 {key}", 422,
                {"fields": [{"field": f"json_data.{key}", "code": "required", "message": "须为数组"}]},
            )
    rec_keys = ("tasks", "risks", "agenda")
    if not any(isinstance(obj.get(k), list) for k in rec_keys):
        raise AppError(
            "validation_error", "json_data 至少需要 tasks、risks、agenda 之一为数组", 422,
        )
    for k in rec_keys:
        if k in obj and obj[k] is not None and not isinstance(obj[k], list):
            raise AppError("validation_error", f"json_data.{k} 须为数组", 422)


def _map_fields(d: Any, known: set[str]) -> dict:
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        nk = _COMMON_FIELD_MAP.get(k, k)
        out[nk] = v
    return out


def _norm_progress_list(raw: Any) -> list:
    if not isinstance(raw, list):
        return []
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            out.append(e)
            continue
        item = {}
        for k, v in e.items():
            nk = "date" if k == "entry_date" else _COMMON_FIELD_MAP.get(k, k)
            item[nk] = v
        out.append(item)
    return out


def to_v2_snapshot(obj: dict[str, Any], fmt: str | None = None) -> dict[str, Any]:
    """Normalize a 1.0 camelCase or 2.0 snake_case snapshot to 2.0 snake_case structure."""
    validate_json_structure(obj)
    fmt = fmt or detect_json_format(obj)
    source_sha = obj.get("_source_sha256")
    snap: dict[str, Any] = {
        "format": fmt,
        "source_sha256": source_sha or canonical_sha256(obj),
        "project": _map_fields(obj.get("project") or {"id": 1, "name": "导入项目"}, {"id"}),
        "modules": [_map_fields(m, MODULE_KNOWN) for m in obj.get("modules") or []],
        "stages": [_map_fields(s, STAGE_KNOWN) for s in obj.get("stages") or []],
        "tasks": [],
        "risks": [],
        "agenda": [],
        "record_links": [],
        "requirement_pool": {"items": [], "links": []},
        "stakeholders": obj.get("stakeholders") if isinstance(obj.get("stakeholders"), list) else [],
        "saved_views": obj.get("saved_views") if isinstance(obj.get("saved_views"), list) else [],
        "tombstones": obj.get("tombstones") if isinstance(obj.get("tombstones"), list) else [],
        "sequences": obj.get("_sequences") or obj.get("sequences") or {},
    }
    if "id" not in snap["project"] or not isinstance(snap["project"].get("id"), int):
        snap["project"]["id"] = 1
    else:
        snap["project"]["id"] = 1

    for src_key, dst_key in (("tasks", "tasks"), ("risks", "risks"), ("agenda", "agenda")):
        for item in obj.get(src_key) or []:
            if not isinstance(item, dict):
                snap[dst_key].append({"_invalid_row": True, "title": None, "status": ""})
                continue
            row = _map_fields(item, RECORD_KNOWN)
            if "progress" in row:
                row["progress"] = _norm_progress_list(row.get("progress"))
            else:
                row["progress"] = []
            if dst_key == "risks" and "desc" not in row and "description" in row:
                row["desc"] = row.get("description")
            if dst_key == "agenda" and "agenda_type" not in row and "type" in row:
                row["agenda_type"] = row.get("type")
            snap[dst_key].append(row)

    raw_links = obj.get("record_links")
    if raw_links is None:
        raw_links = obj.get("recordLinks")
    for e in raw_links or []:
        if not isinstance(e, dict):
            snap["record_links"].append({"_invalid": True})
            continue
        row = dict(e)
        if "progress_id" not in row and "progressId" in row:
            row["progress_id"] = row["progressId"]
        snap["record_links"].append(row)

    pool = obj.get("requirement_pool")
    if pool is None:
        pool = obj.get("requirementPool")
    if isinstance(pool, dict):
        items = []
        for it in pool.get("items") or []:
            row = _map_fields(it, set())
            row["progress"] = _norm_progress_list(row.get("progress"))
            items.append(row)
        links = []
        for le in pool.get("links") or []:
            if isinstance(le, dict):
                links.append({"from": le.get("from"), "to": le.get("to"), "type": le.get("type")})
        snap["requirement_pool"] = {"items": items, "links": links}
    return snap


def load_json_bytes(raw: bytes) -> tuple[dict[str, Any], str, str]:
    import hashlib

    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AppError("validation_error", f"JSON 解析失败: {exc}", 422) from exc
    validate_json_structure(obj)
    fmt = detect_json_format(obj)
    return obj, fmt, hashlib.sha256(raw).hexdigest()


def load_json_file(path: str | Path) -> tuple[dict[str, Any], str, str, str]:
    p = Path(path).expanduser()
    if p.is_symlink():
        raise AppError("invalid_source", "JSON 源文件不能是符号链接", 400)
    if not p.is_file():
        raise AppError("invalid_source", f"JSON 文件不存在: {p}", 400)
    raw = p.read_bytes()
    obj, fmt, sha = load_json_bytes(raw)
    return obj, fmt, sha, p.name

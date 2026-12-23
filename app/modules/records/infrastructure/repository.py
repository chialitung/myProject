"""Aggregate persistence for records: super-table + subtype tables + progress + links + FTS."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.domain_common import clean_title, field_error
from app.modules.records.domain.context import RecordContext

RECORD_KINDS = ("task", "risk", "agenda")

RECORD_COLS = (
    "title", "status", "module_id", "stage_id", "owner", "order_no",
    "plan_start", "due_date", "actual_date", "created_at", "source_progress", "need_info",
)
TASK_DETAIL_COLS = ("detail", "result", "risk_desc", "risk_action", "risk_owner", "risk_due")
RISK_FIELD_TO_COL = {
    "desc": "description",
    "action": "action",
    "note": "note",
    "due": "due",
    "resolved_at": "resolved_at",
}
AGENDA_DETAIL_COLS = (
    "agenda_type", "detail", "conclusion", "done_date",
    "completion_task_id", "completion_task_pending",
)

NON_NULL_SUB_COLS = {"detail", "result", "description", "action", "note", "conclusion"}
SUB_TABLE = {"task": "task_details", "risk": "risk_details", "agenda": "agenda_details"}

DERIVED_KEYS = {
    "id", "kind", "revision", "updated_at", "extra_json", "links",
    "module_name", "stage_name", "stage_key", "progress",
}
NON_EXTRA_KEYS = DERIVED_KEYS | set(RECORD_COLS) | set(TASK_DETAIL_COLS) | set(RISK_FIELD_TO_COL) | set(
    AGENDA_DETAIL_COLS
) | {"description", "type", "task_ids", "risk_ids"}


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def business_date_of(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT business_date FROM workspace_meta WHERE id = 1").fetchone()
    if row and row[0]:
        return str(row[0])
    return datetime.now(UTC).date().isoformat()


def source_progress_to_db(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def source_progress_from_db(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def normalize_changes(kind: str, data: dict | None) -> dict:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise field_error("$", "字段须为对象")
    out = dict(data)
    if kind == "risk":
        if "desc" not in out and "description" in out:
            out["desc"] = out["description"]
        out.pop("description", None)
    if kind == "agenda":
        if "agenda_type" not in out and "type" in out:
            out["agenda_type"] = out["type"]
        out.pop("type", None)
    for pkey in ("progress", "progress_add", "progress_update"):
        if isinstance(out.get(pkey), list):
            norm_entries = []
            for entry in out[pkey]:
                if isinstance(entry, dict) and "date" not in entry and "entry_date" in entry:
                    e = dict(entry)
                    e["date"] = e["entry_date"]
                    norm_entries.append(e)
                else:
                    norm_entries.append(entry)
            out[pkey] = norm_entries
    return out


def norm_progress_entry(entry: dict) -> dict:
    item = {"id": entry.get("id"), "date": entry.get("date"), "body": entry.get("body")}
    if entry.get("created_seq") is not None:
        item["created_seq"] = entry["created_seq"]
    return item


def _base_db_value(col: str, val: Any) -> Any:
    if col == "need_info":
        return int(val or 0)
    if col == "order_no":
        return 0 if val is None else int(val)
    if col == "source_progress":
        return source_progress_to_db(val)
    return val


def _sub_db_value(col: str, val: Any) -> Any:
    if col in NON_NULL_SUB_COLS:
        return "" if val is None else val
    if col == "completion_task_pending":
        return int(bool(val))
    return val


def base_column_map(data: dict) -> dict[str, Any]:
    return {col: _base_db_value(col, data[col]) for col in RECORD_COLS if col in data}


def sub_column_map(kind: str, data: dict) -> dict[str, Any]:
    if kind == "task":
        return {c: _sub_db_value(c, data[c]) for c in TASK_DETAIL_COLS if c in data}
    if kind == "risk":
        return {
            RISK_FIELD_TO_COL[f]: _sub_db_value(RISK_FIELD_TO_COL[f], data[f])
            for f in RISK_FIELD_TO_COL if f in data
        }
    return {c: _sub_db_value(c, data[c]) for c in AGENDA_DETAIL_COLS if c in data}


def extra_map(data: dict) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in NON_EXTRA_KEYS}


def extract_extra(extra_raw: Any) -> dict:
    if not extra_raw:
        return {}
    try:
        extra = json.loads(extra_raw)
    except ValueError:
        return {}
    return extra if isinstance(extra, dict) else {}


DETAIL_SELECT = """
SELECT r.*, td.detail AS td_detail, td.result AS td_result, td.risk_desc, td.risk_action,
       td.risk_owner, td.risk_due, rd.description, rd.action AS rd_action, rd.note AS rd_note,
       rd.due AS rd_due, rd.resolved_at, ad.agenda_type, ad.detail AS ad_detail,
       ad.conclusion, ad.done_date, ad.completion_task_id, ad.completion_task_pending,
       m.name AS module_name, s.name AS stage_name, s.stage_key
FROM records r
LEFT JOIN task_details td ON td.record_id = r.id AND r.kind = 'task'
LEFT JOIN risk_details rd ON rd.record_id = r.id AND r.kind = 'risk'
LEFT JOIN agenda_details ad ON ad.record_id = r.id AND r.kind = 'agenda'
LEFT JOIN modules m ON m.id = r.module_id
LEFT JOIN stages s ON s.id = r.stage_id
"""


def project_summary_row(row: sqlite3.Row | dict) -> dict:
    raw = dict(row)
    kind = raw["kind"]
    out = {
        "id": raw["id"],
        "kind": kind,
        "title": clean_title(raw["title"]),
        "status": raw["status"],
        "module_id": raw["module_id"],
        "stage_id": raw["stage_id"],
        "owner": raw["owner"],
        "order_no": raw["order_no"],
        "plan_start": raw["plan_start"],
        "due_date": raw["due_date"],
        "actual_date": raw["actual_date"],
        "created_at": raw["created_at"],
        "updated_at": raw["updated_at"],
        "source_progress": source_progress_from_db(raw["source_progress"]),
        "need_info": int(raw["need_info"] or 0),
        "revision": raw["revision"],
        "module_name": raw["module_name"],
        "stage_name": raw["stage_name"],
        "stage_key": raw["stage_key"],
    }
    if kind == "task":
        out.update(
            detail=raw.get("td_detail") or "",
            result=raw.get("td_result") or "",
            risk_desc=raw.get("risk_desc"),
            risk_action=raw.get("risk_action"),
            risk_owner=raw.get("risk_owner"),
            risk_due=raw.get("risk_due"),
        )
    elif kind == "risk":
        out.update(
            desc=raw.get("description") or "",
            action=raw.get("rd_action") or "",
            note=raw.get("rd_note") or "",
            due=raw.get("rd_due"),
            resolved_at=raw.get("resolved_at"),
        )
    else:
        out.update(
            agenda_type=raw.get("agenda_type"),
            detail=raw.get("ad_detail") or "",
            conclusion=raw.get("conclusion") or "",
            done_date=raw.get("done_date"),
            completion_task_id=raw.get("completion_task_id"),
            completion_task_pending=int(raw.get("completion_task_pending") or 0),
        )
    for k, v in extract_extra(raw.get("extra_json")).items():
        if k not in out and k not in ("description", "type"):
            out[k] = v
    return out


def fetch_progress(conn: sqlite3.Connection, record_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, entry_date, body, created_seq FROM progress_entries "
        "WHERE record_id = ? ORDER BY rowid ASC",
        (record_id,),
    ).fetchall()
    return [
        {"id": r[0], "date": r[1], "body": r[2], **({"created_seq": r[3]} if r[3] is not None else {})}
        for r in rows
    ]


def link_dict_from_row(r: sqlite3.Row | tuple) -> dict:
    lid, sk, si, dk, di, ltype, pid, created = r
    return {
        "id": lid, "src_kind": sk, "src_id": si, "dst_kind": dk, "dst_id": di,
        "type": ltype, "progress_id": pid, "from": f"{sk}:{si}", "to": f"{dk}:{di}",
        "created_at": created,
    }


def fetch_links_for(conn: sqlite3.Connection, kind: str, record_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, src_kind, src_id, dst_kind, dst_id, type, progress_id, created_at FROM record_links "
        "WHERE (src_kind = ? AND src_id = ?) OR (dst_kind = ? AND dst_id = ?) ORDER BY id ASC",
        (kind, record_id, kind, record_id),
    ).fetchall()
    return [link_dict_from_row(r) for r in rows]


def get_record_detail(conn: sqlite3.Connection, kind: str, record_id: int) -> dict | None:
    if kind not in RECORD_KINDS or type(record_id) is not int:
        return None
    row = conn.execute(DETAIL_SELECT + " WHERE r.id = ? AND r.kind = ?", (record_id, kind)).fetchone()
    if row is None:
        return None
    out = project_summary_row(row)
    out["progress"] = fetch_progress(conn, record_id)
    out["links"] = fetch_links_for(conn, kind, record_id)
    if kind == "agenda":
        out["task_ids"] = [
            int(r[0]) for r in conn.execute(
                "SELECT task_id FROM agenda_task_links WHERE agenda_id = ? ORDER BY task_id ASC",
                (record_id,),
            )
        ]
        out["risk_ids"] = [
            int(r[0]) for r in conn.execute(
                "SELECT risk_id FROM agenda_risk_links WHERE agenda_id = ? ORDER BY risk_id ASC",
                (record_id,),
            )
        ]
    return out


def domain_snapshot(detail: dict) -> dict:
    return {
        k: v for k, v in detail.items()
        if k not in ("links", "module_name", "stage_name", "stage_key")
    }


class DbRecordContext(RecordContext):
    """RecordContext backed by SQLite point lookups with per-call caching."""

    def __init__(self, conn: sqlite3.Connection, *, links: list | None = None) -> None:
        super().__init__(None, links=links)
        self.conn = conn
        self.provided = {
            "module": True, "stage": True, "task": True, "risk": True, "agenda": True,
        }
        self._cache: dict[tuple[str, Any], dict | None] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    def get(self, kind: str, uid: Any) -> dict | None:
        if type(uid) is not int:
            return None
        key = (kind, uid)
        if key not in self._cache:
            self._cache[key] = self._load(kind, uid)
        row = self._cache[key]
        return dict(row) if row is not None else None

    def exists(self, kind: str, uid: Any) -> bool:
        return self.get(kind, uid) is not None

    def progress_ids(self, kind: str, uid: Any) -> set[str]:
        if type(uid) is not int:
            return set()
        rows = self.conn.execute(
            "SELECT id FROM progress_entries WHERE record_id = ?", (uid,)
        ).fetchall()
        return {str(r[0]) for r in rows}

    def _load(self, kind: str, uid: int) -> dict | None:
        conn = self.conn
        if kind == "module":
            r = conn.execute("SELECT id, name, archived FROM modules WHERE id = ?", (uid,)).fetchone()
            return dict(r) if r else None
        if kind == "stage":
            r = conn.execute("SELECT id, module_id, name FROM stages WHERE id = ?", (uid,)).fetchone()
            return dict(r) if r else None
        if kind not in RECORD_KINDS:
            return None
        r = conn.execute(
            "SELECT r.id, r.kind, r.title, r.status, r.module_id, r.stage_id, r.owner, "
            "r.due_date, r.actual_date, td.result FROM records r "
            "LEFT JOIN task_details td ON td.record_id = r.id "
            "WHERE r.id = ? AND r.kind = ?",
            (uid, kind),
        ).fetchone()
        return dict(r) if r else None


def fts_body(kind: str, data: dict) -> str:
    if kind == "task":
        return f"{data.get('detail') or ''}\n{data.get('result') or ''}".strip()
    if kind == "risk":
        return data.get("desc") or ""
    return f"{data.get('detail') or ''}\n{data.get('conclusion') or ''}".strip()


def fts_insert(conn: sqlite3.Connection, rid: int, kind: str, title: str, body: str, owner: str | None) -> None:
    conn.execute(
        "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)",
        (rid, title or "", body or "", owner or "", kind),
    )


def fts_update(conn: sqlite3.Connection, rid: int, fields: dict) -> None:
    sets = []
    params: list[Any] = []
    for col in ("title", "body", "owner"):
        if col in fields:
            sets.append(f"{col} = ?")
            params.append(fields[col] or "")
    if not sets:
        return
    params.append(rid)
    conn.execute(f"UPDATE record_fts SET {', '.join(sets)} WHERE rowid = ?", params)


def fts_delete(conn: sqlite3.Connection, record_ids: list[int]) -> None:
    if not record_ids:
        return
    marks = ",".join("?" for _ in record_ids)
    conn.execute(f"DELETE FROM record_fts WHERE rowid IN ({marks})", list(record_ids))


def insert_aggregate(conn: sqlite3.Connection, rid: int, kind: str, r: dict, now: str) -> None:
    created_at = r.get("created_at") or now[:10]
    base = base_column_map(r)
    base.setdefault("need_info", 0)
    base["title"] = clean_title(r.get("title"))
    base["status"] = r["status"]
    order_no = base.pop("order_no", 0)
    extra = extra_map(r)
    cols = ["id", "kind", *base.keys(), "order_no", "created_at", "updated_at", "revision", "extra_json"]
    vals_map = {
        **base,
        "id": rid,
        "kind": kind,
        "order_no": order_no,
        "created_at": created_at,
        "updated_at": now,
        "revision": 1,
        "extra_json": json.dumps(extra, ensure_ascii=False, sort_keys=True) if extra else "{}",
    }
    conn.execute(
        f"INSERT INTO records ({', '.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
        [vals_map[c] for c in cols],
    )
    sub = sub_column_map(kind, r)
    sub_cols = ["record_id", *sub.keys()]
    defaults = {
        "task": {"detail": "", "result": ""},
        "risk": {"description": "", "action": "", "note": ""},
        "agenda": {"detail": "", "conclusion": "", "completion_task_pending": 0},
    }[kind]
    for k, v in defaults.items():
        if k not in sub:
            sub[k] = v
    sub_cols = ["record_id", *sub.keys()]
    conn.execute(
        f"INSERT INTO {SUB_TABLE[kind]} ({', '.join(sub_cols)}) "
        f"VALUES ({','.join('?' for _ in sub_cols)})",
        [rid, *sub.values()],
    )
    if kind == "agenda":
        replace_agenda_links(conn, rid, r.get("task_ids") or [], r.get("risk_ids") or [])
    for entry in r.get("progress") or []:
        e = norm_progress_entry(entry)
        conn.execute(
            "INSERT INTO progress_entries (record_id, id, entry_date, body, created_seq) "
            "VALUES (?, ?, ?, ?, ?)",
            (rid, e["id"], e["date"], e["body"], e.get("created_seq")),
        )
    fts_insert(conn, rid, kind, base["title"], fts_body(kind, r), r.get("owner"))


def replace_agenda_links(
    conn: sqlite3.Connection, rid: int, task_ids: list[int], risk_ids: list[int]
) -> bool:
    old_t = {
        int(r[0]) for r in conn.execute(
            "SELECT task_id FROM agenda_task_links WHERE agenda_id = ?", (rid,)
        )
    }
    old_r = {
        int(r[0]) for r in conn.execute(
            "SELECT risk_id FROM agenda_risk_links WHERE agenda_id = ?", (rid,)
        )
    }
    new_t, new_r = set(task_ids), set(risk_ids)
    changed = False
    for tid in sorted(new_t - old_t):
        conn.execute("INSERT INTO agenda_task_links (agenda_id, task_id) VALUES (?, ?)", (rid, tid))
        changed = True
    for tid in sorted(old_t - new_t):
        conn.execute("DELETE FROM agenda_task_links WHERE agenda_id = ? AND task_id = ?", (rid, tid))
        changed = True
    for rk in sorted(new_r - old_r):
        conn.execute("INSERT INTO agenda_risk_links (agenda_id, risk_id) VALUES (?, ?)", (rid, rk))
        changed = True
    for rk in sorted(old_r - new_r):
        conn.execute("DELETE FROM agenda_risk_links WHERE agenda_id = ? AND risk_id = ?", (rid, rk))
        changed = True
    return changed


def sync_progress(
    conn: sqlite3.Connection, rid: int, prev_progress: list[dict], new_progress: list[dict]
) -> bool:
    old_map = {p["id"]: norm_progress_entry(p) for p in prev_progress}
    new_map = {p["id"]: norm_progress_entry(p) for p in new_progress}
    changed = False
    for eid in old_map.keys() - new_map.keys():
        conn.execute("DELETE FROM progress_entries WHERE record_id = ? AND id = ?", (rid, eid))
        changed = True
    for eid, entry in new_map.items():
        old = old_map.get(eid)
        if old is None:
            conn.execute(
                "INSERT INTO progress_entries (record_id, id, entry_date, body, created_seq) "
                "VALUES (?, ?, ?, ?, ?)",
                (rid, eid, entry["date"], entry["body"], entry.get("created_seq")),
            )
            changed = True
        elif old != entry:
            conn.execute(
                "UPDATE progress_entries SET entry_date = ?, body = ?, created_seq = ? "
                "WHERE record_id = ? AND id = ?",
                (entry["date"], entry["body"], entry.get("created_seq"), rid, eid),
            )
            changed = True
    return changed


def update_aggregate_fields(
    conn: sqlite3.Connection, rid: int, kind: str, prev: dict, r: dict, now: str, touch: bool = False
) -> list[str]:
    new_base = base_column_map(r)
    if "title" in new_base:
        new_base["title"] = clean_title(new_base["title"])
    old_base = base_column_map(prev)
    new_sub = sub_column_map(kind, r)
    old_sub = sub_column_map(kind, prev)
    old_extra = extra_map(prev)
    new_extra = extra_map(r)

    changed_fields: list[str] = []
    base_sets: list[str] = []
    base_params: list[Any] = []
    for col, val in new_base.items():
        if col in old_base and old_base[col] == val:
            continue
        if col not in old_base and val is None:
            continue
        changed_fields.append(col)
        base_sets.append(f"{col} = ?")
        base_params.append(val)

    sub_sets: list[str] = []
    sub_params: list[Any] = []
    for col, val in new_sub.items():
        if col in old_sub and old_sub[col] == val:
            continue
        field_name = col
        if kind == "risk":
            field_name = next((k for k, v in RISK_FIELD_TO_COL.items() if v == col), col)
        changed_fields.append(field_name)
        sub_sets.append(f"{col} = ?")
        sub_params.append(val)

    if new_extra != old_extra:
        for k in sorted(set(old_extra) | set(new_extra)):
            if old_extra.get(k) != new_extra.get(k) and k not in changed_fields:
                changed_fields.append(k)

    any_write = bool(base_sets or sub_sets or new_extra != old_extra or touch)
    if any_write:
        base_sets.append("updated_at = ?")
        base_params.append(now)
        base_sets.append("revision = COALESCE(revision, 1) + 1")
        extra_raw = json.dumps(new_extra, ensure_ascii=False, sort_keys=True) if new_extra else "{}"
        base_sets.append("extra_json = ?")
        base_params.append(extra_raw)
        base_params.extend([rid, kind])
        conn.execute(
            f"UPDATE records SET {', '.join(base_sets)} WHERE id = ? AND kind = ?", base_params
        )
        if sub_sets:
            sub_params.append(rid)
            conn.execute(
                f"UPDATE {SUB_TABLE[kind]} SET {', '.join(sub_sets)} WHERE record_id = ?", sub_params
            )
    return changed_fields

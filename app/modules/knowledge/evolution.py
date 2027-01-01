"""Local (non-LLM) version diff and entity audit/progress timeline computation."""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
from typing import Any

from app.modules.knowledge import index_store

_SENT_SPLIT_RE = re.compile(r"[^。！？；;\n]+[。！？；;]?")
_WORD_CHARS_RE = re.compile(r"[一-鿿A-Za-z0-9]")

FIELD_LABELS = {
    "title": "标题",
    "status": "状态",
    "owner": "负责人",
    "due_date": "截止日期",
    "plan_start": "计划开始",
    "actual_date": "完成日期",
    "module_id": "所属模块",
    "stage_id": "当前阶段",
    "detail": "详情",
    "desc": "风险描述",
    "description": "描述",
    "conclusion": "结论",
    "result": "结果",
    "action": "应对措施",
    "version": "版本",
    "requester": "提出人",
    "reason": "原因",
    "risk_desc": "风险说明",
    "risk_action": "风险措施",
    "risk_owner": "风险负责人",
    "risk_due": "风险期限",
    "agenda_type": "事项类型",
    "need_info": "需补充信息",
    "done_date": "完成日期",
    "note": "备注",
}

SKIP_FIELDS = {
    "progress",
    "revision",
    "updated_at",
    "created_at",
    "completion_task_id",
    "completion_task_pending",
    "links",
    "task_ids",
    "risk_ids",
}

REQ_COMPARE_FIELDS = ("title", "status", "version", "description", "reason", "requester", "module_id")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.findall(text or "") if s.strip()]


def _bigrams(text: str) -> set[str]:
    chars = _WORD_CHARS_RE.findall(text or "")
    if len(chars) < 2:
        return {"".join(chars)} if chars else set()
    return {"".join(chars[i : i + 2]) for i in range(len(chars) - 1)}


def _overlap(focus: str, text: str) -> int:
    if not focus or not text:
        return 0
    a = _bigrams(focus)
    b = _bigrams(text)
    return len(a & b)


def compute_file_evolution(
    conn: sqlite3.Connection,
    material_id: int,
    focus_text: str = "",
    doc_id_map: dict | None = None,
) -> dict[str, Any] | None:
    mrow = conn.execute("SELECT title FROM material_item WHERE id = ?", (int(material_id),)).fetchone()
    material_title = str(mrow[0]) if mrow and mrow[0] else ""
    docs = [
        dict(r)
        for r in conn.execute(
            "SELECT id, version_id, version_label, version_seq, version_date, is_final, title "
            "FROM knowledge_docs WHERE origin_kind = 'file' AND material_id = ? "
            "ORDER BY COALESCE(version_seq, 0) ASC, version_date ASC, version_id ASC",
            (int(material_id),),
        ).fetchall()
    ]
    if not docs:
        return None
    docs.sort(key=lambda d: (int(d.get("version_seq") or 0), str(d.get("version_date") or ""), int(d.get("version_id") or 0)))
    active_gen = int(index_store.get_meta(conn, "active_generation", "1") or 1)
    doc_ids = [d["id"] for d in docs]
    marks = ",".join("?" for _ in doc_ids)
    chunks_by_doc: dict[str, list[dict[str, Any]]] = {d: [] for d in doc_ids}
    for r in conn.execute(
        f"SELECT doc_id, seq, text, heading_path, locator FROM knowledge_chunks "
        f"WHERE generation = ? AND doc_id IN ({marks}) ORDER BY seq ASC",
        [active_gen, *doc_ids],
    ).fetchall():
        chunks_by_doc.setdefault(str(r[0]), []).append({
            "seq": int(r[1] or 0), "text": str(r[2] or ""), "heading_path": str(r[3] or ""), "locator": str(r[4] or ""),
        })

    reps: list[dict[str, Any]] = []
    anchor_hp = ""
    latest_doc = docs[-1]
    latest_chunks = chunks_by_doc.get(latest_doc["id"]) or []
    if latest_chunks:
        if focus_text:
            best_l = max(latest_chunks, key=lambda c: (_overlap(focus_text, c["text"]), -c["seq"]))
            anchor_hp = best_l["heading_path"]
        else:
            anchor_hp = latest_chunks[0]["heading_path"]

    for d in docs:
        chs = chunks_by_doc.get(d["id"]) or []
        chosen: dict[str, Any] | None = None
        if chs:
            pool = chs
            if anchor_hp:
                same = [c for c in chs if c["heading_path"] == anchor_hp]
                if same:
                    pool = same
            if focus_text:
                chosen = max(pool, key=lambda c: (_overlap(focus_text, c["text"]), -c["seq"]))
            else:
                chosen = pool[0]
        if chosen is None:
            trow = conn.execute("SELECT text FROM knowledge_doc_texts WHERE doc_id = ?", (d["id"],)).fetchone()
            chosen = {"text": str(trow[0]) if trow and trow[0] else d.get("title") or "", "heading_path": anchor_hp, "locator": ""}
        rep_text = str(chosen.get("text") or "").strip()
        reps.append({
            "text": rep_text,
            "locator": str(chosen.get("locator") or ""),
            "heading_path": str(chosen.get("heading_path") or ""),
            "preview_text": rep_text[:320],
        })

    latest_id = docs[-1].get("version_id")
    nodes: list[dict[str, Any]] = []
    last_idx = len(docs) - 1
    for i, d in enumerate(docs):
        vid = d.get("version_id")
        node = {
            "ref": f"file_version:{vid}",
            "version_id": vid,
            "version_label": str(d.get("version_label") or ""),
            "version_seq": d.get("version_seq"),
            "date": str(d.get("version_date") or ""),
            "is_final": bool(d.get("is_final") or 0),
            "is_latest": vid == latest_id,
            "locator": reps[i]["locator"],
            "heading_path": reps[i]["heading_path"],
            "added": [],
            "removed": [],
            "preview_text": reps[i]["preview_text"],
            "summary_text": reps[i]["preview_text"] if i == 0 else "",
            "collapsed_count": 0,
        }
        if i == 0:
            nodes.append(node)
            continue
        prev_sents = _sentences(reps[i - 1]["text"])
        cur_sents = _sentences(reps[i]["text"])
        added: list[str] = []
        removed: list[str] = []
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=prev_sents, b=cur_sents).get_opcodes():
            if tag in ("insert", "replace"):
                added.extend(cur_sents[j1:j2])
            if tag in ("delete", "replace"):
                removed.extend(prev_sents[i1:i2])
        node["added"] = added
        node["removed"] = removed
        node["summary_text"] = f"新增 {len(added)} 处，删除 {len(removed)} 处" if (added or removed) else ""
        same_text = reps[i]["text"] == reps[i - 1]["text"]
        if (same_text or (not added and not removed and reps[i]["preview_text"] == reps[i - 1]["preview_text"])) and nodes:
            prev_cc = int(nodes[-1].get("collapsed_count") or 0)
            if i == last_idx:
                node["collapsed_count"] = prev_cc + 1
                nodes.append(node)
            else:
                nodes[-1]["collapsed_count"] = prev_cc + 1
        else:
            nodes.append(node)

    return {
        "group_key": f"material:{int(material_id)}",
        "title": material_title or str(docs[0].get("title") or ""),
        "axis_type": "version",
        "current_ref": f"file_version:{latest_id}",
        "nodes": nodes,
    }


def _fmt_val(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _loads_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except (ValueError, TypeError):
        return {}


def compute_entity_evolution(conn: sqlite3.Connection, group_key: str, limit: int = 20) -> dict[str, Any] | None:
    head, sep, tail = str(group_key or "").partition(":")
    if not sep or head not in ("task", "risk", "agenda", "requirement", "module") or not tail:
        return None
    rid = int(tail) if head in ("task", "risk", "agenda", "module") and tail.isdigit() else tail
    if head in ("task", "risk", "agenda", "module") and not isinstance(rid, int):
        return None

    title = group_key
    cur_status = ""
    cur_updated = ""
    if head in ("task", "risk", "agenda"):
        rrow = conn.execute("SELECT title, status, updated_at FROM records WHERE id = ? AND kind = ?", (rid, head)).fetchone()
        if rrow:
            title, cur_status, cur_updated = str(rrow[0] or ""), str(rrow[1] or ""), str(rrow[2] or "")
    elif head == "requirement":
        rrow = conn.execute("SELECT title, status, updated_at FROM requirements WHERE id = ?", (str(rid),)).fetchone()
        if rrow:
            title, cur_status, cur_updated = str(rrow[0] or ""), str(rrow[1] or ""), str(rrow[2] or "")
    elif head == "module":
        rrow = conn.execute("SELECT name FROM modules WHERE id = ?", (rid,)).fetchone()
        if rrow:
            title = str(rrow[0] or "")

    nodes: list[dict[str, Any]] = []
    entity_kind = head if head != "module" else "module"
    audit_rows = conn.execute(
        "SELECT command_type, before_json, after_json, created_at FROM audit_log "
        "WHERE entity_kind = ? AND entity_id = ? ORDER BY id ASC",
        (entity_kind, str(rid)),
    ).fetchall()
    for cmd, b_json, a_json, created_at in audit_rows:
        cmd_s = str(cmd or "")
        b = _loads_json(b_json)
        a = _loads_json(a_json)
        dt = str(created_at or "")
        if cmd_s in ("record.create", "create_requirement") or (not b and a and cmd_s not in ("record.delete", "delete_requirement")):
            t = str(a.get("title") or title or group_key)
            if not title or title == group_key:
                title = t
            nodes.append({
                "ref": group_key,
                "kind": "create",
                "date": dt,
                "text": f"创建：{t}",
                "field_changes": [],
                "added": [],
                "removed": [],
            })
            continue
        if cmd_s in ("record.delete", "delete_requirement"):
            continue
        keys = list(REQ_COMPARE_FIELDS) if head == "requirement" else list(dict.fromkeys(list(a.keys()) + list(b.keys())))
        fchanges: list[dict[str, str]] = []
        for k in keys:
            if k in SKIP_FIELDS:
                continue
            fv = _fmt_val(b.get(k))
            tv = _fmt_val(a.get(k))
            if fv != tv:
                fchanges.append({"field": str(k), "label": FIELD_LABELS.get(str(k), str(k)), "from": fv, "to": tv})
        if not fchanges:
            continue
        summary = "；".join(f"{c['label']}：{c['from'] or '空'}→{c['to'] or '空'}" for c in fchanges[:5])
        nodes.append({
            "ref": group_key,
            "kind": "update",
            "date": dt,
            "text": f"变更：{summary}",
            "field_changes": fchanges,
            "added": [],
            "removed": [],
        })

    if head in ("task", "risk", "agenda"):
        for entry_date, body in conn.execute(
            "SELECT entry_date, body FROM progress_entries WHERE record_id = ? ORDER BY entry_date ASC, created_seq ASC",
            (rid,),
        ).fetchall():
            nodes.append({
                "ref": group_key,
                "kind": "progress",
                "date": str(entry_date or ""),
                "text": str(body or ""),
                "field_changes": [],
                "added": [],
                "removed": [],
            })
    elif head == "requirement":
        for entry_date, body in conn.execute(
            "SELECT entry_date, body FROM requirement_progress WHERE requirement_id = ? ORDER BY entry_date ASC, seq ASC",
            (str(rid),),
        ).fetchall():
            nodes.append({
                "ref": group_key,
                "kind": "progress",
                "date": str(entry_date or ""),
                "text": str(body or ""),
                "field_changes": [],
                "added": [],
                "removed": [],
            })

    indexed = list(enumerate(nodes))
    indexed.sort(key=lambda p: (str(p[1].get("date") or ""), p[0]))
    nodes = [n for _i, n in indexed]
    lim = max(1, int(limit or 20))
    if len(nodes) > lim:
        nodes = nodes[-lim:]

    if not nodes:
        has_source = bool(title and title != group_key) or head == "module" and rrow is not None
        if not has_source:
            return None
        nodes.append({
            "ref": group_key,
            "kind": "snapshot",
            "date": cur_updated,
            "text": f"当前状态：{cur_status or '未知'}；{title}",
            "field_changes": [],
            "added": [],
            "removed": [],
        })

    return {
        "group_key": group_key,
        "title": title,
        "axis_type": "updated_at",
        "current_ref": group_key,
        "nodes": nodes,
    }

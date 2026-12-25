"""Durable material documents, candidate snapshots, evidence back-links and two-phase apply helpers."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.domain_common import field_error
from app.errors import AppError
from app.modules.ai.jsonutil import sha256_hex
from app.modules.records.application.handlers import create_link
from app.modules.requirements.application.service import save_requirement
from app.modules.requirements.queries import get_requirement, list_requirement_links

TARGET_KINDS = ("requirement", "task", "risk", "agenda")
REQ_STATUSES = ("review", "scheduled", "deferred", "discarded")
_Q_RE = re.compile(r"^Q(\d+)$")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def allocate_requirement_id(conn) -> str:
    max_n = 0
    for (rid,) in conn.execute("SELECT id FROM requirements").fetchall():
        m = _Q_RE.match(str(rid or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    nxt = max_n + 1
    while conn.execute("SELECT 1 FROM requirements WHERE id = ?", (f"Q{nxt}",)).fetchone():
        nxt += 1
    return f"Q{nxt}"


def _work_date(conn, fallback: Any = None) -> str:
    if isinstance(fallback, str) and len(fallback.strip()) >= 10:
        try:
            from datetime import date

            day = fallback.strip()[:10]
            date.fromisoformat(day)
            return day
        except ValueError:
            pass
    row = conn.execute("SELECT business_date FROM workspace_meta WHERE id = 1").fetchone()
    if row and row[0]:
        return str(row[0])[:10]
    return datetime.now(UTC).date().isoformat()


def compose_requirement_description(data: dict[str, Any], fallback: str = "") -> str:
    lines: list[str] = []
    statement = data.get("statement")
    if isinstance(statement, str) and statement.strip():
        lines.append(statement.strip())
    user_story = data.get("user_story")
    if isinstance(user_story, str) and user_story.strip():
        lines.append(f"用户故事：{user_story.strip()}")
    ac = [x.strip() for x in (data.get("acceptance_criteria") or []) if isinstance(x, str) and x.strip()]
    if ac:
        lines.append("验收标准：\n" + "\n".join(f"- {x}" for x in ac))
    oq = [x.strip() for x in (data.get("open_questions") or []) if isinstance(x, str) and x.strip()]
    if oq:
        lines.append("待澄清问题：\n" + "\n".join(f"- {x}" for x in oq))
    if lines:
        return "\n\n".join(lines)
    desc = data.get("description")
    return desc.strip() if isinstance(desc, str) and desc.strip() else fallback


def _clean_module_id(value: Any) -> int | None:
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    if type(value) is int and value > 0:
        return value
    return None


def build_requirement_item_for_save(
    conn,
    data: dict[str, Any],
    candidate: dict[str, Any],
    overrides: dict[str, Any] | None,
    *,
    default_module_id: int | None = None,
    material_proposed_at: Any = None,
) -> tuple[dict[str, Any], bool, str]:
    """Build clean save_requirement item from merged candidate data; returns (item, create, operation)."""
    overrides = overrides if isinstance(overrides, dict) else {}
    operation = overrides.get("operation") or candidate.get("operation") or data.get("operation") or "create"
    if "target_requirement_id" in overrides or "requirement_id" in overrides:
        target_ref = (
            overrides["target_requirement_id"]
            if "target_requirement_id" in overrides
            else overrides["requirement_id"]
        )
    else:
        target_ref = data.get("target_requirement_id") or data.get("requirement_id")

    if operation == "update":
        if target_ref is None or not str(target_ref).strip():
            raise field_error("target_requirement_id", "需求更新缺少目标需求 ID（target_requirement_id 或 requirement_id）")
        req_id = str(target_ref).strip()
        old = get_requirement(conn, req_id)
        if old is None:
            raise AppError("not_found", f"待更新需求不存在：{req_id}", 404, {"id": req_id})
        item = dict(old)
        item["id"] = req_id
        for field in ("title", "requester"):
            val = data.get(field)
            if isinstance(val, str) and val.strip():
                item[field] = val.strip()
        mid = _clean_module_id(data.get("module_id"))
        if mid is not None:
            item["module_id"] = mid
        if data.get("status") in REQ_STATUSES:
            item["status"] = data["status"]
        if "version" in data and isinstance(data["version"], str):
            item["version"] = data["version"]
        if "reason" in data and isinstance(data["reason"], str):
            item["reason"] = data["reason"]
        if data.get("proposed_at"):
            item["proposed_at"] = _work_date(conn, data.get("proposed_at"))
        composed = compose_requirement_description(data, fallback="")
        item["description"] = composed or old["description"]
        return item, False, "update"

    module_id = _clean_module_id(data.get("module_id")) or _clean_module_id(default_module_id)
    if module_id is None:
        raise field_error("module_id", "创建需求缺少有效的所属模块 module_id")
    requester = data.get("requester")
    if not isinstance(requester, str) or not requester.strip():
        raise field_error("requester", "创建需求缺少提出人 requester")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise field_error("title", "创建需求缺少标题 title")

    status = data.get("status") if data.get("status") in REQ_STATUSES else "review"
    req_id = allocate_requirement_id(conn)
    item = {
        "id": req_id,
        "module_id": module_id,
        "title": title.strip(),
        "requester": requester.strip(),
        "proposed_at": _work_date(conn, data.get("proposed_at") or material_proposed_at),
        "description": compose_requirement_description(data, fallback=title.strip()),
        "status": status,
        "version": str(data.get("version") or "") if status == "scheduled" else "",
        "reason": str(data.get("reason") or "") if status == "discarded" else "",
    }
    return item, True, "create"


def ensure_material_document(
    uow,
    job_id: str,
    source_text: str,
    prompt_version: str,
    *,
    title: str = "",
    filename: str = "",
    media_type: str = "text/plain",
) -> str:
    text = source_text if isinstance(source_text, str) else ""
    text_hash = sha256_hex(text)
    doc_id = "doc_" + sha256_hex(f"{job_id}|{text_hash}")[:24]
    uow.conn.execute(
        "INSERT INTO ai_material_documents "
        "(id, job_id, title, filename, media_type, source_text, text_hash, prompt_version, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
        (doc_id, job_id or "", title or "", filename or "", media_type or "text/plain", text, text_hash, prompt_version or "", _now()),
    )
    uow.touch()
    return doc_id


def find_application_mapping(conn, job_id: str, candidate_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, target_kind, target_id, operation FROM ai_material_applications WHERE job_id = ? AND candidate_id = ?",
        (job_id, candidate_id),
    ).fetchone()
    return dict(row) if row is not None else None


def build_requirement_link_target(conn, data: dict[str, Any]) -> str:
    ref = data.get("target_requirement_id") or data.get("requirement_id")
    if ref is None or not str(ref).strip():
        raise field_error("target_requirement_id", "需求关联缺少目标需求 ID（target_requirement_id 或 requirement_id）")
    req_id = str(ref).strip()
    if get_requirement(conn, req_id) is None:
        raise AppError("not_found", f"关联的目标需求不存在：{req_id}", 404, {"id": req_id})
    return req_id


def record_application_snapshot(
    uow,
    *,
    job_id: str,
    document_id: str,
    candidate: dict[str, Any],
    target_kind: str,
    target_id: str,
    operation: str = "create",
    overrides: dict[str, Any] | None = None,
    merged_data: dict[str, Any] | None = None,
    applied_data: dict[str, Any] | None = None,
) -> str:
    cid = str(candidate.get("candidate_id") or "")
    app_id = "app_" + sha256_hex(f"{job_id}|{cid}")[:24]
    now = _now()
    snapshot = dict(candidate)
    snapshot["kind"] = target_kind
    snapshot["data"] = dict(merged_data if merged_data is not None else (candidate.get("data") or {}))
    snapshot["overrides"] = dict(overrides or {})
    snapshot["applied_data"] = dict(applied_data if applied_data is not None else {})
    snapshot["operation"] = operation or candidate.get("operation") or "create"
    uow.conn.execute(
        "INSERT INTO ai_material_applications "
        "(id, job_id, document_id, candidate_id, target_kind, target_id, operation, candidate_snapshot, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            app_id, job_id, document_id, cid, target_kind, str(target_id), operation or "create",
            json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str), now,
        ),
    )
    uow.touch()

    raw_evs = list(candidate.get("evidences") or [])
    if not raw_evs and candidate.get("evidence_quote"):
        raw_evs = [{
            "quote": candidate.get("evidence_quote"),
            "start": candidate.get("evidence_start"),
            "end": candidate.get("evidence_end"),
            "evidence_id": None,
        }]
    seen_ev: set[str] = set()
    for ev in raw_evs:
        if not isinstance(ev, dict):
            continue
        quote = ev.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        evid = ev.get("evidence_id")
        if not isinstance(evid, str) or not evid:
            evid = "ev_local_" + sha256_hex(f"{quote}|{ev.get('start')}|{ev.get('end')}")[:16]
        if evid in seen_ev:
            continue
        seen_ev.add(evid)
        s, e = ev.get("start"), ev.get("end")
        row_id = "are_" + sha256_hex(f"{app_id}|{evid}")[:24]
        uow.conn.execute(
            "INSERT INTO ai_material_evidences "
            "(id, application_id, document_id, job_id, candidate_id, evidence_id, target_kind, target_id, "
            "quote, start_offset, end_offset, chunk_index, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (
                row_id, app_id, document_id, job_id, cid, evid, target_kind, str(target_id),
                quote, s if type(s) is int else None, e if type(e) is int else None,
                candidate.get("chunk_index") if type(candidate.get("chunk_index")) is int else None, now,
            ),
        )
        uow.touch()
    return app_id


def make_requirement_link_id(src_id: str, dst_id: str, rel_type: str = "depends") -> str:
    return "req_link_" + sha256_hex(f"{src_id}|{dst_id}|{rel_type}")[:24]


def apply_validated_relation(
    uow,
    rel: dict[str, Any],
    candidate_map: dict[str, dict],
    cand_by_id: dict[str, dict],
    *,
    job_id: str,
) -> dict[str, Any]:
    src_ref, dst_ref = rel.get("src"), rel.get("dst")
    rtype = rel.get("type")

    def resolve(ref: Any) -> tuple[str, str]:
        if isinstance(ref, str) and ref in candidate_map:
            info = candidate_map[ref]
            return str(info["kind"]), str(info["target_id"])
        if isinstance(ref, str) and ref in cand_by_id:
            raise field_error("endpoint", f"关系引用的候选未成功入库：{ref}")
        if isinstance(ref, str) and ":" in ref:
            k, tail = ref.split(":", 1)
            if k in TARGET_KINDS and tail:
                return k, tail
        raise field_error("endpoint", f"无法解析的关系端点：{ref!r}")

    sk, sid = resolve(src_ref)
    dk, did = resolve(dst_ref)
    if (sk, sid) == (dk, did):
        raise field_error("endpoint", "关系端点指向同一对象")

    evid = rel.get("evidence_id")
    persisted = (
        isinstance(evid, str) and bool(evid) and uow.conn.execute(
            "SELECT 1 FROM ai_material_evidences WHERE job_id = ? AND evidence_id = ? "
            "AND ((target_kind = ? AND target_id = ?) OR (target_kind = ? AND target_id = ?)) LIMIT 1",
            (job_id, evid, sk, sid, dk, did),
        ).fetchone()
    )
    if not persisted:
        raise field_error("evidence_id", "关系在该 job 与端点下缺少已持久化的证据，拒绝写入关系及映射", code="missing_persisted_evidence")

    info: dict[str, Any]
    if rtype == "depends_on":
        if sk == "task" and dk == "task":
            if not sid.isdigit() or not did.isdigit():
                raise field_error("endpoint", "task 端点 ID 非法")
            created = create_link(uow, {
                "src_kind": "task", "src_id": int(sid),
                "dst_kind": "task", "dst_id": int(did), "type": "depends",
            })
            link_kind, link_id_db = "record_link", str(created.get("id"))
            info = {"link_kind": link_kind, "link_id": created.get("id"), "src": f"task:{sid}", "dst": f"task:{did}"}
        elif sk == "requirement" and dk == "requirement":
            edge = {"from": sid, "to": did, "type": "depends"}
            full_links = list_requirement_links(uow.conn)
            if edge not in full_links:
                src_item = get_requirement(uow.conn, sid)
                if src_item is None:
                    raise field_error("endpoint", f"源需求不存在：{sid}")
                save_requirement(uow, src_item, full_links + [edge], create=False)
            link_kind = "requirement_link"
            link_id_db = make_requirement_link_id(sid, did, "depends")
            info = {"link_kind": link_kind, "link_id": link_id_db, "src": f"requirement:{sid}", "dst": f"requirement:{did}"}
        else:
            raise field_error("type", f"depends_on 不支持 {sk}→{dk}")
    elif rtype in ("realizes", "affects"):
        expected_src = "task" if rtype == "realizes" else "risk"
        if sk != expected_src or dk != "requirement":
            raise field_error("type", f"{rtype} 需要 {expected_src}→requirement 端点")
        if get_requirement(uow.conn, did) is None:
            raise field_error("dst", f"目标需求不存在：{did}")
        if not sid.isdigit() or not uow.conn.execute(
            "SELECT 1 FROM records WHERE id = ? AND kind = ?", (int(sid), sk)
        ).fetchone():
            raise field_error("src", f"目标记录不存在：{sk}:{sid}")
        link_kind = "requirement_record_link"
        link_id_db = "rrl_" + sha256_hex(f"{did}|{sk}|{sid}|{rtype}")[:24]
        cur = uow.conn.execute(
            "INSERT INTO requirement_record_links (id, requirement_id, target_kind, target_id, type, evidence_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(requirement_id, target_kind, target_id, type) DO NOTHING",
            (link_id_db, did, sk, sid, rtype, evid, _now()),
        )
        uow.touch()
        if cur.rowcount:
            uow.add_audit("requirement_record_link.create", "requirement_record_link", link_id_db, None, {
                "requirement_id": did, "target_kind": sk, "target_id": sid, "type": rtype,
            })
        info = {
            "link_kind": link_kind, "link_id": link_id_db,
            "requirement_id": did, "target_kind": sk, "target_id": sid,
        }
    else:
        raise field_error("type", f"不支持落库的关系类型：{rtype!r}")

    uow.conn.execute(
        "INSERT INTO ai_material_relation_evidences (link_kind, link_id, job_id, evidence_id, created_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(link_kind, link_id, evidence_id) DO NOTHING",
        (link_kind, link_id_db, job_id, str(evid), _now()),
    )
    uow.touch()
    return info


def query_relation_evidences_for_target(conn, target_kind: str, target_id: str) -> list[dict[str, Any]]:
    pairs: set[tuple[str, str]] = set()
    for (lid,) in conn.execute(
        "SELECT id FROM requirement_record_links WHERE target_kind = ? AND target_id = ?",
        (target_kind, target_id),
    ).fetchall():
        pairs.add(("requirement_record_link", str(lid)))
    if target_kind in ("task", "risk", "agenda") and str(target_id).isdigit():
        for (lid,) in conn.execute(
            "SELECT id FROM record_links WHERE (src_kind = ? AND src_id = ?) OR (dst_kind = ? AND dst_id = ?)",
            (target_kind, int(target_id), target_kind, int(target_id)),
        ).fetchall():
            pairs.add(("record_link", str(lid)))
    if target_kind == "requirement":
        for a, b, t in conn.execute(
            "SELECT src_id, dst_id, type FROM requirement_links WHERE src_id = ? OR dst_id = ?",
            (target_id, target_id),
        ).fetchall():
            if t == "depends":
                pairs.add(("requirement_link", make_requirement_link_id(a, b, t)))
    if not pairs:
        return []
    lids = sorted({lid for _lk, lid in pairs})
    marks = ",".join("?" for _ in lids)
    out: list[dict[str, Any]] = []
    for lk, lid, jid, eid, ts in conn.execute(
        f"SELECT link_kind, link_id, job_id, evidence_id, created_at FROM ai_material_relation_evidences WHERE link_id IN ({marks}) ORDER BY created_at, link_id",
        tuple(lids),
    ).fetchall():
        if (lk, str(lid)) in pairs:
            out.append({"link_kind": lk, "link_id": lid, "job_id": jid, "evidence_id": eid, "created_at": ts})
    return out


def query_material_sources(conn, target_kind: str, target_id: str) -> list[dict[str, Any]]:
    apps = conn.execute(
        "SELECT id, job_id, document_id, candidate_id, target_kind, target_id, operation, candidate_snapshot, created_at "
        "FROM ai_material_applications WHERE target_kind = ? AND target_id = ? ORDER BY rowid ASC",
        (target_kind, target_id),
    ).fetchall()
    items: list[dict[str, Any]] = []
    for a in apps:
        try:
            snap = json.loads(a[7]) if a[7] else {}
        except ValueError:
            snap = {}
        doc_row = conn.execute(
            "SELECT id, source_text, text_hash, title, filename, media_type, created_at FROM ai_material_documents WHERE id = ?",
            (a[2],),
        ).fetchone()
        doc = (
            {
                "id": doc_row[0], "source_text": doc_row[1], "text_hash": doc_row[2],
                "title": doc_row[3], "filename": doc_row[4], "media_type": doc_row[5], "created_at": doc_row[6],
            }
            if doc_row else None
        )
        ev_rows = conn.execute(
            "SELECT evidence_id, quote, start_offset, end_offset, chunk_index FROM ai_material_evidences "
            "WHERE application_id = ? ORDER BY rowid ASC",
            (a[0],),
        ).fetchall()
        evs = [
            {
                "evidence_id": e[0], "quote": e[1], "start": e[2], "end": e[3],
                "start_offset": e[2], "end_offset": e[3], "chunk_index": e[4],
            }
            for e in ev_rows
        ]
        items.append({
            "application_id": a[0],
            "job_id": a[1],
            "document_id": a[2],
            "candidate_id": a[3],
            "target_kind": a[4],
            "target_id": a[5],
            "operation": a[6],
            "created_at": a[8],
            "candidate_snapshot": snap,
            "candidate": snap,
            "document": doc,
            "source_text": doc["source_text"] if doc else "",
            "evidences": evs,
        })
    return items

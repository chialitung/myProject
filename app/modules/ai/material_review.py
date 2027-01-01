"""Read-only material review preview plus shared operation/target helpers for apply."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.domain_common import field_error
from app.errors import AppError
from app.modules.ai.material_matching import prepare_layered, preview_token
from app.modules.ai.material_store import (
    TARGET_KINDS,
    build_requirement_item_for_save,
    build_requirement_link_target,
    find_application_mapping,
)
from app.modules.ai.pipeline.material_candidates import prepare_candidate_for_apply
from app.modules.records.application.precheck_local import precheck_import
from app.modules.records.domain import validate_record
from app.modules.records.infrastructure.repository import (
    DbRecordContext,
    business_date_of,
    domain_snapshot,
    normalize_changes,
)
from app.modules.records.queries import get_record_detail
from app.modules.requirements.domain import validate_item, validate_pool
from app.modules.requirements.queries import (
    get_requirement,
    list_requirement_links,
    list_requirements,
)

RECORD_KINDS = ("task", "risk", "agenda")
OP_ALIASES = {
    "create_record": "create",
    "update_record": "update",
    "create_link": "link",
    "link_record": "link",
    "create_requirement": "create",
    "update_requirement": "update",
}
META_CHANGE_KEYS = frozenset({
    "operation", "target_id", "target_ref", "ref_id", "related_id",
    "target_requirement_id", "requirement_id",
})
RECORD_REF_KEYS = ("target_id", "id", "target_ref", "ref_id", "related_id")
DIFF_SKIP_KEYS = frozenset({"updated_at", "revision", "links", "module_name", "stage_name", "stage_key"})

FIELD_LABELS = {
    "title": "标题",
    "kind": "类型",
    "status": "状态",
    "module_id": "所属模块",
    "stage_id": "所属阶段",
    "owner": "负责人",
    "detail": "详情",
    "result": "结果",
    "plan_start": "开始日期",
    "due_date": "截止日期",
    "actual_date": "实际完成日期",
    "need_info": "待补充信息",
    "progress": "进展",
    "task_ids": "关联任务",
    "risk_ids": "关联风险",
    "desc": "风险描述",
    "description": "描述",
    "action": "应对措施",
    "note": "备注",
    "due": "截止日期",
    "resolved_at": "解决时间",
    "agenda_type": "议程类型",
    "conclusion": "结论",
    "done_date": "完成日期",
    "completion_task_id": "完成任务",
    "requester": "提出人",
    "proposed_at": "提出日期",
    "version": "目标版本",
    "reason": "原因",
    "statement": "需求陈述",
    "user_story": "用户故事",
    "acceptance_criteria": "验收标准",
    "open_questions": "待澄清问题",
}


def resolve_operation(candidate: dict, data: dict | None, overrides: dict | None, *, allowed: tuple[str, ...] | None = None) -> str:
    ov = overrides if isinstance(overrides, dict) else {}
    raw = (
        ov.get("operation")
        or candidate.get("operation")
        or (data or {}).get("operation")
        or (candidate.get("data") or {}).get("operation")
        or "create"
    )
    op = OP_ALIASES.get(str(raw), str(raw))
    if allowed is not None and op not in allowed:
        raise field_error("operation", f"不支持的操作：{raw!r}")
    return op


def record_changes_for_apply(data: dict | None) -> dict:
    return {k: v for k, v in (data or {}).items() if k not in META_CHANGE_KEYS}


def resolve_record_target_id(conn, kind: str, candidate: dict, data: dict | None, overrides: dict | None) -> int:
    ov = overrides if isinstance(overrides, dict) else {}
    raw_data = candidate.get("data") if isinstance(candidate.get("data"), dict) else {}
    sources = (ov, raw_data, data or {})
    value: Any = None
    used_key = "target_id"
    found = False
    for key in RECORD_REF_KEYS:
        for src in sources:
            if key in src and src[key] is not None:
                value = src[key]
                used_key = key
                found = True
                break
        if found:
            break
    if not found:
        raise field_error("target_id", f"{kind} 候选缺少目标记录 ID（支持 target_id、id、target_ref、ref_id、related_id）")

    rid: int
    if type(value) is int:
        rid = value
    elif isinstance(value, str):
        s = value.strip()
        if ":" in s:
            prefix, tail = s.split(":", 1)
            if prefix.strip().lower() != kind:
                raise field_error(used_key, f"目标引用类型 {prefix.strip() or '空'} 与候选类型 {kind} 不一致")
            s = tail.strip()
        if not s.isdigit():
            raise field_error(used_key, f"无效的目标记录 ID：{value!r}")
        rid = int(s)
    else:
        raise field_error(used_key, f"无效的目标记录 ID：{value!r}")
    if rid <= 0:
        raise field_error(used_key, f"目标记录 ID 须为正整数：{value!r}")
    if get_record_detail(conn, kind, rid) is None:
        raise field_error(used_key, f"目标 {kind} 记录不存在：{rid}")
    return rid


def _requirement_data_with_ref(data: dict, candidate: dict, overrides: dict | None) -> dict:
    ov = overrides if isinstance(overrides, dict) else {}
    out = dict(data or {})
    if out.get("target_requirement_id") or out.get("requirement_id") or ov.get("target_requirement_id") or ov.get("requirement_id"):
        return out
    raw_data = candidate.get("data") if isinstance(candidate.get("data"), dict) else {}
    for key in RECORD_REF_KEYS:
        val = next((src[key] for src in (ov, raw_data, data or {}) if src.get(key) is not None), None)
        if val is None:
            continue
        if not isinstance(val, str) or not val.strip():
            raise field_error(key, f"无效的目标需求 ID：{val!r}")
        s = val.strip()
        if ":" in s:
            prefix, tail = s.split(":", 1)
            if prefix.strip().lower() != "requirement":
                raise field_error(key, f"目标引用类型 {prefix.strip()} 与需求不一致")
            s = tail.strip()
        if not s:
            raise field_error(key, "目标需求 ID 不能为空")
        out["target_requirement_id"] = s
        return out
    return out


def _merge_changes(data: dict, overrides: dict | None) -> dict:
    merged = dict(data or {})
    for k, v in (overrides or {}).items():
        if v is None:
            merged.pop(k, None)
        else:
            merged[k] = v
    return merged


def _record_update_snapshot(conn, kind: str, rid: int, changes: dict, acknowledgements: list | None = None) -> tuple[dict, dict]:
    detail = get_record_detail(conn, kind, rid)
    if detail is None:
        raise field_error("target_id", f"目标 {kind} 记录不存在：{rid}")
    prev = domain_snapshot(detail)
    norm_changes = normalize_changes(kind, changes)
    data_for_validate = dict(norm_changes)
    out_links = [
        dict(r) for r in conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id, type, progress_id "
            "FROM record_links WHERE src_kind = ? AND src_id = ?",
            (kind, rid),
        )
    ]
    rctx = DbRecordContext(conn, links=out_links)
    r = validate_record(
        kind, data_for_validate, prev=prev, ctx=rctx,
        business_date=business_date_of(conn), acknowledgements=acknowledgements,
    )
    return prev, r


def _record_create_after(conn, kind: str, changes: dict, acknowledgements: list | None = None) -> dict:
    r = validate_record(
        kind, normalize_changes(kind, changes), prev=None,
        ctx=DbRecordContext(conn, links=[]), business_date=business_date_of(conn),
        acknowledgements=acknowledgements, defer_assignment=True,
    )
    return {**r, "kind": kind}


def material_update_changes(conn, kind, rid, data, overrides):
    """An explicit progress-only review must never copy inferred defaults over a target."""
    note = (overrides or {}).get("progress_note", data.get("progress_note"))
    if note is None:
        return record_changes_for_apply(data)
    if not isinstance(note, str) or not note.strip():
        raise field_error("progress_note", "请输入进展正文")
    detail = get_record_detail(conn, kind, rid)
    previous = detail.get("progress") or []
    from datetime import date
    day = (overrides or {}).get("progress_date", data.get("progress_date")) or business_date_of(conn)
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (ValueError, TypeError):
        raise field_error("progress_date", "请输入有效进展日期")
    entry = {"id": uuid4().hex, "date": day, "body": note.strip()}
    return {"progress": [*previous, entry]}


def precheck_record_for_apply(
    db_path, conn, kind: str, candidate: dict, data: dict, overrides: dict | None,
) -> tuple[str, dict]:
    rec_op = resolve_operation(candidate, data, overrides, allowed=("create", "update", "link"))
    if rec_op == "link":
        resolve_record_target_id(conn, kind, candidate, data, overrides)
        return rec_op, {"can_save": True, "issues": [], "duplicates": []}
    if rec_op == "update":
        rid = resolve_record_target_id(conn, kind, candidate, data, overrides)
        prev_detail = get_record_detail(conn, kind, rid)
        merged = {**domain_snapshot(prev_detail or {}), **material_update_changes(conn, kind, rid, data, overrides), "id": rid}
        return rec_op, precheck_import(db_path, kind, merged, exclude_id=rid)
    return rec_op, precheck_import(db_path, kind, data)


def _requirement_save_preview(conn, req_item: dict, is_create: bool) -> dict:
    existing = get_requirement(conn, req_item["id"])
    active_ids = {int(r[0]) for r in conn.execute("SELECT id FROM modules WHERE deleted = 0").fetchall()}
    allowed_ids = set(active_ids)
    if existing is not None and not is_create and existing["module_id"] is not None:
        allowed_ids.add(int(existing["module_id"]))
    clean_item = validate_item(req_item, prev=existing, create=is_create, module_ids=allowed_ids)

    pool_items = [
        clean_item if r["id"] == clean_item["id"] else r
        for r in list_requirements(conn)
    ]
    if is_create:
        pool_items.append(clean_item)
    pool_module_ids = active_ids | {int(r["module_id"]) for r in pool_items if r["module_id"] is not None}
    links = list_requirement_links(conn)
    validate_pool(pool_items, links, pool_module_ids)
    return clean_item


def _build_diff(before: dict, after: dict) -> list[dict]:
    out: list[dict] = []
    keys = [k for k in before if k not in DIFF_SKIP_KEYS]
    keys.extend(k for k in after if k not in DIFF_SKIP_KEYS and k not in before)
    missing = object()
    for k in keys:
        bv = before.get(k, missing)
        av = after.get(k, missing)
        if bv is av or (bv is not missing and av is not missing and type(bv) is type(av) and bv == av):
            continue
        if bv is missing and av in (None, "", [], {}):
            continue
        out.append({
            "field": k,
            "label": FIELD_LABELS.get(k, k),
            "before": None if bv is missing else bv,
            "after": None if av is missing else av,
        })
    return out


class _LabelResolver:
    def __init__(self, conn) -> None:
        self.conn = conn
        self.cache: dict[tuple[str, str], str] = {}

    def title_of(self, kind: str, target_id: Any) -> str:
        key = (kind, str(target_id))
        if key in self.cache:
            return self.cache[key]
        title = None
        if kind == "requirement":
            row = self.conn.execute("SELECT title FROM requirements WHERE id = ?", (str(target_id),)).fetchone()
            title = row[0] if row else None
        elif kind in RECORD_KINDS and str(target_id).isdigit():
            row = self.conn.execute(
                "SELECT title FROM records WHERE kind = ? AND id = ?", (kind, int(target_id))
            ).fetchone()
            title = row[0] if row else None
        label = str(title) if title else f"{kind}:{target_id}"
        self.cache[key] = label
        return label


def _existing_relations(conn, labels: _LabelResolver, kind: str, target_id: Any) -> list[dict]:
    out: list[dict] = []

    def add(sk: str, sid: Any, dk: str, did: Any, rtype: Any) -> None:
        src = f"{sk}:{sid}"
        dst = f"{dk}:{did}"
        out.append({
            "src": src,
            "dst": dst,
            "type": rtype,
            "src_label": labels.title_of(sk, sid),
            "dst_label": labels.title_of(dk, did),
        })

    if kind in RECORD_KINDS:
        rid = int(target_id)
        for r in conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id, type FROM record_links "
            "WHERE (src_kind = ? AND src_id = ?) OR (dst_kind = ? AND dst_id = ?) ORDER BY id ASC",
            (kind, rid, kind, rid),
        ).fetchall():
            add(r[0], r[1], r[2], r[3], r[4])
        for r in conn.execute(
            "SELECT requirement_id, target_kind, target_id, type FROM requirement_record_links "
            "WHERE target_kind = ? AND target_id = ? ORDER BY rowid ASC",
            (kind, str(rid)),
        ).fetchall():
            add(r[1], r[2], "requirement", r[0], r[3])
    elif kind == "requirement":
        rid = str(target_id)
        for r in conn.execute(
            "SELECT src_id, dst_id, type FROM requirement_links "
            "WHERE src_id = ? OR dst_id = ? ORDER BY rowid ASC",
            (rid, rid),
        ).fetchall():
            add("requirement", r[0], "requirement", r[1], r[2])
        for r in conn.execute(
            "SELECT requirement_id, target_kind, target_id, type FROM requirement_record_links "
            "WHERE requirement_id = ? ORDER BY rowid ASC",
            (rid,),
        ).fetchall():
            add(r[1], r[2], "requirement", r[0], r[3])
    return out


def _relation_exists(conn, sk: str | None, sid: Any, dk: str | None, did: Any, rtype: Any) -> bool:
    if not sk or not dk or sid is None or did is None:
        return False
    if rtype == "depends_on":
        if sk == "task" and dk == "task":
            row = conn.execute(
                "SELECT 1 FROM record_links WHERE src_kind = 'task' AND src_id = ? "
                "AND dst_kind = 'task' AND dst_id = ? AND type = 'depends' LIMIT 1",
                (int(sid), int(did)),
            ).fetchone() if str(sid).isdigit() and str(did).isdigit() else None
            return row is not None
        if sk == "requirement" and dk == "requirement":
            return conn.execute(
                "SELECT 1 FROM requirement_links WHERE src_id = ? AND dst_id = ? AND type = 'depends' LIMIT 1",
                (str(sid), str(did)),
            ).fetchone() is not None
        return False
    if rtype in ("realizes", "affects"):
        if dk != "requirement" or sk not in RECORD_KINDS:
            return False
        return conn.execute(
            "SELECT 1 FROM requirement_record_links WHERE requirement_id = ? AND target_kind = ? "
            "AND target_id = ? AND type = ? LIMIT 1",
            (str(did), sk, str(sid), rtype),
        ).fetchone() is not None
    return False


def _parse_ref_endpoint(ref: Any, conn, labels: _LabelResolver) -> tuple[str | None, Any, str]:
    if not isinstance(ref, str) or not ref.strip():
        return None, None, ""
    s = ref.strip()
    if ":" in s:
        prefix, tail = s.split(":", 1)
        prefix = prefix.strip().lower()
        tail = tail.strip()
        if prefix == "requirement" and tail:
            return "requirement", tail, labels.title_of("requirement", tail)
        if prefix in RECORD_KINDS and tail.isdigit():
            return prefix, int(tail), labels.title_of(prefix, int(tail))
        return None, None, s
    row = conn.execute("SELECT 1 FROM requirements WHERE id = ?", (s,)).fetchone()
    if row is not None:
        return "requirement", s, labels.title_of("requirement", s)
    return None, None, s


def _resolve_candidate_relation_target(
    conn, job_id: str, cand: dict, overrides: dict | None, labels: _LabelResolver, db_path,
) -> tuple[str | None, Any, str | None]:
    cid = str(cand.get("candidate_id") or "")
    ckind = (cand.get("data") or {}).get("kind") or cand.get("kind")
    mapping = find_application_mapping(conn, job_id, cid)
    if mapping is not None:
        mk = str(mapping["target_kind"])
        mid = mapping["target_id"]
        if mk in RECORD_KINDS:
            mid_val: Any = int(str(mid)) if str(mid).isdigit() else str(mid)
            return mk, mid_val, labels.title_of(mk, mid_val) if str(mid).isdigit() else None
        return mk, str(mid), labels.title_of(mk, mid)

    try:
        pk, pdata = prepare_candidate_for_apply(cand, overrides, db_path)
        ck = pk or ckind
        if ck == "requirement":
            req_op = resolve_operation(cand, pdata, overrides, allowed=None)
            if req_op == "link":
                req_data = _requirement_data_with_ref(pdata, cand, overrides)
                merged_ov = {k: v for k, v in (overrides or {}).items() if v is not None}
                tid = build_requirement_link_target(conn, {**req_data, **merged_ov})
                return "requirement", tid, labels.title_of("requirement", tid)
            if req_op == "update":
                req_data = _requirement_data_with_ref(pdata, cand, overrides)
                item, _is_create, _op = build_requirement_item_for_save(conn, req_data, cand, overrides)
                return "requirement", item["id"], item.get("title")
        elif ck in RECORD_KINDS:
            rec_op = resolve_operation(cand, pdata, overrides)
            if rec_op in ("update", "link"):
                rid = resolve_record_target_id(conn, ck, cand, pdata, overrides)
                return ck, rid, labels.title_of(ck, rid)
    except Exception:
        return ckind if ckind in TARGET_KINDS else None, None, None
    return None, None, None


def _issues_from_error(exc: AppError) -> list[dict]:
    items: list[dict] = []
    fields = exc.details.get("fields") if isinstance(exc.details, dict) else None
    if isinstance(fields, list) and fields:
        for f in fields:
            if isinstance(f, dict):
                items.append({
                    "field": str(f.get("field") or exc.field or ""),
                    "severity": "error",
                    "code": str(f.get("code") or exc.code),
                    "message": str(f.get("message") or exc.message),
                })
    if not items:
        items.append({
            "field": exc.field or "",
            "severity": "error",
            "code": exc.code,
            "message": exc.message,
        })
    return items


def _base_item(cid: Any, kind: str = "", operation: str = "create") -> dict:
    return {
        "candidate_id": cid,
        "kind": kind,
        "operation": operation,
        "target": None,
        "before": {},
        "after": {},
        "diff": [],
        "existing_relations": [],
        "issues": [],
        "duplicates": [],
        "can_apply": False,
    }


def _add_issue_once(item: dict, issue: dict) -> None:
    key = (issue.get("field"), issue.get("code"), issue.get("message"))
    for existing in item["issues"]:
        if (existing.get("field"), existing.get("code"), existing.get("message")) == key:
            return
    item["issues"].append(issue)


def build_review_preview(conn, db_path, job_data: dict, payload: dict, *, prepared=None) -> dict:
    job_id = str(job_data.get("job_id") or "")
    job_result = job_data.get("result") if isinstance(job_data.get("result"), dict) else {}
    version = job_result.get("pipeline_version", "v11")
    if version not in ("v11", "layered"):
        raise field_error("pipeline_version", "不支持的材料任务版本")
    layered = version == "layered"
    cache = {}
    raw_cands = list(job_data.get("candidates") or []) + list(job_result.get("rejected_candidates") or [])
    all_cands: list[dict] = []
    by_cid: dict[str, dict] = {}
    for c in raw_cands:
        if isinstance(c, dict) and c.get("candidate_id") and str(c["candidate_id"]) not in by_cid:
            by_cid[str(c["candidate_id"])] = c
            all_cands.append(c)

    raw_selected = payload.get("selected")
    if raw_selected is None:
        entries: list[Any] = [{"candidate_id": c["candidate_id"]} for c in all_cands]
    elif isinstance(raw_selected, list):
        entries = raw_selected
    else:
        raise field_error("selected", "selected 须为数组或省略")

    material_proposed_at = payload.get("proposed_at") or job_result.get("material_date")
    if layered:
        material_proposed_at = job_result.get("material_date")
    labels = _LabelResolver(conn)

    overrides_by_cid: dict[str, dict] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("candidate_id"), str) and isinstance(entry.get("overrides"), dict):
            overrides_by_cid[entry["candidate_id"]] = entry["overrides"]

    items: list[dict] = []
    for entry in entries:
        if isinstance(entry, dict):
            cid = entry.get("candidate_id")
            overrides = entry.get("overrides")
        else:
            cid, overrides = None, None
        item = _base_item(cid if isinstance(cid, str) else (str(cid) if cid is not None else None))
        items.append(item)

        try:
            if overrides is not None and not isinstance(overrides, dict):
                raise field_error("overrides", "overrides 须为对象")
            if not isinstance(cid, str) or cid not in by_cid:
                raise field_error("candidate_id", "候选 ID 不属于该材料任务结果", code="candidate_not_found")
            cand = by_cid[cid]
            original = overrides
            if layered:
                kind, data, overrides = prepare_layered(conn, job_result, cand, overrides or {}, db_path, item, cache)
                if cand.get("layer") == "isolated":
                    cand = {**cand, "manual_correction": True, "original_title": cand.get("title")}
            else:
                kind, data = prepare_candidate_for_apply(cand, overrides, db_path)
            item["kind"] = kind
            item["operation"] = resolve_operation(cand, data, overrides, allowed=None)

            if kind == "requirement":
                req_op = item["operation"]
                if req_op == "link":
                    req_data = _requirement_data_with_ref(data, cand, overrides)
                    merged_ov = {k: v for k, v in (overrides or {}).items() if v is not None}
                    target_rid = build_requirement_link_target(conn, {**req_data, **merged_ov})
                    old = get_requirement(conn, target_rid)
                    item["target"] = {"kind": "requirement", "id": target_rid, "title": old.get("title") or target_rid}
                    item["before"] = old or {}
                    item["after"] = dict(old or {})
                    item["existing_relations"] = _existing_relations(conn, labels, "requirement", target_rid)
                    item["can_apply"] = True
                else:
                    req_data = _requirement_data_with_ref(data, cand, overrides)
                    req_item, is_create, op_out = build_requirement_item_for_save(
                        conn, req_data, cand, overrides,
                        material_proposed_at=material_proposed_at,
                    )
                    item["operation"] = op_out
                    old = None if is_create else get_requirement(conn, req_item["id"])
                    clean_item = _requirement_save_preview(conn, req_item, is_create)
                    item["before"] = old or {}
                    item["after"] = clean_item
                    if not is_create:
                        item["target"] = {"kind": "requirement", "id": clean_item["id"], "title": (old or {}).get("title") or clean_item.get("title") or ""}
                        item["existing_relations"] = _existing_relations(conn, labels, "requirement", clean_item["id"])
                    titles = {str(r["title"]): r for r in list_requirements(conn) if r["id"] != clean_item["id"]}
                    dup = titles.get(clean_item.get("title") or "")
                    if dup is not None:
                        item["duplicates"] = [{
                            "kind": "requirement", "id": dup["id"], "title": dup["title"], "reason": "标题完全相同",
                        }]
                    item["can_apply"] = True
            elif kind in RECORD_KINDS:
                rec_op = resolve_operation(cand, data, overrides, allowed=("create", "update", "link"))
                item["operation"] = rec_op
                changes = record_changes_for_apply(data)
                if rec_op == "create":
                    item["before"] = {}
                    item["after"] = _record_create_after(conn, kind, changes)
                    pc = precheck_import(db_path, kind, changes)
                    item["issues"] = [dict(i) for i in (pc.get("issues") or [])]
                    item["duplicates"] = list(pc.get("duplicates") or [])
                    item["can_apply"] = bool(pc.get("can_save"))
                elif rec_op == "update":
                    rid = resolve_record_target_id(conn, kind, cand, data, overrides)
                    changes = material_update_changes(conn, kind, rid, data, overrides)
                    prev, after_r = _record_update_snapshot(conn, kind, rid, changes)
                    item["target"] = {"kind": kind, "id": rid, "title": prev.get("title") or f"{kind}:{rid}"}
                    item["before"] = prev
                    item["after"] = after_r
                    item["existing_relations"] = _existing_relations(conn, labels, kind, rid)
                    pc = precheck_import(db_path, kind, after_r, exclude_id=rid)
                    item["issues"] = [dict(i) for i in (pc.get("issues") or [])]
                    item["duplicates"] = list(pc.get("duplicates") or [])
                    item["can_apply"] = bool(pc.get("can_save"))
                else:
                    rid = resolve_record_target_id(conn, kind, cand, data, overrides)
                    prev = domain_snapshot(get_record_detail(conn, kind, rid))
                    item["target"] = {"kind": kind, "id": rid, "title": prev.get("title") or f"{kind}:{rid}"}
                    item["before"] = prev
                    item["after"] = dict(prev)
                    item["existing_relations"] = _existing_relations(conn, labels, kind, rid)
                    item["can_apply"] = True
            else:
                _add_issue_once(item, {
                    "field": "kind", "severity": "error", "code": "unsupported_kind",
                    "message": f"不支持的目标类型：{kind or '未知'}",
                })
                item["can_apply"] = False
        except AppError as exc:
            for issue in _issues_from_error(exc):
                _add_issue_once(item, issue)
        except Exception as exc:
            _add_issue_once(item, {
                "field": "", "severity": "error", "code": "preview_error",
                "message": f"{type(exc).__name__}: {str(exc)[:160]}",
            })

        if any(i.get("severity") == "error" for i in item["issues"]):
            item["can_apply"] = False
        item["diff"] = _build_diff(item["before"], item["after"])
        if layered and item["can_apply"]:
            item["preview_token"] = preview_token(job_id, item, original)
            if prepared is not None:
                prepared.append(({"candidate_id": cid, "status": cand.get("status"),
                                  "reason_codes": cand.get("reason_codes") or [], "overrides": overrides,
                                  "review_input": original or {}},
                                 kind, data, cand))

    raw_relations = job_result.get("relations") if isinstance(job_result.get("relations"), list) else []
    relations: list[dict] = []
    for rel in raw_relations:
        if not isinstance(rel, dict):
            continue
        src_ref, dst_ref = rel.get("src"), rel.get("dst")

        def endpoint(ref: Any) -> tuple[str | None, Any, str]:
            if isinstance(ref, str) and ref in by_cid:
                ck, tid, tlabel = _resolve_candidate_relation_target(
                    conn, job_id, by_cid[ref], overrides_by_cid.get(ref), labels, db_path,
                )
                cand = by_cid[ref]
                cand_title = (cand.get("data") or {}).get("title") or cand.get("title")
                label = cand_title if isinstance(cand_title, str) and cand_title.strip() else (tlabel or ref)
                return ck, tid, label
            return _parse_ref_endpoint(ref, conn, labels)

        sk, sid, slabel = endpoint(src_ref)
        dk, did, dlabel = endpoint(dst_ref)
        relations.append({
            "src": src_ref,
            "dst": dst_ref,
            "type": rel.get("type"),
            "evidence_id": rel.get("evidence_id"),
            "src_label": slabel,
            "dst_label": dlabel,
            "exists": _relation_exists(conn, sk, sid, dk, did, rel.get("type")),
        })

    return {"job_id": job_id, "items": items, "relations": relations}

"""Pure import planning (id_map + domain validation + issue collection) and UoW apply."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.domain_common import STAGE_NAMES, clean_title, ident, nonempty
from app.errors import AppError
from app.modules.records.domain import RecordContext, validate_link, validate_record
from app.modules.records.domain.validators import AGENDA_TYPES, RECORD_KINDS
from app.modules.records.infrastructure.repository import insert_aggregate
from app.modules.requirements.domain import FIELDS as REQ_FIELDS
from app.modules.requirements.domain import STATUSES as REQ_STATUSES
from app.modules.requirements.domain import TYPES as REQ_LINK_TYPES
from app.modules.requirements.domain import valid_id as req_valid_id
from app.modules.requirements.domain import validate_item
from app.modules.requirements.infrastructure import repository as req_repo
from app.modules.workspace.domain import (
    STAGE_KEYS,
    STAGE_STATUSES,
    validate_module,
    validate_stage,
)
from app.modules.workspace.infrastructure import repository as ws_repo

RECORD_STATUSES = {
    "task": ("todo", "doing", "done"),
    "risk": ("open", "doing", "resolved", "ignored"),
    "agenda": ("open", "doing", "done"),
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _as_int(v: Any, default: int = 0) -> int:
    if type(v) is int:
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    try:
        return int(str(v).strip())
    except (ValueError, TypeError):
        return default


def _issue_field(exc: AppError) -> str:
    f = exc.field
    if f:
        return f
    if isinstance(exc.details, dict):
        fields = exc.details.get("fields")
        if isinstance(fields, list) and fields and isinstance(fields[0], dict):
            return str(fields[0].get("field") or "$")
    return "$"


def _parse_tombstones(raw_list: Any) -> set[tuple[str, int]]:
    out: set[tuple[str, int]] = set()
    for item in raw_list or []:
        if isinstance(item, dict):
            k = item.get("kind")
            eid = item.get("entity_id", item.get("id"))
            if isinstance(k, str) and ident(eid):
                out.add((k, int(eid)))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            k, eid = item
            if isinstance(k, str) and ident(eid):
                out.add((k, int(eid)))
    return out


def _source_sequences(normalized: dict) -> dict[str, int]:
    raw = normalized.get("sequences") or {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        if isinstance(k, str) and type(v) is int and v > 0:
            out[k] = v
    return out


def plan_import(
    normalized: dict[str, Any],
    current: dict[str, Any],
    mode: str = "fresh",
    *,
    max_issues_in_id_map: bool = True,
) -> dict[str, Any]:
    """Compute id_map, planned rows, and per-item issues without touching any database.

    mode:
      - fresh: keep source IDs where possible (avoiding conflicts/tombstones).
      - merge: reuse modules by (name, code) and stages by (module_id, name), append records with fresh IDs.
      - replace: caller clears existing rows and tombstones them; all colliding/retired source IDs get new IDs.
    """
    if mode not in ("fresh", "merge", "replace"):
        raise AppError("validation_error", "mode 必须为 merge 或 replace", 422, {"field": "mode"})

    issues: list[dict[str, Any]] = []

    def add_issue(kind: str, old_id: Any, field: str, reason: str, action: str) -> None:
        issues.append({"kind": kind, "old_id": old_id, "field": field, "reason": reason, "action": action})

    cur_tombs = set(current.get("tombstones") or set())
    norm_tombs = _parse_tombstones(normalized.get("tombstones"))
    all_tombs = cur_tombs | norm_tombs
    module_tomb = {eid for k, eid in all_tombs if k == "module"}
    stage_tomb = {eid for k, eid in all_tombs if k == "stage"}
    record_tomb = {eid for k, eid in all_tombs if k in ("record", *RECORD_KINDS)}

    cur_modules = list(current.get("modules") or [])
    cur_stages = list(current.get("stages") or [])
    cur_rec_ids = {int(x) for x in current.get("record_ids") or ()}
    max_ids = current.get("max_ids") or {}
    sequences = _source_sequences(normalized)

    src_modules = normalized.get("modules") or []
    src_stages = normalized.get("stages") or []
    src_records: list[tuple[str, int, dict]] = []
    for kind, key in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
        for idx, row in enumerate(normalized.get(key) or []):
            if isinstance(row, dict):
                src_records.append((kind, idx, row))
            else:
                src_records.append((kind, idx, {"_invalid_row": True, "old_index": idx}))

    max_src_mod = max([m.get("id") for m in src_modules if isinstance(m, dict) and ident(m.get("id"))] or [0])
    max_src_stage = max([s.get("id") for s in src_stages if isinstance(s, dict) and ident(s.get("id"))] or [0])
    max_src_rec = max([r.get("id") for _, _, r in src_records if ident(r.get("id"))] or [0])

    # ---------------- Modules ----------------
    module_map: dict[int, int] = {}
    module_inserts: list[dict] = []
    module_meta: dict[int, dict] = {}
    used_module_ids = {int(m["id"]) for m in cur_modules}
    mod_counter = max(int(max_ids.get("module") or 0), max_src_mod, *used_module_ids, *module_tomb, 0) + 1

    def next_free_module() -> int:
        nonlocal mod_counter
        while mod_counter in used_module_ids or mod_counter in module_tomb:
            mod_counter += 1
        uid = mod_counter
        used_module_ids.add(uid)
        mod_counter += 1
        return uid

    by_name_code: dict[tuple[str, str], list[int]] = {}
    for m in cur_modules:
        by_name_code.setdefault((str(m.get("name") or ""), str(m.get("code") or "")), []).append(int(m["id"]))

    seen_old_mod: set[int] = set()
    module_conflicts: list[dict] = []
    for idx, raw in enumerate(src_modules):
        old_id = raw.get("id") if isinstance(raw, dict) else None
        old_key = int(old_id) if ident(old_id) else None
        if old_key is not None and old_key in seen_old_mod:
            add_issue("module", old_id, "id", "模块 ID 重复，已剔除重复项", "excluded")
            continue
        if old_key is not None:
            seen_old_mod.add(old_key)
        if not isinstance(raw, dict):
            add_issue("module", old_id, "$", "模块行不是对象", "excluded")
            continue

        reuse_mid = None
        if mode == "merge":
            cands = by_name_code.get((str(raw.get("name") or ""), str(raw.get("code") or "")), [])
            if cands:
                reuse_mid = cands[0]

        if reuse_mid is not None:
            if old_key is not None:
                module_map[old_key] = reuse_mid
            module_meta[reuse_mid] = {"id": reuse_mid, "name": raw.get("name"), "reused": True}
            module_conflicts.append({"type": "module_name", "old_id": old_key, "existing_id": reuse_mid, "name": raw.get("name")})
            continue

        try:
            r = validate_module(raw)
        except AppError as exc:
            if not nonempty(raw.get("name")):
                add_issue("module", old_id, exc.field or "name", exc.message, "excluded")
                continue
            cand = dict(raw)
            cand["name"] = raw["name"]
            cand["order_no"] = _as_int(raw.get("order_no"), 0)
            cand["archived"] = 1 if raw.get("archived") in (True, 1) else 0
            r = cand
            add_issue("module", old_id, _issue_field(exc), exc.message, "preserved_legacy_value")

        if old_key is not None and old_key not in used_module_ids and old_key not in module_tomb:
            new_id = old_key
            used_module_ids.add(new_id)
        else:
            new_id = next_free_module()
            if old_key is not None and (old_key in module_tomb or old_key in {int(m["id"]) for m in cur_modules}):
                add_issue("module", old_id, "id", "原 ID 与现有 ID 或墓碑冲突，已分配新 ID", "remapped_id")
        r["id"] = new_id
        r.setdefault("order_no", idx)
        r.setdefault("archived", 0)
        r.setdefault("code", None)
        r.setdefault("source", None)
        r.setdefault("note", None)
        module_inserts.append(r)
        module_meta[new_id] = {"id": new_id, "name": r["name"], "reused": False}
        if old_key is not None:
            module_map[old_key] = new_id

    all_target_module_ids = {int(m["id"]) for m in cur_modules} | {r["id"] for r in module_inserts}

    # ---------------- Stages ----------------
    stage_map: dict[int, int] = {}
    stage_inserts: list[dict] = []
    stage_module_of: dict[int, int] = {}
    used_stage_ids = {int(s["id"]) for s in cur_stages}
    stage_counter = max(int(max_ids.get("stage") or 0), max_src_stage, *used_stage_ids, *stage_tomb, 0) + 1

    def next_free_stage() -> int:
        nonlocal stage_counter
        while stage_counter in used_stage_ids or stage_counter in stage_tomb:
            stage_counter += 1
        uid = stage_counter
        used_stage_ids.add(uid)
        stage_counter += 1
        return uid

    existing_stage_by_mod_name: dict[tuple[int, str], int] = {}
    for s in cur_stages:
        key = (int(s["module_id"]), str(s.get("name") or ""))
        existing_stage_by_mod_name.setdefault(key, int(s["id"]))

    target_stage_module: dict[int, int] = {int(s["id"]): int(s["module_id"]) for s in cur_stages}
    seen_old_stage: set[int] = set()
    stage_conflicts: list[dict] = []
    for idx, raw in enumerate(src_stages):
        old_id = raw.get("id") if isinstance(raw, dict) else None
        old_key = int(old_id) if ident(old_id) else None
        if old_key is not None and old_key in seen_old_stage:
            add_issue("stage", old_id, "id", "阶段 ID 重复，已剔除重复项", "excluded")
            continue
        if old_key is not None:
            seen_old_stage.add(old_key)
        if not isinstance(raw, dict):
            add_issue("stage", old_id, "$", "阶段行不是对象", "excluded")
            continue
        old_mid = raw.get("module_id")
        new_mid = module_map.get(int(old_mid)) if type(old_mid) is int else None
        if new_mid is None and type(old_mid) is int and old_mid in all_target_module_ids and old_mid not in module_map:
            new_mid = old_mid if mode == "merge" else None
        if new_mid is None or new_mid not in all_target_module_ids:
            add_issue("stage", old_id, "module_id", "所属模块不存在或未导入，已剔除该阶段", "excluded")
            continue

        skey = raw.get("stage_key")
        if skey not in STAGE_KEYS:
            add_issue("stage", old_id, "stage_key", "未知阶段类型 stage_key", "excluded")
            continue
        status = raw.get("status", "not_started")
        if status not in STAGE_STATUSES:
            add_issue("stage", old_id, "status", "未知阶段状态 status", "excluded")
            continue
        prog = raw.get("progress", 0)
        if type(prog) not in (int, float) or not (0 <= prog <= 100):
            add_issue("stage", old_id, "progress", "进度须在 0 到 100 之间且为数值", "excluded")
            continue

        name = raw.get("name") if isinstance(raw.get("name"), str) and raw.get("name") else STAGE_NAMES[skey]
        reuse_sid = existing_stage_by_mod_name.get((new_mid, name)) if mode == "merge" else None
        if reuse_sid is not None:
            if old_key is not None:
                stage_map[old_key] = reuse_sid
            target_stage_module[reuse_sid] = new_mid
            stage_conflicts.append({"type": "stage_name", "old_id": old_key, "existing_id": reuse_sid, "name": name})
            continue

        if old_key is not None and old_key not in used_stage_ids and old_key not in stage_tomb:
            new_sid = old_key
            used_stage_ids.add(new_sid)
        else:
            new_sid = next_free_stage()
        cand = {
            "id": new_sid,
            "module_id": new_mid,
            "seq": _as_int(raw.get("seq"), 0) or 1,
            "stage_key": skey,
            "name": name,
            "status": status,
            "plan_start": raw.get("plan_start"),
            "plan_end": raw.get("plan_end"),
            "actual_start": raw.get("actual_start"),
            "actual_end": raw.get("actual_end"),
            "progress": prog,
            "next_action": raw.get("next_action") if isinstance(raw.get("next_action"), str) else None,
            "note": raw.get("note") if isinstance(raw.get("note"), str) else None,
            "actual_end_source": raw.get("actual_end_source") if isinstance(raw.get("actual_end_source"), str) else None,
            "is_estimated": 1 if raw.get("is_estimated") in (True, 1) else 0,
            "archived": 1 if raw.get("archived") in (True, 1) else 0,
            "order_no": _as_int(raw.get("order_no"), idx),
        }
        try:
            r = validate_stage(cand, modules=all_target_module_ids)
            data = {**cand, **r, "id": new_sid}
            data["order_no"] = cand["order_no"]
        except AppError as exc:
            data = cand
            add_issue("stage", old_id, _issue_field(exc), exc.message, "preserved_legacy_value")
        stage_inserts.append(data)
        stage_map[old_key] = new_sid if old_key is not None else new_sid
        if old_key is not None:
            stage_map[old_key] = new_sid
        target_stage_module[new_sid] = new_mid
        stage_module_of[new_sid] = new_mid

    # ---------------- Record ID allocation (global namespace) ----------------
    rec_id_map: dict[tuple[str, int], int] = {}
    ordered_recs: list[tuple[str, int, dict, Any, int]] = []
    used_rec_ids = set(cur_rec_ids)
    rec_counter = max(int(max_ids.get("record") or 0), max_src_rec, *used_rec_ids, *record_tomb, 0) + 1
    seen_old_rec: set[tuple[str, int]] = set()

    for kind in RECORD_KINDS:
        kind_rows = [(k, i, row) for (k, i, row) in src_records if k == kind]
        for _, idx, raw in kind_rows:
            old_id = raw.get("id")
            old_key = int(old_id) if ident(old_id) else None
            if raw.get("_invalid_row"):
                add_issue(kind, old_id, "$", "记录行结构无效", "excluded")
                continue
            if old_key is not None and (kind, old_key) in seen_old_rec:
                add_issue(kind, old_id, "id", "同类型记录 ID 重复，已剔除重复项", "excluded")
                continue
            if old_key is not None:
                seen_old_rec.add((kind, old_key))

            if mode in ("fresh", "replace") and old_key is not None and old_key not in used_rec_ids and old_key not in record_tomb:
                new_rid = old_key
                used_rec_ids.add(new_rid)
            else:
                while rec_counter in used_rec_ids or rec_counter in record_tomb:
                    rec_counter += 1
                new_rid = rec_counter
                used_rec_ids.add(new_rid)
                rec_counter += 1
            if old_key is not None:
                rec_id_map[(kind, old_key)] = new_rid
            ordered_recs.append((kind, idx, raw, old_id, new_rid))

    # Pre-build candidate references for RecordContext
    prelim: dict[int, dict] = {}
    for kind, idx, raw, old_id, new_rid in ordered_recs:
        mid = raw.get("module_id")
        mapped_mid = module_map.get(int(mid)) if type(mid) is int else None
        if mapped_mid is None and type(mid) is int and mid in all_target_module_ids and mid not in module_map and mode == "merge":
            mapped_mid = mid
        sid = raw.get("stage_id")
        mapped_sid = stage_map.get(int(sid)) if type(sid) is int else None
        if mapped_mid is None and mapped_sid is not None:
            mapped_mid = target_stage_module.get(mapped_sid)
        if mapped_mid is not None and mapped_mid not in all_target_module_ids:
            mapped_mid = None
        if mapped_sid is not None and mapped_sid not in target_stage_module:
            mapped_sid = None
        title = raw.get("title")
        if not isinstance(title, str):
            title = "" if title is None else str(title)
        title = clean_title(title)
        cand: dict[str, Any] = {
            "id": new_rid,
            "kind": kind,
            "title": title,
            "status": raw.get("status", "todo" if kind == "task" else "open"),
            "module_id": mapped_mid,
            "stage_id": mapped_sid,
            "owner": raw.get("owner") if isinstance(raw.get("owner"), str) else None,
            "order_no": _as_int(raw.get("order_no"), idx),
            "plan_start": raw.get("plan_start") if isinstance(raw.get("plan_start"), str) else None,
            "due_date": raw.get("due_date") if isinstance(raw.get("due_date"), str) else (raw.get("due_date") if raw.get("due_date") is None else str(raw.get("due_date"))),
            "actual_date": raw.get("actual_date") if isinstance(raw.get("actual_date"), str) else None,
            "created_at": raw.get("created_at") if isinstance(raw.get("created_at"), str) else None,
            "need_info": 1 if raw.get("need_info") in (True, 1) else 0,
            "progress": [],
        }
        if raw.get("source_progress") is not None:
            cand["source_progress"] = raw.get("source_progress")
        if kind == "task":
            cand.update(
                detail=raw.get("detail") if isinstance(raw.get("detail"), str) else ("" if raw.get("detail") is None else str(raw.get("detail"))),
                result=raw.get("result") if isinstance(raw.get("result"), str) else ("" if raw.get("result") is None else str(raw.get("result"))),
                risk_desc=raw.get("risk_desc"), risk_action=raw.get("risk_action"),
                risk_owner=raw.get("risk_owner"), risk_due=raw.get("risk_due"),
            )
        elif kind == "risk":
            desc = raw.get("desc") if raw.get("desc") is not None else raw.get("description")
            cand.update(
                desc=desc if isinstance(desc, str) else ("" if desc is None else str(desc)),
                action=raw.get("action") if isinstance(raw.get("action"), str) else ("" if raw.get("action") is None else str(raw.get("action"))),
                note=raw.get("note") if isinstance(raw.get("note"), str) else ("" if raw.get("note") is None else str(raw.get("note"))),
                due=raw.get("due") if isinstance(raw.get("due"), str) else None,
                resolved_at=raw.get("resolved_at") if isinstance(raw.get("resolved_at"), str) else None,
            )
            tid = raw.get("task_id")
            mapped_tid = rec_id_map.get(("task", int(tid))) if type(tid) is int else None
            if tid is not None and mapped_tid is None:
                cand["task_id"] = None
            elif mapped_tid is not None:
                cand["task_id"] = mapped_tid
        else:
            atype = raw.get("agenda_type") or raw.get("type")
            cand.update(
                agenda_type=atype,
                detail=raw.get("detail") if isinstance(raw.get("detail"), str) else ("" if raw.get("detail") is None else str(raw.get("detail"))),
                conclusion=raw.get("conclusion") if isinstance(raw.get("conclusion"), str) else ("" if raw.get("conclusion") is None else str(raw.get("conclusion"))),
                done_date=raw.get("done_date") if isinstance(raw.get("done_date"), str) else None,
                completion_task_pending=1 if raw.get("completion_task_pending") in (True, 1) else 0,
            )
            tids, t_missing = [], 0
            for x in raw.get("task_ids") or []:
                nx = rec_id_map.get(("task", int(x))) if type(x) is int else None
                if nx is None:
                    t_missing += 1
                elif nx not in tids:
                    tids.append(nx)
            rids, r_missing = [], 0
            for x in raw.get("risk_ids") or []:
                nx = rec_id_map.get(("risk", int(x))) if type(x) is int else None
                if nx is None:
                    r_missing += 1
                elif nx not in rids:
                    rids.append(nx)
            cand["task_ids"] = tids
            cand["risk_ids"] = rids
            if t_missing or r_missing:
                add_issue(kind, old_id, "task_ids", f"关联中有 {t_missing} 个任务与 {r_missing} 个风险未导入，已剔除这些关联引用", "adjusted_reference")
            ctid = raw.get("completion_task_id")
            mapped_ctid = rec_id_map.get(("task", int(ctid))) if type(ctid) is int else None
            if type(ctid) is int and ctid is not None and mapped_ctid is None:
                cand["completion_task_id"] = None
                cand["completion_task_pending"] = 1
            else:
                cand["completion_task_id"] = mapped_ctid

        # Non-nullable column for dates that failed type checks
        if cand.get("actual_date") is None and raw.get("actual_date") is not None:
            cand["actual_date"] = None
        prelim[new_rid] = cand

    def build_rctx(records_list: list[dict], stage_mod_map: dict[int, int]) -> RecordContext:
        modules_map = {mid: {"id": mid} for mid in all_target_module_ids}
        stages_map = {sid: {"id": sid, "module_id": smid} for sid, smid in stage_mod_map.items()}
        tmap = {r["id"]: r for r in records_list if r["kind"] == "task"}
        rmap = {r["id"]: r for r in records_list if r["kind"] == "risk"}
        amap = {r["id"]: r for r in records_list if r["kind"] == "agenda"}
        return RecordContext(
            modules=modules_map, stages=stages_map, tasks=tmap, risks=rmap, agendas=amap, links=[]
        )

    # Attach sanitized progress directly so link progress_id validation uses inserted ids.
    for kind, idx, raw, old_id, new_rid in ordered_recs:
        cand = prelim.get(new_rid)
        if cand is None:
            continue
        prog_list, prog_issues = _sanitize_progress(raw.get("progress"), kind, old_id)
        cand["progress"] = prog_list
        for f, reason in prog_issues:
            add_issue(kind, old_id, f"progress.{f}", reason, "preserved_legacy_value")
        for pf in ("due_date", "plan_start", "actual_date"):
            val = raw.get(pf)
            if val is not None and not isinstance(val, str):
                cand[pf] = None
        if cand.get("source_progress") is not None and isinstance(cand["source_progress"], dict):
            sp = dict(cand["source_progress"])
            rec_ep = sp.get("record")
            if isinstance(rec_ep, str) and ":" in rec_ep:
                rk, _, rv = rec_ep.partition(":")
                if rk in RECORD_KINDS and rv.isdigit():
                    target = rec_id_map.get((rk, int(rv)))
                    if target is not None:
                        sp["record"] = f"{rk}:{target}"
            cand["source_progress"] = sp

    all_stage_mod = {**target_stage_module, **{sid: smid for sid, smid in stage_module_of.items()}}
    rctx = build_rctx(list(prelim.values()), all_stage_mod)
    biz_date = str(current.get("business_date") or _now()[:10])

    record_inserts: list[dict] = []
    for kind, idx, raw, old_id, new_rid in ordered_recs:
        cand = prelim.get(new_rid)
        if cand is None:
            continue
        if type(raw.get("stage_id")) is int and cand.get("stage_id") is None and old_id is not None:
            add_issue(kind, old_id, "stage_id", "原所属阶段未导入或不存在，stage_id 已置空", "adjusted_reference")
        if kind == "risk" and type(raw.get("task_id")) is int and cand.get("task_id") is None:
            add_issue(kind, old_id, "task_id", "原归属任务未导入或不存在，task_id 关联已移除", "adjusted_reference")

        try:
            r = validate_record(kind, cand, prev=None, ctx=rctx, business_date=biz_date)
            data = _prepare_insert_dict(kind, r, cand, new_rid)
        except AppError as exc:
            if cand.get("status") not in RECORD_STATUSES[kind]:
                add_issue(kind, old_id, "status", f"未知状态 {cand.get('status')!r}，已剔除该记录", "excluded")
                continue
            if kind == "agenda" and cand.get("agenda_type") not in AGENDA_TYPES:
                add_issue(kind, old_id, "agenda_type", f"未知事项类型 {cand.get('agenda_type')!r}，已剔除该记录", "excluded")
                continue
            data = _prepare_insert_dict(kind, cand, cand, new_rid)
            add_issue(kind, old_id, _issue_field(exc), exc.message, "preserved_legacy_value")
        record_inserts.append({"id": new_rid, "kind": kind, "data": data, "old_id": old_id})

    # ---------------- Links ----------------
    record_inserts.sort(key=lambda x: (RECORD_KINDS.index(x["kind"]), x["id"]))
    link_ctx_records = [
        {**r["data"], "id": r["id"], "kind": r["kind"], "progress": r["data"].get("progress") or []}
        for r in record_inserts
    ]
    link_rctx = build_rctx(link_ctx_records, all_stage_mod)
    target_rec_kind = {r["id"]: r["kind"] for r in record_inserts}

    seen_links: list[dict] = [
        {
            "src_kind": k, "src_id": s, "dst_kind": dk, "dst_id": d,
            "type": t, "progress_id": p,
        }
        for (k, s, dk, d, t, p) in (current.get("record_links") or [])
    ]
    link_plan: list[dict] = []
    for idx, e in enumerate(normalized.get("record_links") or []):
        if not isinstance(e, dict):
            add_issue("record_link", idx, "$", "关系行不是对象，已跳过", "skipped_link")
            continue
        try:
            if all(k in e for k in ("src_kind", "src_id", "dst_kind", "dst_id")):
                osk, osi, odk, odi = e["src_kind"], e["src_id"], e["dst_kind"], e["dst_id"]
            else:
                fstr, tstr = e.get("from"), e.get("to")
                if not (isinstance(fstr, str) and ":" in fstr and isinstance(tstr, str) and ":" in tstr):
                    raise ValueError("缺少 from/to 端点")
                osk, osv = fstr.split(":", 1)
                odk, odv = tstr.split(":", 1)
                osi, odi = int(osv), int(odv)
            osi, odi = int(osi), int(odi)
        except (ValueError, TypeError):
            add_issue("record_link", idx, "endpoint", "关系端点格式无效，已跳过", "skipped_link")
            continue

        sk, si = osk, rec_id_map.get((osk, osi)) if osk in RECORD_KINDS else None
        dk, di = odk, rec_id_map.get((odk, odi)) if odk in RECORD_KINDS else None
        if si is None or di is None or target_rec_kind.get(si) != sk or target_rec_kind.get(di) != dk:
            add_issue("record_link", idx, "endpoint", f"关系端点引用未导入记录（{osk}:{osi} → {odk}:{odi}），已跳过该边", "skipped_link")
            continue
        pid = e.get("progress_id", e.get("progressId"))
        if pid == "":
            pid = None
        candidate = {"src_kind": sk, "src_id": si, "dst_kind": dk, "dst_id": di, "type": e.get("type"), "progress_id": pid}
        try:
            norm_link = validate_link(candidate, ctx=link_rctx, existing_links=seen_links)
        except AppError as exc:
            add_issue("record_link", idx, _issue_field(exc), exc.message, "skipped_link")
            continue
        link_plan.append(norm_link)
        seen_links.append(norm_link)

    # ---------------- Requirements ----------------
    req_id_map: dict[str, str] = {}
    req_items_plan: list[dict] = []
    used_req_ids = {str(x) for x in (current.get("requirement_ids") or set())}
    target_modules_for_req = all_target_module_ids

    for idx, raw in enumerate(normalized.get("requirement_pool", {}).get("items") or []):
        if not isinstance(raw, dict):
            add_issue("requirement", idx, "$", "需求行不是对象，已剔除", "excluded")
            continue
        old_id = raw.get("id")
        old_id_str = str(old_id) if old_id is not None else str(idx)
        if not req_valid_id(old_id):
            add_issue("requirement", old_id_str, "id", "需求编号须为 1–64 位字母数字或 _-", "excluded")
            continue
        new_req_id = str(old_id)
        if mode != "fresh" and new_req_id in used_req_ids or new_req_id in used_req_ids:
            suffix = 1
            base = str(old_id)[:50]
            while f"{base}-m{suffix}" in used_req_ids:
                suffix += 1
            new_req_id = f"{base}-m{suffix}"
            add_issue("requirement", old_id_str, "id", f"需求编号冲突，已映射为 {new_req_id}", "remapped_id")
        used_req_ids.add(new_req_id)
        req_id_map[str(old_id)] = new_req_id

        old_mid = raw.get("module_id")
        new_mid = module_map.get(int(old_mid)) if type(old_mid) is int else None
        if new_mid is None and type(old_mid) is int and old_mid in target_modules_for_req and old_mid not in module_map:
            new_mid = old_mid if mode == "merge" else None
        if new_mid is None or new_mid not in target_modules_for_req:
            add_issue("requirement", old_id_str, "module_id", "需求所属模块不存在或未导入，已剔除该需求", "excluded")
            req_id_map.pop(str(old_id), None)
            used_req_ids.discard(new_req_id)
            continue

        raw_prog = raw.get("progress") if isinstance(raw.get("progress"), list) else []
        prog, p_issues = _sanitize_req_progress(raw_prog, raw.get("proposed_at"), raw.get("description"), idx)
        for f, reason in p_issues:
            add_issue("requirement", old_id_str, f"progress.{f}", reason, "preserved_legacy_value")

        cand = {
            "id": new_req_id,
            "module_id": new_mid,
            "title": clean_title(raw.get("title") if isinstance(raw.get("title"), str) else ("" if raw.get("title") is None else str(raw.get("title")))),
            "requester": raw.get("requester") if isinstance(raw.get("requester"), str) else ("" if raw.get("requester") is None else str(raw.get("requester"))),
            "proposed_at": raw.get("proposed_at") if isinstance(raw.get("proposed_at"), str) else "",
            "description": raw.get("description") if isinstance(raw.get("description"), str) else ("" if raw.get("description") is None else str(raw.get("description"))),
            "status": raw.get("status"),
            "version": raw.get("version") if isinstance(raw.get("version"), str) else ("" if raw.get("version") is None else str(raw.get("version"))),
            "reason": raw.get("reason") if isinstance(raw.get("reason"), str) else ("" if raw.get("reason") is None else str(raw.get("reason"))),
            "progress": prog,
        }
        try:
            clean = validate_item({k: v for k, v in cand.items() if k in REQ_FIELDS}, create=False, module_ids=target_modules_for_req)
            item_data = clean
        except AppError as exc:
            if cand["status"] not in REQ_STATUSES:
                add_issue("requirement", old_id_str, "status", f"需求状态无效 {cand['status']!r}，已剔除该需求", "excluded")
                used_req_ids.discard(new_req_id)
                req_id_map.pop(str(old_id), None)
                continue
            item_data = {k: v for k, v in cand.items() if k in REQ_FIELDS}
            add_issue("requirement", old_id_str, _issue_field(exc), exc.message, "preserved_legacy_value")
        req_items_plan.append(item_data)

    surviving_req_ids = {it["id"] for it in req_items_plan}
    existing_req_links = {(str(a), str(b), str(t)) for (a, b, t) in (current.get("requirement_links") or [])}
    req_link_plan: list[dict] = []
    seen_req_triples = set(existing_req_links)
    for idx, le in enumerate(normalized.get("requirement_pool", {}).get("links") or []):
        if not isinstance(le, dict):
            add_issue("requirement_link", idx, "$", "需求关系不是对象，已跳过", "skipped_link")
            continue
        old_a, old_b, rtype = le.get("from"), le.get("to"), le.get("type")
        a, b = req_id_map.get(str(old_a)), req_id_map.get(str(old_b))
        if a not in surviving_req_ids or b not in surviving_req_ids or a == b or rtype not in REQ_LINK_TYPES:
            add_issue("requirement_link", f"{old_a}->{old_b}", "link", "需求关系端点无效、类型无效或自关联，已跳过", "skipped_link")
            continue
        triple = (a, b, rtype)
        if triple in seen_req_triples:
            add_issue("requirement_link", f"{old_a}->{old_b}", "link", "需求关系重复，已去重", "skipped_link")
            continue
        req_link_plan.append({"from": a, "to": b, "type": rtype})
        seen_req_triples.add(triple)

    req_link_plan = _filter_req_cycles(req_link_plan, existing_req_links, add_issue)

    applied_preview = {
        "modules": len(module_inserts),
        "stages": len(stage_inserts),
        "tasks": sum(1 for r in record_inserts if r["kind"] == "task"),
        "risks": sum(1 for r in record_inserts if r["kind"] == "risk"),
        "agendas": sum(1 for r in record_inserts if r["kind"] == "agenda"),
        "links": len(link_plan),
        "requirements": len(req_items_plan),
    }
    reused = {"modules": sum(1 for m in module_meta.values() if m.get("reused")), "stages": 0}
    for s in stage_conflicts:
        if s.get("existing_id") is not None:
            reused["stages"] += 1

    id_map_str = {}
    for (kind, old_id), new_id in rec_id_map.items():
        id_map_str[f"{kind}:{old_id}"] = new_id
    for old_mid, new_mid in module_map.items():
        id_map_str[f"module:{old_mid}"] = new_mid
    for old_sid, new_sid in stage_map.items():
        id_map_str[f"stage:{old_sid}"] = new_sid
    for old_rid, new_rid in req_id_map.items():
        id_map_str[f"requirement:{old_rid}"] = new_rid

    return {
        "mode": mode,
        "project": normalized.get("project") or {},
        "module_inserts": module_inserts,
        "stage_inserts": stage_inserts,
        "record_inserts": record_inserts,
        "link_plan": link_plan,
        "req_items": req_items_plan,
        "req_links": req_link_plan,
        "module_map": module_map,
        "stage_map": stage_map,
        "rec_id_map": rec_id_map,
        "req_id_map": req_id_map,
        "id_map": id_map_str,
        "issues": issues,
        "conflicts": module_conflicts + stage_conflicts,
        "applied_preview": applied_preview,
        "reused": reused,
        "source_sequences": sequences,
        "all_target_module_ids": all_target_module_ids,
        "all_stage_mod": all_stage_mod,
    }


def _sanitize_progress(raw_prog: Any, kind: str, old_id: Any) -> tuple[list[dict], list[tuple[str, str]]]:
    issues: list[tuple[str, str]] = []
    out: list[dict] = []
    seen: set[str] = set()
    if raw_prog is None:
        return out, issues
    if not isinstance(raw_prog, list):
        return out, [("progress", "进展字段不是数组，已置空")]
    for i, p in enumerate(raw_prog):
        if not isinstance(p, dict):
            issues.append((f"{i}.body", "进展项不是对象，已跳过该无效项正文缺失"))
            continue
        pid = p.get("id")
        if not isinstance(pid, str) or not (1 <= len(pid) <= 160):
            pid = f"legacy-p{i}"
            while pid in seen:
                pid = f"{pid}-x"
            issues.append((f"{i}.id", "进展 ID 无效或超长，已替换为内部编号"))
        elif pid in seen:
            base = pid[:150]
            k = 1
            pid2 = f"{base}-{k}"
            while pid2 in seen:
                k += 1
                pid2 = f"{base}-{k}"
            pid = pid2[:160]
            issues.append((f"{i}.id", "进展 ID 重复，已分配唯一编号"))
        seen.add(pid)
        date_val = p.get("date", p.get("entry_date"))
        from app.domain_common import valid_date

        if not valid_date(date_val, allow_empty=False):
            # Keep original string if non-empty (no fabrication); empty string satisfies NOT NULL.
            keep_date = date_val if isinstance(date_val, str) else ""
            issues.append((f"{i}.date", f"历史进展日期缺失或格式非法（原值 {date_val!r}），已按原值/空串保留不编造日期"))
            date_val = keep_date
        body = p.get("body")
        if not isinstance(body, str):
            body = "" if body is None else str(body)
            issues.append((f"{i}.body", "进展正文非字符串，已转为文本保留"))
        elif not body.strip():
            issues.append((f"{i}.body", "历史进展正文为空，按原值保留"))
        item: dict[str, Any] = {"id": pid, "date": date_val, "body": body}
        seq = p.get("created_seq")
        if type(seq) is int:
            item["created_seq"] = seq
        out.append(item)
    return out, issues


def _sanitize_req_progress(raw_prog: list, proposed_at: Any, description: Any, idx: int) -> tuple[list[dict], list[tuple[str, str]]]:
    from app.domain_common import valid_date

    issues: list[tuple[str, str]] = []
    out: list[dict] = []
    seen: set[str] = set()
    proposed_day = proposed_at[:10] if isinstance(proposed_at, str) and len(proposed_at) >= 10 and valid_date(proposed_at[:10], allow_empty=False) else datetime.now(UTC).date().isoformat()
    for i, p in enumerate(raw_prog or []):
        if not isinstance(p, dict):
            continue
        pid = p.get("id")
        if not req_valid_id(pid) or pid in seen:
            pid = f"p{i}" if i > 0 else "initial"
            k = 1
            base = pid
            while pid in seen or (i == 0 and pid != "initial") or (i > 0 and pid == "initial"):
                k += 1
                pid = f"{base}_{k}"[:64]
            issues.append((f"{i}.id", "需求进展编号不合规或重复，已调整编号"))
        seen.add(pid)
        dval = p.get("date")
        if not valid_date(dval, allow_empty=False):
            dval = dval if isinstance(dval, str) else ""
            issues.append((f"{i}.date", f"需求进展日期无效（原值 {p.get('date')!r}），按原值保留未编造"))
        body = p.get("body") if isinstance(p.get("body"), str) else ""
        out.append({"id": pid, "date": dval, "body": body})

    if not out:
        out = [{"id": "initial", "date": proposed_day, "body": str(description or "")}]
        issues.append(("0", "需求缺少初始进展，已按需求提出日期与描述生成 initial 进展"))
    elif out[0]["id"] != "initial":
        for other in out[1:]:
            if other["id"] == "initial":
                other["id"] = "initial_prev"[:64]
                issues.append(("0.id", "首条进展编号必须为 initial，已调整冲突编号"))
        out[0]["id"] = "initial"
        issues.append(("0.id", "首条进展编号已归一为 initial"))
    # Ensure requirement_progress entry_date NOT NULL for all items (already str).
    for o in out:
        if o["date"] is None:
            o["date"] = ""
        if o["body"] is None:
            o["body"] = ""
    return out, issues


def _prepare_insert_dict(kind: str, src: dict, cand: dict, new_id: int) -> dict:
    d = dict(src)
    d["id"] = new_id
    d["kind"] = kind
    d["title"] = d.get("title") if isinstance(d.get("title"), str) else str(cand.get("title") or "")
    d["order_no"] = _as_int(d.get("order_no"), 0)
    d["need_info"] = 1 if d.get("need_info") in (True, 1) else 0
    if kind == "task":
        for f in ("detail", "result"):
            if d.get(f) is not None and not isinstance(d.get(f), str):
                d[f] = str(d[f])
    elif kind == "risk":
        if "desc" not in d or d["desc"] is None:
            d["desc"] = d.get("description") or ""
        for f in ("desc", "action", "note"):
            if d.get(f) is not None and not isinstance(d.get(f), str):
                d[f] = str(d[f])
    else:
        if not isinstance(d.get("agenda_type"), str):
            d["agenda_type"] = cand.get("agenda_type")
        for f in ("detail", "conclusion"):
            if d.get(f) is not None and not isinstance(d.get(f), str):
                d[f] = str(d[f])
        d["completion_task_pending"] = 1 if d.get("completion_task_pending") in (True, 1) else 0
    # Progress entries inserted by insert_aggregate need date NOT NULL.
    fixed_prog = []
    for i, p in enumerate(d.get("progress") or []):
        e = dict(p)
        if e.get("date") is None:
            e["date"] = ""
        if e.get("body") is None:
            e["body"] = ""
        fixed_prog.append(e)
    d["progress"] = fixed_prog
    return d


def _filter_req_cycles(new_edges: list[dict], existing_links: set[tuple[str, str, str]], add_issue) -> list[dict]:
    from collections import defaultdict, deque

    adj: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for a, b, t in existing_links:
        adj[t][a].add(b)

    def creates_cycle(t: str, a: str, b: str) -> bool:
        if a == b:
            return True
        # Search from b to a in existing graph of type t plus this edge a->b.
        queue = deque([b])
        visited = {b}
        while queue:
            cur = queue.popleft()
            if cur == a:
                return True
            for nxt in adj[t].get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        return False

    kept: list[dict] = []
    for e in new_edges:
        a, b, t = e["from"], e["to"], e["type"]
        if creates_cycle(t, a, b):
            add_issue("requirement_link", f"{a}->{b}", "type", "添加该关系会形成同类型循环，已跳过", "skipped_link")
            continue
        adj[t][a].add(b)
        kept.append(e)
    return kept


def load_current_state(conn) -> dict[str, Any]:
    modules = [
        {"id": int(r[0]), "name": r[1], "code": r[2]}
        for r in conn.execute("SELECT id, name, code FROM modules WHERE kind = 'formal'").fetchall()
    ]
    stages = [
        {"id": int(r[0]), "module_id": int(r[1]), "name": r[2]}
        for r in conn.execute("SELECT id, module_id, name FROM stages").fetchall()
    ]
    record_ids = {int(r[0]) for r in conn.execute("SELECT id FROM records").fetchall()}
    req_ids = {str(r[0]) for r in conn.execute("SELECT id FROM requirements").fetchall()}
    tombs = {(str(r[0]), int(r[1])) for r in conn.execute("SELECT kind, entity_id FROM tombstones").fetchall()}
    max_ids = {}
    for pool, table in (("module", "modules"), ("stage", "stages"), ("record", "records")):
        row = conn.execute("SELECT COALESCE(MAX(next_id) - 1, 0) FROM id_alloc WHERE kind = ?", (pool,)).fetchone()
        tbl_max = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0]
        max_ids[pool] = max(int(row[0] or 0), int(tbl_max or 0))
    business_date = None
    b_row = conn.execute("SELECT business_date FROM workspace_meta WHERE id=1").fetchone()
    if b_row and b_row[0]:
        business_date = str(b_row[0])
    return {
        "modules": modules,
        "stages": stages,
        "record_ids": record_ids,
        "requirement_ids": req_ids,
        "requirement_links": [
            (str(r[0]), str(r[1]), str(r[2]))
            for r in conn.execute("SELECT src_id, dst_id, type FROM requirement_links").fetchall()
        ],
        "record_links": [
            (str(r[0]), int(r[1]), str(r[2]), int(r[3]), str(r[4]), r[5])
            for r in conn.execute("SELECT src_kind, src_id, dst_kind, dst_id, type, progress_id FROM record_links").fetchall()
        ],
        "tombstones": tombs,
        "max_ids": max_ids,
        "business_date": business_date,
    }


def current_with_replace_tombstones(current: dict[str, Any]) -> dict[str, Any]:
    tombs = set(current.get("tombstones") or set())
    for m in current.get("modules") or []:
        tombs.add(("module", int(m["id"])))
    for s in current.get("stages") or []:
        tombs.add(("stage", int(s["id"])))
    for rid in current.get("record_ids") or ():
        tombs.add(("record", int(rid)))
    return {**current, "tombstones": tombs}


def replace_clear_business(uow, current_records_meta: list[tuple[str, int, str]]) -> None:
    conn = uow.conn
    now = _now()
    for kind, uid, label in current_records_meta:
        if kind in RECORD_KINDS:
            conn.execute(
                "INSERT OR IGNORE INTO tombstones (kind, entity_id, deleted_at, label) VALUES (?, ?, ?, ?)",
                (kind, uid, now, label or ""),
            )
    for m in conn.execute("SELECT id, name FROM modules WHERE kind = 'formal'").fetchall():
        conn.execute(
            "INSERT OR IGNORE INTO tombstones (kind, entity_id, deleted_at, label) VALUES ('module', ?, ?, ?)",
            (int(m[0]), now, str(m[1] or "")),
        )
    for s in conn.execute("SELECT id, name FROM stages").fetchall():
        conn.execute(
            "INSERT OR IGNORE INTO tombstones (kind, entity_id, deleted_at, label) VALUES ('stage', ?, ?, ?)",
            (int(s[0]), now, str(s[1] or "")),
        )

    conn.execute("PRAGMA defer_foreign_keys = ON")
    for table in (
        "requirement_links", "requirement_progress", "requirements", "record_links",
        "agenda_task_links", "agenda_risk_links", "progress_entries",
        "task_details", "risk_details", "agenda_details", "records",
        "stages", "modules", "record_fts",
    ):
        conn.execute(f"DELETE FROM {table}")
    uow.touch()


def apply_plan_to_uow(uow, plan: dict[str, Any], *, current_meta: list[tuple[str, int, str]] | None = None) -> dict[str, Any]:
    """Write a precomputed plan inside an open UnitOfWork transaction."""
    mode = plan["mode"]
    if mode == "replace":
        replace_clear_business(uow, current_meta or [])

    now = _now()
    conn = uow.conn

    if plan["module_inserts"] or plan["record_inserts"]:
        uow.execute("PRAGMA defer_foreign_keys = ON")

    for m in plan["module_inserts"]:
        ws_repo.insert_module(uow, m, now)
    for s in plan["stage_inserts"]:
        ws_repo.insert_stage(uow, s, now)
    for r in plan["record_inserts"]:
        insert_aggregate(conn, r["id"], r["kind"], r["data"], now)

    link_count = 0
    for lk in plan["link_plan"]:
        cur = conn.execute(
            "INSERT OR IGNORE INTO record_links "
            "(src_kind, src_id, dst_kind, dst_id, type, progress_id, progress_key, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lk["src_kind"], lk["src_id"], lk["dst_kind"], lk["dst_id"],
                lk["type"], lk["progress_id"], lk.get("progress_key") or (lk["progress_id"] or ""), now,
            ),
        )
        link_count += max(0, cur.rowcount)

    req_inserted = 0
    for item in plan["req_items"]:
        existing = conn.execute("SELECT 1 FROM requirements WHERE id = ?", (item["id"],)).fetchone()
        if existing:
            continue
        req_repo.insert_requirement(uow, item, now)
        req_repo.replace_progress(uow, item["id"], item.get("progress") or [])
        req_inserted += 1
    for le in plan["req_links"]:
        conn.execute(
            "INSERT OR IGNORE INTO requirement_links (src_id, dst_id, type) VALUES (?, ?, ?)",
            (le["from"], le["to"], le["type"]),
        )

    # Update project metadata when provided (keep singleton id=1).
    proj = plan.get("project") or {}
    if isinstance(proj.get("name"), str) and proj["name"].strip():
        uow.execute(
            "UPDATE projects SET name = ?, description = COALESCE(?, description), "
            "start_date = COALESCE(?, start_date), end_date = COALESCE(?, end_date) WHERE id = 1",
            (proj["name"], proj.get("description") if isinstance(proj.get("description"), str) else None,
             proj.get("start_date") if isinstance(proj.get("start_date"), str) else None,
             proj.get("end_date") if isinstance(proj.get("end_date"), str) else None),
        )

    # Maintain id_alloc monotonicity and sequences high-water mark (never reuse retired IDs).
    seq = plan.get("source_sequences") or {}
    seq_mod = int(seq.get("module") or 1)
    seq_stage = int(seq.get("stage") or 1)
    seq_rec = max(int(seq.get("task") or 1), int(seq.get("risk") or 1), int(seq.get("agenda") or 1))
    for pool, tbl, floor in (("module", "modules", seq_mod), ("stage", "stages", seq_stage), ("record", "records", seq_rec)):
        max_id = int(conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {tbl}").fetchone()[0] or 0)
        uow.execute(
            "INSERT INTO id_alloc (kind, next_id) VALUES (?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET next_id = MAX(next_id, excluded.next_id)",
            (pool, max(max_id + 1, floor)),
        )
    uow.execute(
        "UPDATE id_alloc SET next_id = MAX(next_id, (SELECT next_id FROM id_alloc WHERE kind='record')) "
        "WHERE kind IN ('task', 'risk', 'agenda')"
    )
    uow.touch()
    applied = dict(plan["applied_preview"])
    applied["links"] = link_count
    applied["requirements"] = req_inserted
    uow.add_audit("import.apply", "workspace", 1, None, {"mode": mode, "applied": applied, "issues": len(plan["issues"])})
    uow.add_outbox("record.changed", {"action": "import", "mode": mode, "ids": []})
    return {
        "applied": applied,
        "reused": plan["reused"],
        "id_map": plan["id_map"] if plan.get("include_full_id_map", True) else _id_map_summary(plan["id_map"]),
        "issues": plan["issues"],
        "conflicts": plan["conflicts"],
    }


def _id_map_summary(id_map: dict[str, int]) -> dict[str, Any]:
    return {"total": len(id_map), "remapped": sum(1 for k, v in id_map.items() if k.rsplit(":", 1)[-1].isdigit() and int(k.rsplit(":", 1)[1]) != v)}


def insert_stakeholders(uow, rows: list[dict]) -> int:
    if not rows:
        return 0
    n = 0
    for r in rows:
        if not isinstance(r, dict) or not nonempty(r.get("name")):
            continue
        uow.conn.execute(
            "INSERT INTO stakeholders (name, role, email, note, enabled) VALUES (?, ?, ?, ?, ?)",
            (r["name"], str(r.get("role") or ""), str(r.get("email") or ""), str(r.get("note") or ""), 1 if r.get("enabled", 1) else 0),
        )
        n += 1
    return n


def export_project_meta(normalized: dict) -> dict:
    p = normalized.get("project") or {}
    return {
        "name": p.get("name"), "description": p.get("description"),
        "start_date": p.get("start_date"), "end_date": p.get("end_date"),
    }


def project_extra_clean(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)

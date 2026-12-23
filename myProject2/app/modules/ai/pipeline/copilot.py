"""Copilot: read-only tool loop, ActionPlan dry-run/apply and compensating undo."""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.ai.command_bus import (
    execute_command,
    normalize_command,
    snapshot_entity,
)
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.pipeline.precheck import enforce_action_kind
from app.modules.ai.prompts.copilot_chat import PROMPT_VERSION as CHAT_PROMPT_VERSION
from app.modules.ai.prompts.copilot_chat import SCHEMA as CHAT_SCHEMA
from app.modules.ai.prompts.copilot_chat import SYSTEM_PROMPT as CHAT_SYSTEM
from app.modules.ai.prompts.copilot_plan import ACTION_KINDS
from app.modules.ai.prompts.copilot_plan import PROMPT_VERSION as PLAN_PROMPT_VERSION
from app.modules.ai.prompts.copilot_plan import SCHEMA as PLAN_SCHEMA
from app.modules.ai.prompts.copilot_plan import SYSTEM_PROMPT as PLAN_SYSTEM
from app.modules.ai.tools import execute_tool
from app.modules.records.application.handlers import (
    delete_records,
    update_record,
)
from app.modules.workspace.application.handlers import update_module, update_stage
from app.modules.workspace.queries import list_modules, list_stages
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork
from app.platform.security.idempotency import hash_request_body, lookup
from app.platform.security.concurrency import verify_if_match

MAX_TOOL_ROUNDS = 5
PLAN_TTL_SECONDS = 1800
_REF_RE = re.compile(r"\[ref:([^\]\s]+)\]")

_PLAN_CACHE: dict[tuple[str, str], dict] = {}
_PLAN_LOCK = threading.Lock()


def _db_key(db_path: str | Path) -> str:
    return str(Path(db_path).resolve())


def save_cached_plan(db_path: str | Path, plan_id: str, public_plan: dict, snapshots: dict) -> None:
    now = time.time()
    with _PLAN_LOCK:
        stale = [k for k, v in _PLAN_CACHE.items() if now - v["created"] > PLAN_TTL_SECONDS]
        for k in stale:
            _PLAN_CACHE.pop(k, None)
        while len(_PLAN_CACHE) >= 256:
            oldest = next(iter(_PLAN_CACHE))
            _PLAN_CACHE.pop(oldest, None)
        _PLAN_CACHE[(_db_key(db_path), plan_id)] = {
            "created": now,
            "plan": json.loads(json.dumps(public_plan, ensure_ascii=False)),
            "snapshots": snapshots,
        }


def get_cached_plan(db_path: str | Path, plan_id: str) -> dict | None:
    with _PLAN_LOCK:
        entry = _PLAN_CACHE.get((_db_key(db_path), plan_id))
        if entry is None:
            return None
        if time.time() - entry["created"] > PLAN_TTL_SECONDS:
            _PLAN_CACHE.pop((_db_key(db_path), plan_id), None)
            return None
        return entry


def clear_plan_cache() -> None:
    with _PLAN_LOCK:
        _PLAN_CACHE.clear()


def _trim_tool_history_entry(entry: dict) -> dict:
    raw = json.dumps(entry, ensure_ascii=False)
    if len(raw) <= 5000:
        return entry
    compact = dict(entry)
    res = dict(entry.get("result") or {})
    if isinstance(res.get("items"), list):
        res["items"] = res["items"][:12]
    compact["result"] = res
    return compact


def _fallback_answer_from_tools(tool_history: list[dict]) -> str:
    titles: list[str] = []
    for entry in tool_history[-6:]:
        res = entry.get("result") or {}
        for it in (res.get("items") or [])[:8]:
            if not isinstance(it, dict):
                continue
            label = it.get("title") or it.get("name")
            ref = it.get("ref")
            if label and ref:
                titles.append(f"- {label} [ref:{ref}]")
    if titles:
        return "根据本地只读工具检索结果：\n" + "\n".join(titles[:12])
    return "本地工具未检索到匹配的记录，请补充关键词或检查筛选条件。"


def run_copilot_chat(
    db_path: str | Path,
    gateway: AiGateway,
    message: str,
    *,
    history: list | None = None,
    allow_external: bool = False,
    max_rounds: int = MAX_TOOL_ROUNDS,
) -> Iterator[dict[str, Any]]:
    history_compact = []
    for h in (history or [])[-6:]:
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            history_compact.append({"role": h["role"], "content": h["content"][:500]})

    valid_refs: set[str] = set()
    tool_history: list[dict] = []
    tool_events_count = 0
    tool_rounds = 0
    final_text: str | None = None
    hit_limit = False
    max_rounds = max(1, min(MAX_TOOL_ROUNDS, int(max_rounds)))

    for round_no in range(1, max_rounds + 1):
        payload = {
            "message": message,
            "history": history_compact,
            "tool_history": [_trim_tool_history_entry(e) for e in tool_history[-10:]],
            "round": round_no,
            "max_rounds": max_rounds,
        }
        req = LlmRequest(
            purpose="copilot_chat",
            prompt_version=CHAT_PROMPT_VERSION,
            system_prompt=CHAT_SYSTEM,
            user_payload=payload,
            response_schema=CHAT_SCHEMA,
            max_tokens=2048,
            timeout_s=60.0,
            allow_external=allow_external,
        )
        try:
            res = gateway.complete_structured(req)
        except AppError as exc:
            yield {"event": "error", "data": {"code": exc.code, "message": exc.message}}
            yield {"event": "done", "data": {"ok": False, "error": exc.code, "message": exc.message, "text": "", "refs": [], "hallucinated_refs": []}}
            return
        except Exception as exc:
            yield {"event": "error", "data": {"code": "ai_provider_error", "message": f"AI 调用异常：{type(exc).__name__}"}}
            yield {"event": "done", "data": {"ok": False, "error": "ai_provider_error", "text": "", "refs": [], "hallucinated_refs": []}}
            return

        data = res.data if isinstance(res.data, dict) else {}
        tool_calls = data.get("tool_calls")
        if isinstance(tool_calls, dict):
            tool_calls = [tool_calls]
        if not tool_calls and data.get("tool") and isinstance(data.get("tool"), str):
            tool_calls = [{"tool": data.get("tool"), "args": data.get("args") or {}}]

        if isinstance(tool_calls, list) and tool_calls:
            calls = [c for c in tool_calls if isinstance(c, dict)][:4]
            tool_rounds += 1
            if tool_rounds > max_rounds:
                hit_limit = True
                break
            for call in calls:
                tname = str(call.get("tool") or "")
                targs = call.get("args") if isinstance(call.get("args"), dict) else {}
                with engine.connection(db_path, readonly=True) as conn:
                    tresult = execute_tool(conn, tname, targs)
                for r in tresult.get("refs") or []:
                    if isinstance(r, str):
                        valid_refs.add(r)
                entry = {"round": round_no, "tool": tname, "args": targs, "result": tresult}
                tool_history.append(entry)
                tool_events_count += 1
                yield {
                    "event": "tool",
                    "data": {
                        "tool": tname,
                        "args": targs,
                        "status": "done",
                        "ok": "error" not in tresult,
                        "count": int(tresult.get("count") or len(tresult.get("items") or [])),
                        "summary": (tresult.get("error") or f"返回 {tresult.get('count', 0)} 条结果"),
                        "refs": list(tresult.get("refs") or []),
                    },
                }
            if round_no == max_rounds:
                hit_limit = True
                break
            continue

        final = data.get("final", data.get("text"))
        final_text = str(final) if isinstance(final, str) and final.strip() else None
        break

    if not final_text:
        final_text = _fallback_answer_from_tools(tool_history)
    if hit_limit or tool_rounds >= max_rounds and tool_history:
        note = f"（已基于前 {tool_rounds} 步检索结果回答）"
        if note not in final_text:
            final_text = final_text.rstrip() + "\n\n" + note

    hallucinated_refs: list[str] = []
    used_refs: list[str] = []
    for m in list(_REF_RE.finditer(final_text)):
        ref = m.group(1)
        if ref in valid_refs:
            if ref not in used_refs:
                used_refs.append(ref)
        else:
            final_text = re.sub(r"\[ref:" + re.escape(ref) + r"\]", "", final_text)
            if ref not in hallucinated_refs:
                hallucinated_refs.append(ref)

    chunks = [final_text[i : i + 32] for i in range(0, len(final_text), 32)] or [""]
    for piece in chunks:
        yield {"event": "delta", "data": {"text": piece}}

    yield {"event": "refs", "data": {"refs": used_refs, "hallucinated_refs": hallucinated_refs}}
    yield {
        "event": "done",
        "data": {
            "ok": True,
            "text": final_text,
            "refs": used_refs,
            "hallucinated_refs": hallucinated_refs,
            "tool_rounds": tool_rounds,
            "tool_events": tool_events_count,
        },
    }


def _compute_diff(before: dict | None, after: dict | None, cmd_data: dict) -> list[dict]:
    b = before or {}
    a = after or {}
    fields: list[str] = []
    for k in list(cmd_data.keys()) + (["id"] if before is None else []):
        if k not in fields:
            fields.append(k)
    out = []
    for f in fields:
        bv = b.get(f)
        av = a.get(f)
        if before is None or bv != av or f in cmd_data:
            out.append({"field": f, "before": bv, "after": av})
    return out


def _make_uow_on_conn(conn) -> UnitOfWork:
    return UnitOfWork(conn, source="ai_copilot")


def dry_run_plan(db_path: str | Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Execute each item with real command handlers inside BEGIN IMMEDIATE + SAVEPOINTs, then ROLLBACK all."""
    results: list[dict[str, Any]] = []
    conn = engine.connect(db_path)
    aliases: dict[str, int] = {}
    try:
        conn.execute("BEGIN IMMEDIATE")
        uow = _make_uow_on_conn(conn)
        for idx, item in enumerate(items):
            item = item if isinstance(item, dict) else {}
            pid = str(item.get("plan_item_id") or f"P{idx + 1}")
            action_kind = str(item.get("action_kind") or "content_edit")
            raw_cmd = item.get("command") if isinstance(item.get("command"), dict) else {}
            try:
                norm_cmd = normalize_command(raw_cmd, item.get("target_ref"))
            except AppError as exc:
                results.append({
                    "plan_item_id": pid,
                    "precheck_status": "invalid",
                    "error_code": exc.code,
                    "error_message": exc.message,
                    "diff": [],
                    "action_kind": action_kind,
                    "change_kind": action_kind,
                })
                continue

            target_ref = item.get("target_ref")
            before_snap = None
            try:
                eid = norm_cmd.get("id")
                kind = norm_cmd.get("type")
                if eid is not None and kind:
                    before_snap = snapshot_entity(conn, kind, int(eid))
            except Exception:
                before_snap = None

            sp = f"sp_dry_{idx}"
            conn.execute(f"SAVEPOINT {sp}")
            try:
                out = execute_command(uow, norm_cmd, target_ref, aliases)
                diff = _compute_diff(out.get("before"), out.get("after"), norm_cmd.get("data") or {})
                new_kind, forced = enforce_action_kind(action_kind, out.get("before") or {}, diff)
                conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "plan_item_id": pid,
                    "precheck_status": "ready",
                    "error_message": None,
                    "error_code": None,
                    "diff": diff,
                    "action_kind": new_kind,
                    "change_kind": new_kind,
                    "forced_change_kind": forced,
                    "target_kind": out.get("entity_kind"),
                    "target_id": out.get("entity_id"),
                    "before_snapshot": out.get("before"),
                })
            except AppError as exc:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
                naive_diff = [
                    {"field": k, "before": (before_snap or {}).get(k), "after": v}
                    for k, v in (norm_cmd.get("data") or {}).items()
                ]
                is_conflict = exc.http_status in (409, 412) or exc.code in (
                    "revision_conflict", "unfinished_dependencies", "confirm_deletion", "id_conflict"
                )
                new_kind, forced = enforce_action_kind(action_kind, before_snap or {}, naive_diff)
                results.append({
                    "plan_item_id": pid,
                    "precheck_status": "conflict" if is_conflict else "invalid",
                    "error_code": exc.code,
                    "error_message": exc.message,
                    "diff": naive_diff,
                    "action_kind": new_kind,
                    "change_kind": new_kind,
                    "forced_change_kind": forced,
                    "before_snapshot": before_snap,
                })
            except Exception as exc:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "plan_item_id": pid,
                    "precheck_status": "invalid",
                    "error_code": "execution_error",
                    "error_message": f"{type(exc).__name__}: {str(exc)[:160]}",
                    "diff": [],
                    "action_kind": action_kind,
                    "change_kind": action_kind,
                    "before_snapshot": before_snap,
                })
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()
    return results


def generate_action_plan(
    ctx_or_db_path: Any,
    instruction: str,
    context: dict | None = None,
    *,
    gateway: AiGateway | None = None,
    allow_external: bool = False,
) -> dict[str, Any]:
    from app.modules.ai.gateway import get_ai_gateway

    db_path = Path(getattr(ctx_or_db_path, "db_path", ctx_or_db_path))
    if gateway is None and hasattr(ctx_or_db_path, "db_path"):
        gateway = get_ai_gateway(ctx_or_db_path)
    elif gateway is None:
        from app.modules.ai.gateway import AiGateway as _GW

        from app.platform.config import paths_for_db
        gateway = _GW(db_path, paths_for_db(db_path).config_dir)

    with engine.connection(db_path, readonly=True) as conn:
        modules = [{"id": m["id"], "name": m["name"]} for m in list_modules(conn, include_archived=False)][:30]
        stages = [
            {"id": s["id"], "module_id": s["module_id"], "name": s["name"], "stage_key": s["stage_key"]}
            for s in list_stages(conn, include_archived=False)[:40]
        ]
        base_rev = int(engine.current_revision(conn))
        rec_search = execute_tool(conn, "search_records", {"query": instruction[:12], "limit": 10})

    user_payload = {
        "instruction": instruction,
        "context": context or {},
        "modules": modules,
        "stages": stages,
        "matched_records": rec_search.get("items") or [],
    }
    req = LlmRequest(
        purpose="copilot_plan",
        prompt_version=PLAN_PROMPT_VERSION,
        system_prompt=PLAN_SYSTEM,
        user_payload=user_payload,
        response_schema=PLAN_SCHEMA,
        max_tokens=4096,
        timeout_s=60.0,
        allow_external=allow_external,
    )
    res = gateway.complete_structured(req)
    data = res.data if isinstance(res.data, dict) else {}
    raw_items = data.get("items") if isinstance(data.get("items"), list) else []

    normalized_items: list[dict] = []
    seen_pids: set[str] = set()
    for idx, raw in enumerate(raw_items[:50]):
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("plan_item_id") or f"P{idx + 1}")
        if pid in seen_pids:
            pid = f"{pid}_{idx + 1}"
        seen_pids.add(pid)
        ak = raw.get("action_kind")
        if ak not in ACTION_KINDS:
            ak = "content_edit"
        raw_cmd = raw.get("command") if isinstance(raw.get("command"), dict) else {}
        target_ref = raw.get("target_ref")
        try:
            ncmd = normalize_command(raw_cmd, target_ref)
            if not target_ref and ncmd.get("type") and ncmd.get("id") is not None:
                target_ref = f"{ncmd['type']}:{ncmd['id']}"
        except AppError:
            ncmd = raw_cmd
        normalized_items.append({
            "plan_item_id": pid,
            "description": str(raw.get("description") or raw_cmd.get("description") or "计划操作"),
            "action_kind": ak,
            "command": ncmd,
            "target_ref": target_ref,
            "depends_on": raw.get("depends_on") if isinstance(raw.get("depends_on"), list) else [],
        })

    dry_items = dry_run_plan(db_path, normalized_items)
    dry_by_pid = {d["plan_item_id"]: d for d in dry_items}
    public_items: list[dict] = []
    snapshots: dict[str, Any] = {}
    for it in normalized_items:
        d = dry_by_pid.get(it["plan_item_id"], {})
        pid = it["plan_item_id"]
        public_item = {
            "plan_item_id": pid,
            "description": it["description"],
            "action_kind": d.get("action_kind", it["action_kind"]),
            "change_kind": d.get("change_kind", d.get("action_kind", it["action_kind"])),
            "command": it["command"],
            "target_ref": it.get("target_ref"),
            "depends_on": it["depends_on"],
            "precheck_status": d.get("precheck_status", "invalid"),
            "error_message": d.get("error_message"),
            "error_code": d.get("error_code"),
            "diff": d.get("diff") or [],
        }
        if d.get("forced_change_kind"):
            public_item["forced_change_kind"] = True
            public_item["precheck_message"] = "polish_only 含数字/日期/专名变化，已改标为 business_change"
        public_items.append(public_item)
        snapshots[pid] = {
            "before": d.get("before_snapshot"),
            "command_data": (it["command"] or {}).get("data") or {},
        }

    plan_id = uuid.uuid4().hex
    public_plan = {
        "plan_id": plan_id,
        "summary": str(data.get("summary") or f"针对「{instruction[:30]}」的操作计划"),
        "items": public_items,
        "base_revision": base_rev,
        "created_at": datetime.now(UTC).isoformat(),
    }
    save_cached_plan(db_path, plan_id, public_plan, snapshots)
    return public_plan


def _overrides_for(overrides: dict | None, pid: str) -> dict:
    if not isinstance(overrides, dict) or not overrides:
        return {}
    if pid in overrides and isinstance(overrides[pid], dict):
        return overrides[pid]
    if all(isinstance(v, dict) for v in overrides.values()):
        return {}
    return overrides


def apply_action_plan(
    ctx: Any,
    plan_id: str,
    selected_item_ids: list[str],
    *,
    if_match: int,
    idempotency_key: str,
    overrides: dict | None = None,
) -> dict[str, Any]:
    entry = get_cached_plan(ctx.db_path, plan_id)
    if entry is None:
        raise AppError("not_found", "ActionPlan 不存在或已过 30 分钟有效期，请重新生成", 404)
    plan = entry["plan"]
    snapshots = entry["snapshots"]
    plan_items = {it["plan_item_id"]: it for it in plan["items"]}

    selected_set = set(selected_item_ids or [])
    unknown = [pid for pid in (selected_item_ids or []) if pid not in plan_items]
    if unknown:
        raise AppError("validation_error", f"selected_item_ids 包含不在计划中的项：{unknown}", 422)

    req_body = {
        "plan_id": plan_id,
        "selected_item_ids": list(selected_item_ids or []),
        "overrides": overrides or {},
    }
    req_hash = hash_request_body(req_body)
    results: list[dict[str, Any]] = []
    apply_batch_id = uuid.uuid4().hex

    with ctx.uow(source="ai_copilot") as uow:
        if idempotency_key:
            cached = lookup(uow.conn, idempotency_key, req_hash)
            if cached is not None:
                body, cached_rev = cached
                return {"_replayed": True, "body": body, "revision": int(cached_rev)}
        verify_if_match(if_match, int(engine.current_revision(uow.conn)))

        aliases: dict[str, int] = {}
        for idx, item in enumerate(plan["items"]):
            pid = item["plan_item_id"]
            if pid not in selected_set:
                continue
            cmd = json.loads(json.dumps(item["command"], ensure_ascii=False))
            ov = _overrides_for(overrides, pid)
            if ov:
                cmd.setdefault("data", {}).update(ov)
            cmd_data = cmd.get("data") or cmd.get("changes") or {}
            cmd["data"] = cmd_data

            # Stale field guard: don't blindly overwrite fields changed since plan generation
            snap_info = snapshots.get(pid) or {}
            plan_before = snap_info.get("before")
            op_name = cmd.get("op") or cmd.get("action")
            stale_fields: list[str] = []
            if op_name == "update" and plan_before is not None and cmd.get("id") is not None and cmd.get("type"):
                cur_snap = snapshot_entity(uow.conn, cmd["type"], int(cmd["id"]))
                if cur_snap is None:
                    stale_fields.append("id")
                else:
                    for f in cmd_data:
                        if f in plan_before and cur_snap.get(f) != plan_before.get(f):
                            stale_fields.append(f)

            sp = f"sp_apply_{idx}"
            if stale_fields:
                results.append({
                    "plan_item_id": pid,
                    "status": "skipped",
                    "error": f"计划生成后字段 {stale_fields} 已被修改，请重新核对后再应用",
                    "error_code": "revision_conflict",
                    "audit_ids": [],
                })
                continue

            uow.conn.execute(f"SAVEPOINT {sp}")
            try:
                out = execute_command(uow, cmd, item.get("target_ref"), aliases)
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                before_full = out.get("before")
                changed_fields = list(cmd_data.keys())
                results.append({
                    "plan_item_id": pid,
                    "status": "applied",
                    "entity_kind": out.get("entity_kind"),
                    "entity_id": out.get("entity_id"),
                    "id": out.get("entity_id"),
                    "command_type": (out.get("entity_kind") or "") + "." + str(op_name),
                    "_undo_entry": {
                        "entity_kind": out.get("entity_kind"),
                        "entity_id": out.get("entity_id"),
                        "op": op_name,
                        "before_part": {k: (before_full or {}).get(k) for k in changed_fields} if before_full is not None else None,
                        "fields": changed_fields,
                    },
                    "audit_ids": [],
                })
            except AppError as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                is_skip = exc.http_status in (409, 412) or exc.code in ("revision_conflict", "unfinished_dependencies", "confirm_deletion")
                results.append({
                    "plan_item_id": pid,
                    "status": "skipped" if is_skip else "failed",
                    "error": exc.message,
                    "error_code": exc.code,
                    "audit_ids": [],
                })
            except Exception as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                results.append({
                    "plan_item_id": pid,
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                    "error_code": "execution_error",
                    "audit_ids": [],
                })

        applied_any = any(r["status"] == "applied" for r in results)
        if applied_any:
            uow.touch()
        undo_entries_for_store = [r["_undo_entry"] for r in results if r["status"] == "applied"]
        data_body = {
            "apply_batch_id": apply_batch_id,
            "plan_id": plan_id,
            "results": results,
            "applied_count": sum(1 for r in results if r["status"] == "applied"),
            "failed_count": sum(1 for r in results if r["status"] == "failed"),
            "skipped_count": sum(1 for r in results if r["status"] == "skipped"),
            "unselected_count": max(0, len(plan["items"]) - len(selected_set)),
        }
        envelope = {"data": data_body}
        if idempotency_key:
            # Strip private keys from cached body copy after mapping
            clean_results = [{k: v for k, v in r.items() if not k.startswith("_")} for r in results]
            clean_body = {"data": {**data_body, "results": clean_results}}
            uow.save_idempotency(idempotency_key, req_hash, clean_body)

    rev = int(uow.revision)
    with engine.connection(ctx.db_path) as conn:
        audit_rows = conn.execute(
            "SELECT id, entity_kind, entity_id FROM audit_log WHERE workspace_revision = ? AND source = 'ai_copilot' ORDER BY id",
            (rev,),
        ).fetchall()

    batch_audit_ids = [int(r[0]) for r in audit_rows]
    for r in results:
        if r["status"] == "applied":
            r["audit_ids"] = [
                int(ar[0]) for ar in audit_rows
                if str(ar[1]) == str(r.get("entity_kind")) and str(ar[2]) == str(r.get("entity_id"))
            ]
        r.pop("_undo_entry", None)
    data_body["audit_ids"] = batch_audit_ids

    now = datetime.now(UTC).isoformat()
    batch_record = {
        "apply_batch_id": apply_batch_id,
        "plan_id": plan_id,
        "workspace_revision": rev,
        "created_at": now,
        "items": undo_entries_for_store,
        "results": results,
    }
    conn = engine.connect(ctx.db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO ai_cache "
            "(cache_key, kind, prompt_version, model, response_json, prompt_tokens, completion_tokens, created_at) "
            "VALUES (?, 'copilot_apply', 'v1', 'local', ?, 0, 0, ?)",
            (f"copilot_apply:{apply_batch_id}", json.dumps(batch_record, ensure_ascii=False), now),
        )
        conn.commit()
    finally:
        conn.close()

    if idempotency_key:
        # Also persist final response containing audit_ids into idempotency store (update response_json)
        final_envelope = {"data": data_body, "revision": rev}
        conn = engine.connect(ctx.db_path)
        try:
            conn.execute(
                "UPDATE idempotency_keys SET response_json = ? WHERE key = ?",
                (json.dumps(final_envelope, ensure_ascii=False, sort_keys=True), idempotency_key),
            )
            conn.commit()
        finally:
            conn.close()

    return {"data": data_body, "revision": rev, "_replayed": False}


def undo_action_apply(
    ctx: Any,
    *,
    apply_batch_id: str | None = None,
    audit_ids: list[int] | None = None,
) -> dict[str, Any]:
    entries: list[dict] = []
    if apply_batch_id:
        with engine.connection(ctx.db_path, readonly=True) as conn:
            row = conn.execute(
                "SELECT response_json FROM ai_cache WHERE cache_key = ? AND kind = 'copilot_apply'",
                (f"copilot_apply:{apply_batch_id}",),
            ).fetchone()
        if row is None:
            raise AppError("not_found", "未找到该次 AI 应用的快照，无法撤销", 404)
        rec = json.loads(row[0])
        entries = list(rec.get("items") or [])
        if audit_ids:
            entries = entries  # batch already contains its own items
    elif audit_ids:
        marks = ",".join("?" for _ in audit_ids)
        with engine.connection(ctx.db_path, readonly=True) as conn:
            rows = conn.execute(
                f"SELECT id, entity_kind, entity_id, command_type, before_json, after_json FROM audit_log "
                f"WHERE id IN ({marks}) ORDER BY id DESC",
                [int(i) for i in audit_ids],
            ).fetchall()
        for r in rows:
            before_obj = json.loads(r[4]) if r[4] else None
            kind = str(r[1])
            eid_str = str(r[2])
            eid: Any = int(eid_str) if eid_str.isdigit() else eid_str
            entries.append({
                "entity_kind": kind,
                "entity_id": eid,
                "op": "create" if str(r[3]).endswith("create") and not r[4] else "update",
                "before_part": before_obj if isinstance(before_obj, dict) else None,
                "fields": list(before_obj.keys()) if isinstance(before_obj, dict) else [],
            })
        # When audit_ids passed from a batch, also prefer full before_part from cached batch items
        with engine.connection(ctx.db_path, readonly=True) as conn:
            brows = conn.execute(
                "SELECT response_json FROM ai_cache WHERE kind = 'copilot_apply' ORDER BY created_at DESC LIMIT 20"
            ).fetchall()
        wanted_ids = {int(i) for i in audit_ids}
        matched: list[dict] = []
        seen_ent: set[tuple] = set()
        for brow in brows:
            brec = json.loads(brow[0])
            for br in (brec.get("results") or []):
                if wanted_ids & set(br.get("audit_ids") or []):
                    for it in (brec.get("items") or []):
                        key = (it.get("entity_kind"), str(it.get("entity_id")))
                        if key not in seen_ent:
                            seen_ent.add(key)
                            matched.append(it)
        if matched:
            entries = matched

    if not entries:
        raise AppError("validation_error", "请提供有效的 apply_batch_id 或 audit_ids", 422)

    undo_results: list[dict] = []
    with ctx.uow(source="ai_copilot") as uow:
        for idx, entry in enumerate(reversed(entries)):
            kind = entry.get("entity_kind")
            eid = entry.get("entity_id")
            sp = f"sp_undo_{idx}"
            uow.conn.execute(f"SAVEPOINT {sp}")
            try:
                before_part = entry.get("before_part")
                if before_part is None or entry.get("op") == "create":
                    if kind in ("task", "risk", "agenda"):
                        delete_records(uow, [(str(kind), int(eid))], None)
                        uow.add_audit("ai_copilot.undo", kind, eid, {"deleted_compensation": True}, None)
                        uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                        undo_results.append({"entity_kind": kind, "entity_id": eid, "status": "undone", "action": "compensate_delete"})
                    else:
                        raise AppError("invalid_state_transition", "该对象类型的创建撤销需人工确认删除", 422)
                    continue

                restore = {
                    k: v for k, v in before_part.items()
                    if k not in ("id", "created_at", "revision", "completion_task_pending")
                }
                if kind in ("task", "risk", "agenda"):
                    update_record(uow, str(kind), int(eid), restore, acknowledgements=entry.get("acknowledgements"))
                elif kind == "module":
                    update_module(uow, int(eid), restore)
                elif kind == "stage":
                    update_stage(uow, int(eid), restore)
                else:
                    raise AppError("validation_error", f"不支持撤销的实体类型：{kind}", 422)
                uow.add_audit("ai_copilot.undo", kind, eid, restore, None)
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                undo_results.append({"entity_kind": kind, "entity_id": eid, "status": "undone", "restored_fields": list(restore.keys())})
            except AppError as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                undo_results.append({"entity_kind": kind, "entity_id": eid, "status": "failed", "error": exc.message, "error_code": exc.code})
            except Exception as exc:
                uow.conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                uow.conn.execute(f"RELEASE SAVEPOINT {sp}")
                undo_results.append({"entity_kind": kind, "entity_id": eid, "status": "failed", "error": str(exc)[:160]})

    return {
        "results": undo_results,
        "undone_count": sum(1 for r in undo_results if r["status"] == "undone"),
    }

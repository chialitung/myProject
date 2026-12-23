"""Unified atomic batch command endpoint (/api/v2/commands)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.api.deps import get_context, if_match_dependency
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.records.application.handlers import (
    create_link,
    create_record,
    delete_link,
    delete_records,
    reorder_records,
    update_record,
)
from app.modules.requirements.application.service import save_requirement
from app.modules.workspace.application.handlers import (
    create_module,
    create_stage,
    delete_modules,
    delete_stages,
    reorder_entities,
    update_module,
    update_stage,
)
from app.platform.db.engine import current_revision
from app.platform.security.concurrency import verify_if_match
from app.platform.security.idempotency import hash_request_body, lookup

router = APIRouter()
RECORD_KINDS = ("task", "risk", "agenda")


def _resolve(value: Any, aliases: dict[str, tuple[str, int]]) -> Any:
    if isinstance(value, str):
        if value.startswith("$"):
            if value not in aliases:
                raise field_error("temp_id", f"临时 ID 未先创建：{value}")
            return aliases[value][1]
        if ":" in value and "$" in value:
            head, _, tail = value.partition(":")
            if tail.startswith("$"):
                return f"{head}:{_resolve(tail, aliases)}"
        return value
    if isinstance(value, list):
        return [_resolve(v, aliases) for v in value]
    if isinstance(value, dict):
        return {k: _resolve(v, aliases) for k, v in value.items() if k != "temp_id"}
    return value


def _record_id(op: dict, aliases: dict[str, tuple[str, int]]) -> int:
    raw = op.get("id", (op.get("data") or {}).get("id"))
    val = _resolve(raw, aliases)
    if type(val) is not int or val <= 0:
        raise field_error("id", "ID 无效", http_status=400)
    return val


def _merge_acks(top: list, local: list | None) -> list:
    merged: dict[tuple, dict] = {}
    for item in [*(top or []), *(local or [])]:
        if not isinstance(item, dict):
            raise field_error("acknowledgements", "确认项须为对象")
        key = (item.get("type"), item.get("id"))
        merged[key] = item
    return list(merged.values())


@router.post("/api/v2/commands")
def run_commands(
    request: Request,
    payload: dict[str, Any],
    if_match: int = Depends(if_match_dependency),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AppContext = Depends(get_context),
):
    ops = payload.get("ops") if isinstance(payload, dict) else None
    if not isinstance(ops, list) or not ops or len(ops) > 20000:
        raise field_error("ops", "ops 须为 1–20000 条非空命令数组")
    top_acks = payload.get("acknowledgements") or []
    if not isinstance(top_acks, list):
        raise field_error("acknowledgements", "acknowledgements 须为数组")
    source = payload.get("source") if isinstance(payload.get("source"), str) else "ui"
    req_hash = hash_request_body(payload)

    aliases: dict[str, tuple[str, int]] = {}
    results: list[Any] = []

    with ctx.uow(source=source) as uow:
        if idempotency_key:
            cached = lookup(uow.conn, idempotency_key, req_hash)
            if cached is not None:
                body, cached_rev = cached
                return JSONResponse(content=body, headers={"ETag": f'"rev-{cached_rev}"'})
        verify_if_match(if_match, current_revision(uow.conn))

        if any((o or {}).get("op") == "save_requirement" for o in ops) and len(ops) != 1:
            raise AppError("invalid_command", "save_requirement 须单独提交", 422)

        for index, op in enumerate(ops):
            if not isinstance(op, dict):
                raise field_error(f"ops[{index}]", "命令须为对象", http_status=400)
            act = op.get("op") or op.get("action")
            kind = op.get("type")
            raw_data = op.get("data") if isinstance(op.get("data"), dict) else (
                op.get("changes") if isinstance(op.get("changes"), dict) else {}
            )
            acks = _merge_acks(top_acks, op.get("acknowledgements"))

            if act == "save_requirement":
                item = _resolve(op.get("item") or raw_data.get("item") or {}, aliases)
                links = _resolve(op.get("links") if "links" in op else raw_data.get("links", []), aliases)
                create = op.get("create") if "create" in op else raw_data.get("create")
                if type(create) is not bool:
                    raise field_error("create", "create 须为布尔值")
                saved = save_requirement(uow, item, links, create)
                results.append({"type": "requirement", "item": saved})
                continue

            if act == "create":
                resolved_data = _resolve(raw_data, aliases)
                if kind in RECORD_KINDS:
                    created = create_record(uow, kind, resolved_data, acks or None)
                elif kind == "module":
                    created = create_module(uow, resolved_data)
                elif kind == "stage":
                    created = create_stage(uow, resolved_data)
                else:
                    raise field_error("type", f"未知创建对象类型：{kind}")
                temp_id = op.get("temp_id") or raw_data.get("temp_id")
                if temp_id is not None:
                    if not isinstance(temp_id, str) or not temp_id.startswith("$") or temp_id in aliases:
                        raise field_error("temp_id", "临时 ID 须唯一且以 $ 开头")
                    aliases[temp_id] = (kind, int(created["id"]))
                results.append({"type": kind, "action": act, "item": created})
            elif act == "update":
                uid = _record_id(op, aliases)
                resolved_changes = _resolve(raw_data, aliases)
                if kind in RECORD_KINDS:
                    out = update_record(
                        uow, kind, uid, resolved_changes,
                        progress_add=_resolve(op.get("progress_add"), aliases),
                        progress_update=_resolve(op.get("progress_update"), aliases),
                        acknowledgements=acks or None,
                    )
                elif kind == "module":
                    out = update_module(uow, uid, resolved_changes)
                elif kind == "stage":
                    out = update_stage(uow, uid, resolved_changes)
                else:
                    raise field_error("type", f"未知更新对象类型：{kind}")
                results.append({"type": kind, "action": act, "result": out})
            elif act == "delete":
                uid = _record_id(op, aliases)
                if kind in RECORD_KINDS:
                    out = delete_records(uow, [(kind, uid)], acks or None)
                elif kind == "module":
                    out = delete_modules(uow, [uid], acks or None)
                elif kind == "stage":
                    out = delete_stages(uow, [uid], acks or None)
                else:
                    raise field_error("type", f"未知删除对象类型：{kind}")
                results.append({"type": kind, "action": act, "result": out})
            elif act in ("link", "unlink"):
                link_data = _resolve({**raw_data, **{k: v for k, v in op.items() if k in ("from", "to", "type", "progress_id")}}, aliases)
                if act == "link":
                    results.append({"action": "link", "item": create_link(uow, link_data)})
                else:
                    delete_link(uow, link_data)
                    results.append({"action": "unlink", "ok": True})
            elif act == "reorder":
                ids = [int(_resolve(v, aliases)) for v in (raw_data.get("ids") or op.get("ids") or [])]
                parent_id = raw_data.get("parent_id", op.get("parent_id"))
                parent_id = _resolve(parent_id, aliases) if parent_id is not None else None
                if kind == "task":
                    reorder_records(uow, "task", ids, parent_id)
                elif kind in ("module", "stage"):
                    reorder_entities(uow, kind, ids, parent_id)
                else:
                    raise field_error("type", f"不支持重排类型：{kind}")
                results.append({"action": "reorder", "type": kind, "ok": True})
            else:
                raise field_error(f"ops[{index}].op", f"未知命令操作：{act}")

        envelope: dict[str, Any] = {
            "data": {"results": results, "aliases": {k: v[1] for k, v in aliases.items()}},
        }
        if idempotency_key:
            uow.save_idempotency(idempotency_key, req_hash, envelope)

    body = {"data": envelope["data"], "revision": uow.revision}
    if idempotency_key:
        body = envelope
    return JSONResponse(content=body, headers={"ETag": f'"rev-{uow.revision}"'})

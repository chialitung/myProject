"""Command execution bridge over domain command handlers (used inside UnitOfWork or SAVEPOINT)."""

from __future__ import annotations

from typing import Any

from app.errors import AppError
from app.modules.records.application.handlers import (
    create_imported_record,
    create_link,
    create_record,
    delete_link,
    delete_records,
    update_record,
)
from app.modules.records.queries import get_record_detail
from app.modules.requirements.queries import get_requirement
from app.modules.workspace.application.handlers import (
    create_module,
    create_stage,
    delete_modules,
    delete_stages,
    update_module,
    update_stage,
)
from app.modules.workspace.queries import get_module, get_stage

RECORD_KINDS = ("task", "risk", "agenda")

_FRIENDLY_OPS = {
    "create_record": "create",
    "update_record": "update",
    "delete_record": "delete",
    "create_task": "create",
    "update_task": "update",
    "create_risk": "create",
    "update_risk": "update",
    "create_agenda": "create",
    "update_agenda": "update",
    "create_link": "link",
    "delete_link": "unlink",
    "update_module": "update",
    "update_stage": "update",
}


def parse_ref(ref: str | None) -> tuple[str, Any] | None:
    if not isinstance(ref, str) or ":" not in ref:
        return None
    head, tail = ref.split(":", 1)
    head = head.strip().lower()
    tail = tail.strip()
    if head in RECORD_KINDS and tail.isdigit():
        return head, int(tail)
    if head == "module" and tail.isdigit():
        return "module", int(tail)
    if head == "stage" and tail.isdigit():
        return "stage", int(tail)
    if head == "requirement" and tail:
        return "requirement", tail
    return None


def resolve_aliases(value: Any, aliases: dict[str, int] | None) -> Any:
    if not aliases:
        return value
    if isinstance(value, str):
        if value.startswith("$"):
            if value not in aliases:
                raise AppError("invalid_reference", f"临时 ID 未先创建：{value}", 422)
            return aliases[value]
        if ":" in value:
            head, _, tail = value.partition(":")
            if tail.startswith("$"):
                if tail not in aliases:
                    raise AppError("invalid_reference", f"临时 ID 未先创建：{tail}", 422)
                return f"{head}:{aliases[tail]}"
        return value
    if isinstance(value, list):
        return [resolve_aliases(v, aliases) for v in value]
    if isinstance(value, dict):
        return {k: resolve_aliases(v, aliases) for k, v in value.items() if k != "temp_id"}
    return value


def normalize_command(command: dict[str, Any], target_ref: str | None = None) -> dict[str, Any]:
    if not isinstance(command, dict):
        raise AppError("validation_error", "command 须为对象", 422)
    op = command.get("op") or command.get("action") or command.get("command") or command.get("type")
    kind = command.get("type")
    cmd_name = str(op or "")
    if cmd_name in _FRIENDLY_OPS:
        mapped_op = _FRIENDLY_OPS[cmd_name]
        if cmd_name.startswith(("create_", "update_", "delete_")) and kind not in ("module", "stage"):
            inferred = cmd_name.split("_", 1)[1]
            if inferred in RECORD_KINDS:
                kind = inferred
        op = mapped_op
    elif cmd_name in ("create", "update", "delete", "link", "unlink", "reorder"):
        op = cmd_name
    elif command.get("args") and isinstance(command.get("args"), dict) and isinstance(op, str):
        merged = dict(command["args"])
        merged.update({k: v for k, v in command.items() if k not in ("args",)})
        return normalize_command(merged, target_ref)
    else:
        # Maybe command shape is {"kind": ..., "changes": ...} with action omitted
        if kind in RECORD_KINDS and ("changes" in command or "data" in command) and "id" in command:
            op = "update"
        elif kind in RECORD_KINDS and ("data" in command or "title" in command):
            op = "create"
        else:
            raise AppError("validation_error", f"未知命令操作：{op}", 422)

    ref_parsed = parse_ref(target_ref or command.get("target_ref"))
    if kind is None and ref_parsed is not None:
        kind = ref_parsed[0]
    uid = command.get("id", command.get("target_id"))
    if uid is None and ref_parsed is not None:
        uid = ref_parsed[1]
    data = command.get("changes")
    if data is None:
        data = command.get("data")
    if data is None:
        data = command.get("fields", command.get("patch", {}))
    out = dict(command)
    out.update({"op": op, "type": kind, "id": uid, "data": dict(data or {})})
    return out


def snapshot_entity(conn, kind: str, entity_id: Any) -> dict | None:
    if kind in RECORD_KINDS:
        return get_record_detail(conn, kind, int(entity_id))
    if kind == "module":
        return get_module(conn, int(entity_id))
    if kind == "stage":
        return get_stage(conn, int(entity_id))
    if kind == "requirement":
        return get_requirement(conn, str(entity_id))
    return None


def execute_command(
    uow,
    command: dict[str, Any],
    target_ref: str | None = None,
    aliases: dict[str, int] | None = None,
) -> dict[str, Any]:
    cmd = normalize_command(resolve_aliases(command, aliases), target_ref)
    op = cmd["op"]
    kind = cmd["type"]
    conn = uow.conn

    if op == "link":
        data = {k: v for k, v in cmd["data"].items() if v is not None}
        for k in ("from", "to", "src_kind", "src_id", "dst_kind", "dst_id", "type", "progress_id"):
            if k in cmd and k not in data:
                data[k] = resolve_aliases(cmd[k], aliases)
        link_item = create_link(uow, data)
        return {"entity_kind": "record_link", "entity_id": link_item.get("id"), "before": None, "after": link_item}

    if op == "unlink":
        data = {k: v for k, v in {**cmd["data"], **{k: cmd.get(k) for k in ("id", "type", "from", "to") if cmd.get(k) is not None}}.items() if v is not None}
        before = dict(conn.execute("SELECT * FROM record_links WHERE id = ?", (int(data.get("id", 0)),)).fetchone() or {})
        delete_link(uow, data)
        return {"entity_kind": "record_link", "entity_id": data.get("id"), "before": before or None, "after": None}

    if kind not in (*RECORD_KINDS, "module", "stage"):
        raise AppError("validation_error", f"命令目标类型不支持：{kind}", 422)

    if op == "create":
        payload = {k: v for k, v in cmd["data"].items() if v is not None}
        acks = cmd.get("acknowledgements")
        if kind in RECORD_KINDS:
            created = create_record(uow, kind, payload, acks)
        elif kind == "module":
            created = create_module(uow, payload)
        else:
            created = create_stage(uow, payload)
        temp_id = cmd.get("temp_id") or cmd["data"].get("temp_id")
        if temp_id is not None and aliases is not None:
            aliases[str(temp_id)] = int(created["id"])
        return {
            "entity_kind": kind,
            "entity_id": created["id"],
            "before": None,
            "after": snapshot_entity(conn, kind, created["id"]),
        }

    raw_id = cmd.get("id")
    if isinstance(raw_id, str) and raw_id.startswith("$") and aliases and raw_id in aliases:
        raw_id = aliases[raw_id]
    uid = int(raw_id) if raw_id is not None else None
    if uid is None or uid <= 0:
        raise AppError("validation_error", "更新或删除命令缺少有效整数 id", 422)
    before = snapshot_entity(conn, kind, uid)
    acks = cmd.get("acknowledgements")
    data = {k: v for k, v in cmd["data"].items() if v is not None}

    if op == "update":
        if kind in RECORD_KINDS:
            out = update_record(
                uow, kind, uid, data,
                progress_add=cmd.get("progress_add"),
                progress_update=cmd.get("progress_update"),
                acknowledgements=acks,
            )
        elif kind == "module":
            update_module(uow, uid, data)
        else:
            update_stage(uow, uid, data)
        return {
            "entity_kind": kind,
            "entity_id": uid,
            "before": before,
            "after": snapshot_entity(conn, kind, uid),
        }

    if op == "delete":
        if kind in RECORD_KINDS:
            out = delete_records(uow, [(kind, uid)], acks)
        elif kind == "module":
            out = delete_modules(uow, [uid], acks)
        else:
            out = delete_stages(uow, [uid], acks)
        return {"entity_kind": kind, "entity_id": uid, "before": before, "after": None, "result": out}

    raise AppError("validation_error", f"不支持的命令操作：{op}", 422)

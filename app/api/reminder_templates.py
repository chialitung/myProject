"""Reminder preset and custom template library persisted as a sandbox JSON file."""

from __future__ import annotations

import json
import threading
import uuid

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.reminders.application.plans import validate_scope, validate_template
from app.modules.reminders.application.schedule import validate_schedule
from app.platform.config import paths_for_db
from app.platform.fs.atomic import atomic_write

router = APIRouter()

_LOCK = threading.RLock()
_MAX_BYTES = 256 * 1024

_PRESET_SPECS = (
    {
        "id": "preset-due-soon",
        "name": "近期到期提醒",
        "schedule": {"kind": "weekdays", "time": "09:00", "timezone": "Asia/Shanghai"},
        "scope": {"mode": "explicit", "emails": []},
        "template": {
            "subject": "【{{project}}】近期到期提醒 {{date}}（{{count}} 项）",
            "body": "项目：{{project}}\n日期：{{date}}\n近期需要关注的工作项（共 {{count}} 项）：\n{{items}}\n",
        },
        "is_preset": True,
    },
    {
        "id": "preset-overdue",
        "name": "逾期跟进",
        "schedule": {"kind": "daily", "time": "09:30", "timezone": "Asia/Shanghai"},
        "scope": {"mode": "explicit", "emails": [], "due": "overdue"},
        "template": {
            "subject": "【{{project}}】逾期事项跟进 {{date}}",
            "body": "{{project}} 截至 {{date}} 共有 {{count}} 项逾期未关闭事项：\n{{items}}\n请尽快跟进处理。",
        },
        "is_preset": True,
    },
    {
        "id": "preset-risk",
        "name": "风险跟踪",
        "schedule": {"kind": "custom", "days": [1, 3, 5], "time": "16:00", "timezone": "Asia/Shanghai"},
        "scope": {"mode": "explicit", "emails": [], "kinds": ["risk"]},
        "template": {
            "subject": "【{{project}}】风险跟踪 {{date}}（{{count}} 项）",
            "body": "项目：{{project}}\n日期：{{date}}\n当前开放风险 {{count}} 项：\n{{items}}",
        },
        "is_preset": True,
    },
)


def _preset_items() -> list[dict]:
    return [
        {
            "id": p["id"],
            "name": p["name"],
            "schedule": validate_schedule(p["schedule"]),
            "scope": validate_scope(p["scope"]),
            "template": validate_template(p["template"]),
            "is_preset": True,
        }
        for p in _PRESET_SPECS
    ]


def _store_path(ctx: AppContext):
    return paths_for_db(ctx.db_path).config_dir / "reminder_templates.json"


def _read_store(ctx: AppContext) -> dict:
    target = _store_path(ctx)
    try:
        if target.is_file() and not target.is_symlink() and target.stat().st_size <= _MAX_BYTES:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                items = [
                    {
                        "id": str(it["id"]),
                        "name": str(it["name"]),
                        "schedule": validate_schedule(it.get("schedule")),
                        "scope": validate_scope(it.get("scope") or {}),
                        "template": validate_template(it.get("template") or {}),
                        "is_preset": False,
                    }
                    for it in raw["items"]
                    if isinstance(it, dict) and it.get("id") and it.get("name")
                ]
                return {"items": items, "revision": max(1, int(raw.get("revision", 1)))}
    except (OSError, ValueError, AppError):
        pass
    return {"items": [], "revision": 1}


def _write_store(ctx: AppContext, store: dict) -> None:
    paths = paths_for_db(ctx.db_path)
    atomic_write(
        paths.config_dir / "reminder_templates.json",
        json.dumps(store, ensure_ascii=False, sort_keys=True, indent=2),
        root=paths.root,
        private=True,
        mode=0o600,
    )


def _json(data, rev: int, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        status_code=status_code,
        headers={"ETag": f'"rev-{rev}"'},
    )


def _validate_payload(body: dict, base: dict | None = None) -> dict:
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象")
    src = body
    name = src.get("name", (base or {}).get("name"))
    if not isinstance(name, str) or not name.strip():
        raise field_error("name", "模板名称不能为空")
    schedule_raw = src.get("schedule", (base or {}).get("schedule") or {"kind": "daily", "time": "09:00", "timezone": "Asia/Shanghai"})
    scope_raw = src.get("scope", (base or {}).get("scope") or {})
    tpl_raw = src.get("template", (base or {}).get("template") or {})
    return {
        "name": name.strip()[:200],
        "schedule": validate_schedule(schedule_raw),
        "scope": validate_scope(scope_raw),
        "template": validate_template(tpl_raw),
        "is_preset": False,
    }


@router.get("/api/v2/settings/reminder-templates")
def list_reminder_templates(ctx: AppContext = Depends(get_context)):
    with _LOCK:
        store = _read_store(ctx)
    items = [*_preset_items(), *store["items"]]
    rev = store["revision"]
    return _json({"items": items, "revision": rev}, rev)


@router.post("/api/v2/settings/reminder-templates", status_code=201)
def create_reminder_template(
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    fields = _validate_payload(body)
    with _LOCK:
        store = _read_store(ctx)
        item = {"id": uuid.uuid4().hex, **fields}
        store["items"].append(item)
        store["revision"] += 1
        _write_store(ctx, store)
    return _json(item, store["revision"], status_code=201)


@router.put("/api/v2/settings/reminder-templates/{tid}")
def update_reminder_template(
    tid: str,
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    presets = {p["id"]: p for p in _preset_items()}
    with _LOCK:
        store = _read_store(ctx)
        if tid in presets:
            if isinstance(body, dict) and body.get("clone") is True:
                preset = presets[tid]
                clone_body = {
                    **body,
                    "name": body.get("name") or f"{preset['name']} 副本",
                    "schedule": body.get("schedule", preset["schedule"]),
                    "scope": body.get("scope", preset["scope"]),
                    "template": body.get("template", preset["template"]),
                }
                fields = _validate_payload(clone_body)
                item = {"id": uuid.uuid4().hex, **fields}
                store["items"].append(item)
                store["revision"] += 1
                _write_store(ctx, store)
                return _json(item, store["revision"], status_code=201)
            raise AppError("preset_template_readonly", "预设模板不可直接修改，请另存为自定义模板", 409)
        target = next((it for it in store["items"] if it["id"] == tid), None)
        if target is None:
            raise AppError("not_found", "模板不存在", 404)
        fields = _validate_payload(body, base=target)
        target.update(fields)
        store["revision"] += 1
        _write_store(ctx, store)
        item = dict(target)
    return _json(item, store["revision"])


@router.post("/api/v2/settings/reminder-templates/{tid}/delete")
def delete_reminder_template(
    tid: str,
    ctx: AppContext = Depends(get_context),
):
    if tid in {p["id"] for p in _preset_items()}:
        raise AppError("preset_template_readonly", "预设模板不可删除", 409)
    with _LOCK:
        store = _read_store(ctx)
        before = len(store["items"])
        store["items"] = [it for it in store["items"] if it["id"] != tid]
        if len(store["items"]) == before:
            raise AppError("not_found", "模板不存在", 404)
        store["revision"] += 1
        _write_store(ctx, store)
        rev = store["revision"]
    return _json({"id": tid, "deleted": True}, rev)

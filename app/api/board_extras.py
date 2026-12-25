"""Board preferences and report context settings routes under /api/v2/settings."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.domain_common import field_error
from app.errors import AppError
from app.modules.reports.application.context_store import (
    BOARD_PREF_FILENAME,
    REPORT_CONTEXT_FILENAME,
    clean_report_context,
    read_json_config,
    store_lock,
    write_json_config,
)
from app.platform.autostart import get_autostart, set_autostart
from app.platform.db import engine
from app.platform.security.concurrency import parse_if_match

router = APIRouter()

WORK_SCOPES = ("all", "late", "week", "next")
AGENDA_ORDERS = ("new", "due")
DEFAULT_WORK_SCOPE = "all"
DEFAULT_AGENDA_ORDER = "new"
DEFAULT_REPORTER_ID: int | None = None
BOARD_TIMEZONE = "Asia/Shanghai"


def _int_revision(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _clean_board_prefs(stored: dict[str, Any] | None) -> dict[str, Any]:
    data = stored if isinstance(stored, dict) else {}
    work_scope = data.get("workScope")
    agenda_order = data.get("agendaOrder")
    reporter_id = data.get("reporter_stakeholder_id")
    valid_reporter = (
        reporter_id if isinstance(reporter_id, int) and not isinstance(reporter_id, bool) and reporter_id > 0 else None
    )
    out: dict[str, Any] = {
        "workScope": work_scope if work_scope in WORK_SCOPES else DEFAULT_WORK_SCOPE,
        "agendaOrder": agenda_order if agenda_order in AGENDA_ORDERS else DEFAULT_AGENDA_ORDER,
        "reporter_stakeholder_id": valid_reporter,
        "revision": _int_revision(data.get("revision")),
    }
    if isinstance(data.get("theme"), str):
        out["theme"] = data["theme"]
    return out


def _verify_revision(body: dict[str, Any], if_match: str | None, current: int) -> None:
    header_raw = (if_match or "").strip()
    if header_raw:
        expected = parse_if_match(header_raw)
    else:
        raw = body.get("revision")
        if raw is None or raw == "":
            return
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise field_error("revision", "revision 须为整数", code="field_error")
        expected = raw
    if expected != current:
        raise AppError("revision_conflict", "数据已被修改，请刷新后重试", 412, {"current_revision": current})


def _business_date(db_path) -> str:
    try:
        with engine.connection(db_path, readonly=True) as conn:
            row = conn.execute("SELECT business_date FROM workspace_meta WHERE id = 1").fetchone()
            if row and row[0]:
                return str(row[0])
    except Exception:
        pass
    return datetime.now(ZoneInfo(BOARD_TIMEZONE)).date().isoformat()


def _json_result(data: dict[str, Any]) -> JSONResponse:
    rev = int(data["revision"])
    return JSONResponse(content={"data": data, "revision": rev}, headers={"ETag": f'"rev-{rev}"'})


@router.get("/api/v2/settings/board-preferences")
def get_board_preferences(ctx: AppContext = Depends(get_context)):
    stored = read_json_config(ctx.db_path, BOARD_PREF_FILENAME)
    data = _clean_board_prefs(stored)
    data["business_date"] = _business_date(ctx.db_path)
    data["timezone"] = BOARD_TIMEZONE
    return _json_result(data)


@router.put("/api/v2/settings/board-preferences")
def put_board_preferences(
    body: dict[str, Any] = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象", code="field_error")
    if "workScope" in body and body["workScope"] not in WORK_SCOPES:
        raise field_error("workScope", "workScope 仅支持 all、late、week、next", code="field_error")
    if "agendaOrder" in body and body["agendaOrder"] not in AGENDA_ORDERS:
        raise field_error("agendaOrder", "agendaOrder 仅支持 new、due", code="field_error")
    if "reporter_stakeholder_id" in body:
        rid = body["reporter_stakeholder_id"]
        if rid is not None and (isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0):
            raise field_error("reporter_stakeholder_id", "reporter_stakeholder_id 须为正整数或 null", code="field_error")

    with store_lock:
        stored = read_json_config(ctx.db_path, BOARD_PREF_FILENAME)
        current = _clean_board_prefs(stored)
        _verify_revision(body, if_match, current["revision"])
        merged: dict[str, Any] = {
            "workScope": body["workScope"] if "workScope" in body else current["workScope"],
            "agendaOrder": body["agendaOrder"] if "agendaOrder" in body else current["agendaOrder"],
            "reporter_stakeholder_id": (
                body["reporter_stakeholder_id"] if "reporter_stakeholder_id" in body else current["reporter_stakeholder_id"]
            ),
            "revision": current["revision"] + 1,
        }
        theme = body.get("theme", current.get("theme"))
        if isinstance(theme, str):
            merged["theme"] = theme
        write_json_config(ctx.db_path, BOARD_PREF_FILENAME, merged)
    data = _clean_board_prefs(merged)
    data["business_date"] = _business_date(ctx.db_path)
    data["timezone"] = BOARD_TIMEZONE
    return _json_result(data)


@router.get("/api/v2/settings/report-context")
def get_report_context(ctx: AppContext = Depends(get_context)):
    with store_lock:
        stored = read_json_config(ctx.db_path, REPORT_CONTEXT_FILENAME) or {}
    data = clean_report_context(stored)
    data["revision"] = _int_revision(stored.get("revision"))
    updated_at = stored.get("updated_at")
    data["updated_at"] = updated_at if isinstance(updated_at, str) else ""
    return _json_result(data)


@router.put("/api/v2/settings/report-context")
def put_report_context(
    body: dict[str, Any] = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    if not isinstance(body, dict):
        raise field_error("body", "请求体须为 JSON 对象", code="field_error")
    for key in ("purpose", "scope", "focus"):
        if key in body:
            value = body[key]
            if not isinstance(value, str) or len(value) > 4000:
                raise field_error(key, f"{key} 须为不超过 4000 字的字符串", code="field_error")

    with store_lock:
        stored = read_json_config(ctx.db_path, REPORT_CONTEXT_FILENAME) or {}
        current_fields = clean_report_context(stored)
        current_rev = _int_revision(stored.get("revision"))
        _verify_revision(body, if_match, current_rev)
        merged_fields = {k: body[k] if k in body else current_fields[k] for k in ("purpose", "scope", "focus")}
        saved = {
            **merged_fields,
            "revision": current_rev + 1,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        write_json_config(ctx.db_path, REPORT_CONTEXT_FILENAME, saved)
    return _json_result(saved)


@router.get("/api/v2/settings/autostart")
def get_autostart_settings():
    return {"data": get_autostart()}


@router.put("/api/v2/settings/autostart")
def put_autostart_settings(body: Any = Body(...)):
    if not isinstance(body, dict) or set(body) != {"enabled"} or not isinstance(body["enabled"], bool):
        raise field_error("enabled", "仅支持传入布尔值 enabled", code="field_error")
    return {"data": set_autostart(body["enabled"])}

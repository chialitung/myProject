"""Report workspace and project-scoped FastAPI routes. No email side effects."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import provider
from .domain import build_facts, choose, fingerprint, narrative, permitted
from .ledger import Ledger, Publisher, fail
from .render import ROOT, TEMPLATE_VERSION, render
from .source import ProjectSource, project_directory

PREFIX = "/api/v1/projects/1/reports"
router = APIRouter()
Theme = Literal["default", "cranberry"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Preview(Body):
    selection_only: StrictBool = False
    source: Literal["sqlite", "project_json"] | None = None
    report_date: date | None = None
    marker_date: date | None = None
    snapshot_id: str | None = Field(None, max_length=48)
    selected_refs: list[str] | None = Field(None, max_length=11)


class Generate(Body):
    snapshot_id: str = Field(max_length=48)
    provider: Literal["local", "deepseek"] = "local"
    selected_refs: list[str] | None = Field(None, max_length=11)
    payload_hash: str = Field(max_length=64)
    approve_external: StrictBool = False
    allow_stale: StrictBool = False


class Item(Body):
    ref: str = Field(max_length=24)
    title: str = Field(min_length=1, max_length=60)
    detail: str = Field(max_length=90)


class Risk(Body):
    ref: str = Field(max_length=24)
    summary: str = Field(max_length=90)
    action: str = Field(max_length=90)


class Edit(Body):
    headline: str = Field(min_length=1, max_length=60)
    gantt_comment: str = Field(min_length=1, max_length=100)
    items: list[Item] = Field(max_length=9)
    risks: list[Risk] = Field(max_length=2)


class Approval(Body):
    confirm: StrictBool
    theme: Theme = "default"
    allow_stale: StrictBool = False


def _bind_sources(state, db_path, read_board):
    state.report_project = ProjectSource(project_directory())
    state.report_ledger = Ledger(db_path, read_board, state.report_project.checksum)
    project = state.report_project
    state.report_publisher = Publisher(project.report_dir, history_dir=project.dir)


def install(app: FastAPI, db_path, read_board):
    _bind_sources(app.state, db_path, read_board)
    app.include_router(router)


def store(request):
    state = request.app.state
    if not hasattr(state, "report_ledger"):
        _bind_sources(state, state.db_path, state.store.read)
    return state.report_ledger


def etag(row):
    return f'"report-{row["report_id"]}-{row["version"]}"'


def require_version(row, value):
    if not value:
        fail("需要 If-Match", 428)
    if value != etag(row):
        fail("稿件版本已变化，请刷新", 412)
    if row["version"] == 0:
        fail("仍在生成中")


def result(row):
    facts = json.loads(row["facts_json"])
    return {
        **{
            key: row[key]
            for key in (
                "report_id",
                "snapshot_id",
                "project_revision",
                "week_start",
                "captured_at_utc",
                "status",
                "version",
                "content_sha",
                "approved_at",
                "artifact_sha",
                "filename",
            )
        },
        "narrative": json.loads(row["narrative_json"]) if row["narrative_json"] else None,
        "etag": etag(row),
        "selected": json.loads(row["selected_json"]),
        "audit": json.loads(row["audit_json"]),
        "warnings": facts["warnings"],
        "source": facts.get("source", {"kind": "sqlite", "label": "当前看板 SQLite"}),
        "marker_date": facts.get("marker_date"),
        "timezone": facts.get("timezone"),
        "weeks": facts.get("weeks", []),
        "facts_sha256": row["facts_sha256"],
    }


@router.get("/reports", include_in_schema=False)
def workspace():
    return FileResponse(ROOT / "workspace.html", headers={"Cache-Control": "no-store"})


@router.get("/reports/workspace.js", include_in_schema=False)
def workspace_script():
    return FileResponse(ROOT / "workspace.js", media_type="text/javascript")


@router.get(PREFIX)
def history(request: Request):
    rows = store(request).history()
    for row in rows:
        row["source"] = {
            "kind": row.pop("source_kind") or "sqlite",
            "label": row.pop("source_label") or "当前看板 SQLite",
            "filename": row.pop("source_filename"),
        }
    state = request.app.state
    project = state.report_project
    return {"reports": rows, "capabilities": {
        "project_json": project.available(),
        "project_publish": bool(state.report_publisher.device),
        **({"archived": True} if project.archived else {}),
        **({"custom_output": True} if state.report_publisher.path != project.report_dir else {}),
    }}


@router.post(PREFIX + "/preview")
def preview(request: Request, body: Preview):
    ledger = store(request)
    if body.selection_only and not body.snapshot_id:
        fail("仅刷新选取时需要已有快照", 422)
    if body.snapshot_id:
        if body.report_date or body.marker_date or body.source:
            fail("选择旧快照时不能更改日期或数据来源", 422)
        sid = body.snapshot_id
        facts, captured, checksum = ledger.get_snapshot(sid)
    else:
        view = ledger.read_board()
        source_meta, imported_warnings = {"kind": "sqlite", "label": "当前看板 SQLite"}, []
        if body.source == "project_json":
            view, source_meta, imported_warnings = request.app.state.report_project.view(view)
        try:
            facts = build_facts(
                view,
                str(body.report_date) if body.report_date else None,
                str(body.marker_date) if body.marker_date else None,
            )
        except ValueError as exc:
            fail(str(exc), 422)
        facts["source"] = source_meta
        facts["warnings"].extend(imported_warnings)

    try:
        selected = choose(facts, body.selected_refs)
    except ValueError as exc:
        fail(str(exc), 422)
    if not body.snapshot_id:
        sid, captured, checksum = ledger.snapshot(facts, view["data"])
    config = provider.get_config()
    return {
        **({} if body.selection_only else facts),
        "snapshot_id": sid,
        "captured_at_utc": captured,
        "facts_sha256": checksum,
        "selected_refs": [r["ref"] for r in selected],
        "redacted": permitted(selected),
        "payload_hash": provider.preview_hash(selected, config),
        "deepseek_enabled": config.enabled,
        "model": config.model if config.enabled else None,
    }


def _finish(ledger, rid, selected, payload_hash, facts):
    local = narrative(selected, facts)
    try:
        draft, audit = provider.generate(selected, local, payload_hash)
    except Exception:  # noqa: BLE001 - side-effect boundary; never expose upstream messages
        draft, audit = local, {"provider": "local", "fallback_reason": "模型请求失败，已生成本地稿"}
    ledger.new_version(rid, 0, draft, audit)


@router.post(PREFIX, status_code=202)
@router.post(PREFIX + "/", status_code=202, include_in_schema=False)
def create(
    request: Request, body: Generate, tasks: BackgroundTasks, idempotency_key: str | None = Header(None)
):
    if not idempotency_key or len(idempotency_key) > 128 or not idempotency_key.strip():
        fail("需要有效的 Idempotency-Key", 422)
    ledger = store(request)
    facts, _, checksum = ledger.get_snapshot(body.snapshot_id)
    try:
        selected = choose(facts, body.selected_refs)
    except ValueError as exc:
        fail(str(exc), 422)
    config = provider.get_config()
    if provider.preview_hash(selected, config) != body.payload_hash:
        fail("已选条目或 DeepSeek 设置已变化。请点「重新读取设置」，核对脱敏字段后再生成。")
    if body.provider == "deepseek" and not body.approve_external:
        fail("尚未确认脱敏外发内容", 403)
    run_sha = fingerprint(
        [
            checksum,
            body.provider,
            # Local drafts do not depend on credentials, settings or a service restart.
            body.payload_hash if body.provider == "deepseek" else fingerprint(permitted(selected)),
            provider.PROMPT_VERSION,
            TEMPLATE_VERSION,
            config.enabled if body.provider == "deepseek" else False,
        ]
    )
    rid, fresh = ledger.reserve(
        body.snapshot_id,
        selected,
        body.provider,
        idempotency_key,
        fingerprint(body.model_dump()),
        run_sha,
        facts["project_revision"],
        body.allow_stale,
        facts.get("source"),
    )
    if fresh:
        if body.provider == "local":
            ledger.new_version(rid, 0, narrative(selected, facts), {"provider": "local", "attempts": 0})
        else:
            tasks.add_task(_finish, ledger, rid, selected, body.payload_hash, facts)
    row = ledger.load(rid)
    if not fresh and interrupted(row):
        row = recover_draft(ledger, row)
    return result(row)


def interrupted(row):
    return (
        row["status"] == "generating"
        and (datetime.now(UTC) - datetime.fromisoformat(row["created_utc"])).total_seconds() > 180
    )


def recover_draft(ledger, row):
    rid = row["report_id"]
    ledger.new_version(
        rid,
        0,
        narrative(json.loads(row["selected_json"]), json.loads(row["facts_json"])),
        {"provider": "local", "fallback_reason": "先前生成中断，未重发外部请求，已恢复为本地草稿。"},
    )
    return ledger.load(rid)


@router.post(PREFIX + "/{rid}/recover")
def recover(request: Request, rid: str):
    ledger = store(request)
    row = ledger.load(rid)
    if not interrupted(row):
        fail("周报仍在生成中或已就绪")
    return result(recover_draft(ledger, row))


@router.get(PREFIX + "/{rid}")
def read(request: Request, rid: str):
    ledger = store(request)
    with ledger.db() as con:
        row = ledger.row(con, rid)
        stale = ledger.stale(con, row["project_revision"], json.loads(row["facts_json"]).get("source"))
        versions = [
            dict(v)
            for v in con.execute(
                """SELECT version,content_sha,edited_at,approved_at,
            artifact_sha,filename FROM report_versions WHERE report_id=? ORDER BY version DESC""",
                (rid,),
            )
        ]
    return {
        **result(row),
        "versions": versions,
        "stale": stale,
        "recoverable": interrupted(row),
    }


@router.patch(PREFIX + "/{rid}")
def edit(request: Request, rid: str, body: Edit, if_match: str | None = Header(None)):
    ledger = store(request)
    row = ledger.load(rid)
    require_version(row, if_match)
    draft = body.model_dump()
    previous = json.loads(row["narrative_json"])
    for key in ("items", "risks"):
        if [v["ref"] for v in draft[key]] != [v["ref"] for v in previous[key]]:
            fail("请通过预览调整选取范围，不能在修改文案时变更引用。", 422)
    if draft != previous:
        ledger.new_version(rid, row["version"], draft)
    return result(ledger.load(rid))


def _html(row, theme: Theme):
    return render(
        json.loads(row["facts_json"]),
        json.loads(row["selected_json"]),
        json.loads(row["narrative_json"]),
        theme=theme,
    )


@router.get(PREFIX + "/{rid}/view")
def view_report(
    request: Request, rid: str, version: int | None = Query(None, ge=1, le=2147483647),
    theme: Theme = "default",
):
    ledger = store(request)
    row = ledger.load(rid)
    if version is not None or row["approved_at"]:
        with ledger.db() as con:
            raw = ledger.artifact(con, rid, version or row["version"])
    elif not row["version"]:
        fail("请等待生成结束")
    else:
        raw = _html(row, theme)
    script = re.search(rb"<script>(.*?)</script>", raw, re.DOTALL).group(1)
    digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
    csp = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-"
        + digest
        + "'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
    )
    return HTMLResponse(raw, headers={"Content-Security-Policy": csp, "Cache-Control": "no-store"})


@router.post(PREFIX + "/{rid}/approve")
def approve(request: Request, rid: str, body: Approval, if_match: str | None = Header(None)):
    ledger = store(request)
    row = ledger.load(rid)
    require_version(row, if_match)
    if not body.confirm:
        fail("需要确认定稿", 422)
    # A draft follows the current browser palette. An approved artifact is immutable,
    # including its colors; a retry with another preference must not re-render it.
    if not row["approved_at"]:
        ledger.approve(rid, row["version"], _html(row, body.theme), body.allow_stale)
    return result(ledger.load(rid))


@router.post(PREFIX + "/{rid}/export")
def export(request: Request, rid: str, if_match: str | None = Header(None), download_only: bool = False):
    ledger = store(request)
    row = ledger.load(rid)
    require_version(row, if_match)
    state = request.app.state
    publisher = Publisher(browser_only=True) if download_only else state.report_publisher
    raw, name = ledger.export(rid, row["version"], publisher)
    saved_to_project = bool(publisher.path and publisher.path == state.report_project.report_dir)
    return Response(
        raw,
        media_type="text/html",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name),
            "Cache-Control": "no-store",
            "X-Artifact-SHA256": hashlib.sha256(raw).hexdigest(),
            "X-Report-Saved-To-Project": "1" if saved_to_project else "0",
            "X-Report-Saved-To-Directory": "1" if publisher.path else "0",
        },
    )

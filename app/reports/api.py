"""Report workspace and project-scoped FastAPI routes. Only an explicit manual send can submit mail."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import analysis, context as reporting_context, mail, provider
from .domain import build_facts, choose, fingerprint, narrative, permitted
from .ledger import Ledger, Publisher, fail
from app.stakeholders import directory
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
    provider: Literal["deepseek"] = "deepseek"
    selected_refs: list[str] | None = Field(None, max_length=11)
    payload_hash: str = Field(max_length=64)
    approve_external: StrictBool = False
    analyze_all: StrictBool = False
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
    potential: str | None = Field(None, max_length=80, exclude_if=lambda value: value is None)


class Approval(Body):
    confirm: StrictBool
    theme: Theme = "default"
    allow_stale: StrictBool = False


def _bind_sources(state, db_path, read_board):
    testing = getattr(getattr(state, "store", None), "testing", False)
    state.report_project = ProjectSource(None if testing else project_directory())

    def changed():
        store_obj = getattr(state, "store", None)
        if store_obj is None:
            return
        try:
            from app import knowledge_index

            knowledge_index.notify_sources(store_obj, "reports")
        except Exception:  # noqa: BLE001 - index bookkeeping never blocks reports
            pass

    state.report_ledger = Ledger(
        db_path, read_board, state.report_project.checksum, on_change=changed
    )
    project = state.report_project
    state.report_publisher = Publisher(project.report_dir, history_dir=project.dir, browser_only=testing)


def install(app: FastAPI, db_path, read_board):
    _bind_sources(app.state, db_path, read_board)
    app.include_router(router)

    def recover_stale():
        try:
            app.state.report_ledger.recover_stale()
        except Exception:  # noqa: BLE001 - startup recovery never blocks the board
            pass

    app.router.add_event_handler("startup", recover_stale)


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
        "analysis": facts.get("analysis") if json.loads(row["audit_json"]).get("analyze_all") else None,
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
    return FileResponse(ROOT / "workspace.js", media_type="text/javascript", headers={"Cache-Control": "no-store"})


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


class QuickReport(Body):
    report_date: date
    scope_hash: str = Field(min_length=64, max_length=64)
    approve_external: StrictBool = False
    theme: Theme = "default"


class ReportContextSettings(Body):
    revision: int = Field(ge=0, strict=True)
    purpose: str = Field(default="", max_length=240)
    scope: str = Field(default="", max_length=400)
    focus: str = Field(default="", max_length=280)


def _report_profile(con):
    row = con.execute("SELECT revision,purpose,scope,focus FROM report_context WHERE id=1").fetchone()
    return dict(row) if row else {"revision": 0, **reporting_context.DEFAULT}


@router.get(PREFIX + "/context")
def report_profile(request: Request):
    with store(request).db() as con:
        return _report_profile(con)


@router.post(PREFIX + "/context")
def save_report_profile(request: Request, body: ReportContextSettings):
    values = body.model_dump(exclude={"revision"})
    if any(analysis.CONTACT.search(v) or re.search(r"[\x00-\x09\x0b-\x1f\ud800-\udfff]", v) for v in values.values()):
        fail("周报背景请勿填写联系方式、链接、密钥或控制字符。", 422)
    with store(request).db(True) as con:
        current = _report_profile(con)
        if body.revision != current["revision"]:
            fail("周报背景已修改，请重新载入后再保存。")
        if any(current[k] != v for k, v in values.items()):
            con.execute("""INSERT INTO report_context VALUES(1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                revision=excluded.revision,purpose=excluded.purpose,scope=excluded.scope,focus=excluded.focus""",
                (body.revision + 1, values["purpose"], values["scope"], values["focus"]))
        profile = _report_profile(con)
    try:
        from app import knowledge_index

        knowledge_index.notify_sources(request.app.state.store, "context")
    except Exception:  # noqa: BLE001 - index maintenance never blocks saves
        pass
    return profile


def _prepare_analysis(ledger, facts, data):
    with ledger.db() as con:
        people = directory(con)
        profile = _report_profile(con)
    analysis.prepare(facts, data, people, profile)


def _report_view(view):
    # Requirement descriptions and progress are outside the report and its archived source.
    if "requirementPool" not in view["data"]:
        return view
    return {**view, "data": {k: v for k, v in view["data"].items() if k != "requirementPool"}}


def _scope(ledger, report_date):
    if not 1900 <= report_date.year <= 9997:
        fail("请选择有效的汇报日期。", 422)
    view = _report_view(ledger.read_board())
    facts = build_facts(view, report_date.isoformat(), None)
    facts["source"] = {"kind": "sqlite", "label": "当前看板 SQLite"}
    _prepare_analysis(ledger, facts, view["data"])
    config = provider.get_config()
    evidence = facts["analysis"]
    remote = config.enabled and bool(config.api_key) and bool(evidence["records"])
    digest = provider.preview_hash(evidence, config)
    scope = {
        "scope_hash": fingerprint([digest, facts["project_revision"], facts["report_date"], facts.get("reporter")]),
        "model": config.model if remote else None,
        "max_analysis_calls": provider.MAX_ANALYSIS_CALLS if remote else 0,
        "analysis": evidence if remote else None,
        "count": len(evidence["records"]),
        "weeks": facts["weeks"],
    }
    return scope, facts, view["data"], digest


@router.get(PREFIX + "/scope")
def scope_preview(request: Request, report_date: date):
    # Changing the date must never persist a snapshot or send project data.
    return _scope(store(request), report_date)[0]


@router.post(PREFIX + "/quick")
def quick_report(request: Request, body: QuickReport, idempotency_key: UUID = Header()):
    ledger = store(request)
    scope, facts, data, digest = _scope(ledger, body.report_date)
    if body.scope_hash != scope["scope_hash"]:
        fail("看板、联系人或模型设置已变化，请核对更新后的范围再生成。")
    remote = bool(scope["model"])
    if not remote:
        fail("请先配置并启用 DeepSeek。" if scope["count"] else "本期没有可分析的记录。", 422)
    if not body.approve_external:
        fail("本次外发授权与生成方式不一致，请刷新页面。", 403)
    sid, _, _ = ledger.snapshot(facts, data)
    selected = []
    key = str(idempotency_key)
    # A quick export must never finalize a previous manually edited draft.
    rid, fresh = ledger.reserve(
        sid, selected, "deepseek", key,
        fingerprint(body.model_dump(mode="json")), fingerprint(["quick", key]),
        facts["project_revision"], False, facts["source"],
    )
    if fresh:
        _finish(ledger, rid, selected, digest, facts, True)
    row = ledger.load(rid)
    if not fresh and interrupted(row):
        row = recover_draft(ledger, row)
    if row["status"] == "generating":
        fail("同一请求正在生成，请稍后。")
    audit = json.loads(row["audit_json"])
    if audit.get("provider") != "deepseek":
        # This is a reviewed, fixed diagnostic from the provider adapter, not an
        # upstream exception or response body. Keep generic 5xx masking elsewhere.
        return JSONResponse(
            {"detail": "DeepSeek 未生成周报，没有下载文件。" + audit.get("error", "请重新生成。")},
            status_code=502,
        )
    if row["status"] == "draft":
        if row["version"] != 1:
            fail("报告内容已被修改，请重新生成。")
        ledger.approve(rid, 1, _html(row, body.theme))
        row = ledger.load(rid)
    return result(row)


@router.get(PREFIX + "/mail/settings")
def weekly_mail_settings(request: Request):
    return mail.settings(store(request))


@router.post(PREFIX + "/mail/settings")
def save_weekly_mail_settings(request: Request, body: mail.MailSettings):
    return mail.save_settings(store(request), body)


@router.get(PREFIX + "/mail/defaults")
def weekly_defaults(request: Request):
    return mail.defaults(store(request))


@router.post(PREFIX + "/mail/defaults")
def save_weekly_defaults(request: Request, body: mail.Defaults):
    return mail.save_defaults(store(request), body)


@router.get(PREFIX + "/{rid}/mail")
def weekly_mail(request: Request, rid: str):
    return mail.preview(store(request), rid)


@router.post(PREFIX + "/{rid}/mail")
def send_weekly_mail(request: Request, rid: str, body: mail.MailRequest):
    return mail.submit(store(request), rid, body)


@router.post(PREFIX + "/{rid}/mail/send")
def send_saved_weekly_mail(request: Request, rid: str, body: mail.SavedSend):
    return mail.one_click(store(request), rid, body)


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
        view = _report_view(view)
        try:
            facts = build_facts(
                view,
                str(body.report_date) if body.report_date else None,
                str(body.marker_date) if body.marker_date else None,
            )
        except ValueError as exc:
            fail(str(exc), 422)
        _prepare_analysis(ledger, facts, view["data"])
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
        "analysis_hash": provider.preview_hash(facts["analysis"], config) if "analysis" in facts else None,
        "deepseek_enabled": config.enabled,
        "model": config.model if config.enabled else None,
    }


def _finish(ledger, rid, selected, payload_hash, facts, analyze_all):
    local = None if analyze_all else narrative(selected, facts)
    try:
        scope = facts["analysis"] if analyze_all else selected
        draft, audit = provider.generate(scope, local, payload_hash)
        if analyze_all and audit.get("provider") == "deepseek" and audit.get("quality_review") != "passed":
            draft = None
            audit = {**audit, "provider": "failed", "error": "周报缺少通过复核的记录。"}
        if analyze_all and audit["provider"] == "deepseek":
            chosen = {c["ref"]: c for c in facts["candidates"] + facts["analysis_extra"]}
            selected = [chosen[item["ref"]] for item in draft["items"] + draft["risks"]]
    except Exception:  # noqa: BLE001 - side-effect boundary; never expose upstream messages
        draft, audit = None, {"provider": "failed", "error": "模型请求或结果处理失败。"}
    if analyze_all:
        audit["analyze_all"] = True
    if not draft or audit.get("provider") != "deepseek":
        ledger.failed(rid, audit)
        return
    ledger.new_version(rid, 0, draft, audit, selected=selected)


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
    scope = selected
    if body.analyze_all:
        if body.provider != "deepseek" or "analysis" not in facts:
            fail("请重新读取快照并选择 DeepSeek 分析。", 422)
        scope = facts["analysis"]
        if not scope["records"]:
            fail("本期没有可分析的记录。", 422)
        if body.selected_refs is not None:
            fail("完整分析不接受预选条目。", 422)
    if provider.preview_hash(scope, config) != body.payload_hash:
        fail("已选条目或 DeepSeek 设置已变化。请点「重新读取设置」，核对外发范围后再生成。")
    if not body.approve_external:
        fail("尚未确认外发内容", 403)
    run_sha = fingerprint([checksum, body.provider, body.payload_hash, TEMPLATE_VERSION])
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
        tasks.add_task(_finish, ledger, rid, selected, body.payload_hash, facts, body.analyze_all)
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
    ledger.failed(rid, {"provider": "failed", "error": "生成中断，请重新生成。"})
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
    draft = body.model_dump(exclude_none=True)
    if not row["version"]:
        fail("没有可编辑的周报。")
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
    if not row["version"]:
        fail("没有可定稿的周报。")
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

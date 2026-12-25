"""Weekly reports v2 API routes (mounted under /api/v2)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.reports.application.render import CSP_HEADER, render_report_html
from app.modules.reports.application.service import (
    create_run,
    delete_run,
    export_eml,
    finalize_run,
    generate_run,
    get_artifact_download,
    get_run,
    issue_run_proof,
    list_run_artifacts,
    list_runs,
    patch_slot,
    send_artifact,
)
from app.platform.security.idempotency import idempotency_key_dependency

router = APIRouter()


def _json(data, rev: int, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        status_code=status_code,
        headers={"ETag": f'"rev-{rev}"'},
    )


@router.get("/api/v2/reports/runs")
def get_runs(
    limit: int = 50,
    offset: int = 0,
    ctx: AppContext = Depends(get_context),
):
    items, rev = list_runs(ctx, limit=limit, offset=offset)
    return _json({"items": items}, rev)


@router.post("/api/v2/reports/runs")
def post_run(
    body: dict = Body(...),
    key: str = Depends(idempotency_key_dependency),
    ctx: AppContext = Depends(get_context),
):
    out, _rev, replayed = create_run(ctx, body, key)
    run_rev = int(out["data"]["revision"])
    return JSONResponse(
        content=out,
        status_code=200 if replayed else 201,
        headers={"ETag": f'"rev-{run_rev}"'},
    )


@router.get("/api/v2/reports/runs/{run_id}")
def get_run_detail_route(run_id: str, ctx: AppContext = Depends(get_context)):
    detail, rev = get_run(ctx, run_id)
    return _json(detail, rev)


@router.delete("/api/v2/reports/runs/{run_id}")
def delete_run_route(run_id: str, ctx: AppContext = Depends(get_context)):
    result, rev = delete_run(ctx, run_id)
    return _json(result, rev)


@router.patch("/api/v2/reports/runs/{run_id}/slots/{slot_key}")
def patch_run_slot(
    run_id: str,
    slot_key: str,
    body: dict = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    result, new_rev = patch_slot(ctx, run_id, slot_key, body, if_match)
    data = {**result["slot"], "run_revision": new_rev}
    return _json(data, new_rev)


@router.post("/api/v2/reports/runs/{run_id}/generate")
def post_generate_run(
    run_id: str,
    body: dict = Body(default=None),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    detail, new_rev = generate_run(ctx, run_id, body or {}, if_match)
    return _json(detail, new_rev)


@router.post("/api/v2/reports/runs/{run_id}/finalize")
def post_finalize_run(
    run_id: str,
    body: dict | None = Body(default=None),
    if_match: str | None = Header(default=None, alias="If-Match"),
    ctx: AppContext = Depends(get_context),
):
    data, new_rev = finalize_run(ctx, run_id, body, if_match)
    return _json(data, new_rev)


@router.get("/api/v2/reports/runs/{run_id}/artifacts")
def get_run_artifacts(run_id: str, ctx: AppContext = Depends(get_context)):
    items, rev = list_run_artifacts(ctx, run_id)
    return _json({"items": items}, rev)


@router.post("/api/v2/reports/runs/{run_id}/proof")
def post_run_proof(
    run_id: str,
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    data, rev = issue_run_proof(ctx, run_id, body)
    return _json(data, rev)


@router.get("/api/v2/reports/runs/{run_id}/html")
def get_run_html(run_id: str, ctx: AppContext = Depends(get_context)):
    detail, _rev = get_run(ctx, run_id)
    if detail["artifacts"]:
        path, _filename, _sha = get_artifact_download(ctx, detail["artifacts"][0]["id"])
        return FileResponse(
            str(path),
            media_type="text/html; charset=utf-8",
            content_disposition_type="inline",
            headers={"Content-Security-Policy": CSP_HEADER},
        )
    html_bytes = render_report_html(detail, detail["slots"], detail["facts"])
    return HTMLResponse(
        content=html_bytes.decode("utf-8"),
        media_type="text/html; charset=utf-8",
        headers={"Content-Security-Policy": CSP_HEADER},
    )


@router.get("/api/v2/reports/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, inline: bool = False, ctx: AppContext = Depends(get_context)):
    path, filename, _sha = get_artifact_download(ctx, artifact_id)
    return FileResponse(
        str(path),
        media_type="text/html; charset=utf-8",
        filename=None if inline else filename,
        content_disposition_type="inline" if inline else "attachment",
        headers={"Content-Security-Policy": CSP_HEADER},
    )


@router.post("/api/v2/reports/artifacts/{artifact_id}/eml")
def post_artifact_eml(
    artifact_id: str,
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    eml_path, _rev = export_eml(ctx, artifact_id, body)
    if eml_path is None or not eml_path.is_file():
        raise AppError("not_found", "邮件草稿文件不存在", 404)
    return FileResponse(
        str(eml_path),
        media_type="message/rfc822",
        filename="report.eml",
    )


@router.post("/api/v2/reports/artifacts/{artifact_id}/send")
def post_artifact_send(
    artifact_id: str,
    body: dict = Body(...),
    ctx: AppContext = Depends(get_context),
):
    status_code, payload = send_artifact(ctx, artifact_id, body)
    return JSONResponse(
        content=payload,
        status_code=status_code,
        headers={"ETag": f'"rev-{payload.get("revision", 0)}"'},
    )

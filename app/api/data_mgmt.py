"""Data management API: import preview/apply and online backup listing, check, download."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Header
from fastapi.responses import FileResponse, JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.modules.migration.from_backup import canonical_sha256, validate_json_structure
from app.modules.migration.service import (
    create_online_backup,
    create_pre_import_backup,
    list_backups,
    preview_import,
    resolve_backup_file,
    restore_check_backup,
    run_import_in_uow,
    summarize_id_map,
)
from app.platform.db import engine
from app.platform.security.concurrency import parse_if_match, verify_if_match
from app.platform.security.idempotency import hash_request_body, lookup, validate_key

router = APIRouter()


def _json(data: Any, rev: int, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        status_code=status_code,
        headers={"ETag": f'"rev-{rev}"'},
    )


def _mode_of(body: dict) -> str:
    mode = body.get("mode", "merge")
    if mode not in ("merge", "replace"):
        raise AppError(
            "validation_error", "mode 必须为 merge 或 replace", 422,
            {"field": "mode", "fields": [{"field": "mode", "code": "literal_error", "message": "须为 merge 或 replace"}]},
        )
    return mode


@router.post("/api/v2/import/preview")
def post_import_preview(
    body: Any = Body(...),
    ctx: AppContext = Depends(get_context),
):
    if not isinstance(body, dict):
        raise AppError("validation_error", "请求体须为对象", 422)
    json_data = body.get("json_data")
    validate_json_structure(json_data)
    mode = _mode_of(body)
    data = preview_import(ctx.db_path, json_data, mode, canonical_sha256(json_data))
    data.pop("revision", None)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
    return _json(data, rev)


@router.post("/api/v2/import/apply")
def post_import_apply(
    body: Any = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    idem_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AppContext = Depends(get_context),
):
    parsed_rev = parse_if_match(if_match)
    if not isinstance(body, dict):
        raise AppError("validation_error", "请求体须为对象", 422)
    json_data = body.get("json_data")
    validate_json_structure(json_data)
    mode = _mode_of(body)
    confirm_replace = body.get("confirm_replace") is True
    if mode == "replace" and not confirm_replace:
        raise AppError(
            "replace_confirmation_required",
            "replace 模式会清空现有业务数据，必须显式传 confirm_replace=true",
            409,
        )
    if idem_key is not None:
        validate_key(idem_key, required=True)

    req_hash = hash_request_body({
        "json_data": json_data, "mode": mode, "confirm_replace": confirm_replace,
    })

    cached_resp = None
    cached_etag_rev = 0
    if idem_key is not None:
        with engine.connection(ctx.db_path, readonly=True) as conn:
            cached = lookup(conn, idem_key, req_hash)
        if cached is not None:
            cached_resp, cached_etag_rev = cached

    if cached_resp is not None:
        return JSONResponse(
            content=cached_resp, status_code=200,
            headers={"ETag": f'"rev-{cached_etag_rev}"'},
        )

    with engine.connection(ctx.db_path, readonly=True) as conn:
        current_rev = int(engine.current_revision(conn))
    verify_if_match(parsed_rev, current_rev)

    backup_file_name, backup_sha = create_pre_import_backup(ctx.db_path)

    out: dict[str, Any] = {}
    replay: tuple[Any, int] | None = None
    with ctx.uow() as uow:
        if idem_key is not None:
            replay = lookup(uow.conn, idem_key, req_hash)
        if replay is not None:
            uow.rollback()
        else:
            verify_if_match(parsed_rev, engine.current_revision(uow.conn))
            rep = run_import_in_uow(uow, json_data, mode, canonical_sha256(json_data))
            out = {
                "data": {
                    "applied": rep["applied"],
                    "backup_file": backup_file_name,
                    "report": {
                        "id_map": summarize_id_map(rep["id_map"]),
                        "issues": rep["issues"],
                        "reused": rep.get("reused", {}),
                        "backup_sha256": backup_sha,
                        "source_sha256": rep.get("source_sha256"),
                    },
                },
                "revision": 0,
            }
            if idem_key is not None:
                uow.save_idempotency(idem_key, req_hash, out)

    if replay is not None:
        body_json, cached_rev = replay
        return JSONResponse(content=body_json, status_code=200, headers={"ETag": f'"rev-{cached_rev}"'})

    rev = int(uow.revision)
    out["revision"] = rev
    return JSONResponse(content=out, status_code=200, headers={"ETag": f'"rev-{rev}"'})


@router.post("/api/v2/backups")
def post_backup(
    body: Any = Body(default=None),
    ctx: AppContext = Depends(get_context),
):
    if body is not None and not isinstance(body, dict):
        raise AppError("validation_error", "请求体须为 JSON 对象", 422)
    info = create_online_backup(ctx.db_path)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
    return _json(info, rev)


@router.get("/api/v2/backups")
def get_backups(ctx: AppContext = Depends(get_context)):
    items = list_backups(ctx.db_path)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
    return _json({"items": items}, rev)


@router.post("/api/v2/backups/restore-check")
def post_restore_check(
    body: Any = Body(...),
    ctx: AppContext = Depends(get_context),
):
    if not isinstance(body, dict):
        raise AppError("validation_error", "请求体须为对象", 422)
    result = restore_check_backup(ctx.db_path, body.get("file_name"))
    with engine.connection(ctx.db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
    return _json(result, rev)


@router.get("/api/v2/backups/{file_name}/download")
def get_backup_download(file_name: str, ctx: AppContext = Depends(get_context)):
    resolved = resolve_backup_file(ctx.db_path, file_name)
    return FileResponse(str(resolved), media_type="application/octet-stream", filename=resolved.name)

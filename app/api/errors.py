"""Unified API v2 error envelope and exception handlers."""

from __future__ import annotations

import uuid

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.errors import AppError


def error_payload(code: str, message: str, details=None, request_id: str | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": request_id or str(uuid.uuid4()),
        }
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    details=None,
    *,
    revision: int | None = None,
) -> JSONResponse:
    content = error_payload(code, message, details)
    if revision is not None:
        content["revision"] = revision
    elif isinstance(details, dict) and "current_revision" in details:
        content["revision"] = details["current_revision"]
    return JSONResponse(status_code=status_code, content=content)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_req, exc: AppError):
        rev = exc.details.get("current_revision") if isinstance(exc.details, dict) else None
        return error_response(exc.http_status, exc.code, exc.message, exc.details, revision=rev)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_req, exc: RequestValidationError):
        fields = [
            {"field": ".".join(str(p) for p in err.get("loc", ())), "code": err.get("type", "invalid"), "message": err.get("msg", "")}
            for err in exc.errors()
        ]
        return error_response(
            422, "validation_error", "请求参数校验失败", {"fields": fields}
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_req, exc: StarletteHTTPException):
        code_map = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large", 400: "bad_request"}
        code = code_map.get(exc.status_code, f"http_{exc.status_code}")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_req, _exc: Exception):
        return error_response(500, "internal_error", "服务器内部错误")

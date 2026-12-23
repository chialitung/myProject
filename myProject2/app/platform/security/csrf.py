"""CSRF + Origin + X-Requested-With ASGI middleware and token helpers."""

from __future__ import annotations

import hmac
import secrets
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_COOKIE = "tm2_csrf"
CSRF_HEADER = "x-csrf-token"
REQUIRED_HEADER = "x-requested-with"
REQUIRED_HEADER_VALUE = "XMLHttpRequest"
DEFAULT_EXEMPT_PATHS = frozenset({"/healthz", "/readyz"})


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def cookie_header_value(cookie_header: str | None, name: str = CSRF_COOKIE) -> str | None:
    if not cookie_header:
        return None
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


def csrf_error_response(message: str = "CSRF 校验失败") -> JSONResponse:
    import uuid

    return JSONResponse(
        status_code=403,
        content={
            "error": {
                "code": "csrf_failed",
                "message": message,
                "details": None,
                "request_id": str(uuid.uuid4()),
            }
        },
    )


class CSRFMiddleware:
    def __init__(
        self,
        app,
        *,
        exempt_paths: frozenset[str] | set[str] | tuple[str, ...] | None = None,
        enforce_prefix: str = "/api/",
    ) -> None:
        self.app = app
        self.exempt_paths = frozenset(DEFAULT_EXEMPT_PATHS | set(exempt_paths or ()))
        self.enforce_prefix = enforce_prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        if (
            method in SAFE_METHODS
            or path in self.exempt_paths
            or not path.startswith(self.enforce_prefix)
        ):
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        cookie_token = cookie_header_value(headers.get("cookie"))
        header_token = headers.get(CSRF_HEADER)
        if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
            await csrf_error_response()(scope, receive, send)
            return
        if headers.get(REQUIRED_HEADER) != REQUIRED_HEADER_VALUE:
            await csrf_error_response("缺少 X-Requested-With 请求头")(scope, receive, send)
            return
        origin = headers.get("origin")
        if origin is not None and origin != "":
            origin_host = urlsplit(origin).netloc.lower()
            req_host = headers.get("host", "").lower()
            if not origin_host or origin_host != req_host:
                await csrf_error_response("Origin 与 Host 不一致")(scope, receive, send)
                return
        await self.app(scope, receive, send)

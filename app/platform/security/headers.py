"""Security response headers (strict script CSP) and request body size limit."""

from __future__ import annotations

from starlette.responses import JSONResponse

from app.domain_common import MAX_BYTES

CSP_VALUE = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
    "base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)

SECURITY_HEADERS = {
    b"content-security-policy": CSP_VALUE.encode("latin-1"),
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
}


class SecurityHeadersMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                raw = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in SECURITY_HEADERS
                ]
                raw.extend(SECURITY_HEADERS.items())
                message = {**message, "headers": raw}
            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodySizeLimitMiddleware:
    def __init__(self, app, *, max_bytes: int = MAX_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            for k, v in scope.get("headers", []):
                if k.lower() == b"content-length":
                    try:
                        if int(v) > self.max_bytes:
                            resp = JSONResponse(
                                status_code=413,
                                content={
                                    "error": {
                                        "code": "payload_too_large",
                                        "message": "请求体超过 8 MiB",
                                        "details": None,
                                        "request_id": __import__("uuid").uuid4().hex,
                                    }
                                },
                            )
                            await resp(scope, receive, send)
                            return
                    except ValueError:
                        pass
        await self.app(scope, receive, send)

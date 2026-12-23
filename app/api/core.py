"""Core platform routes: healthz, readyz, session CSRF token and SSE stream."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.bootstrap.capabilities import current_capabilities
from app.platform.db import engine
from app.platform.events.hub import CLOSE_SENTINEL, format_sse
from app.platform.security.csrf import CSRF_COOKIE, generate_csrf_token

router = APIRouter()


@router.get("/healthz")
def healthz():
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request):
    ok, info = engine.readiness_report(request.app.state.ctx.db_path)
    info["status"] = "ready" if ok else "not_ready"
    info["pid"] = os.getpid()
    return JSONResponse(status_code=200 if ok else 503, content=info)


@router.get("/api/v2/session")
def session(request: Request):
    token = request.cookies.get(CSRF_COOKIE) or generate_csrf_token()
    with engine.connection(request.app.state.ctx.db_path) as conn:
        rev = engine.current_revision(conn)
    body = {
        "data": {
            "csrf_token": token,
            "capabilities": current_capabilities(request.app.state.ctx.db_path),
            "update_enabled": False,
            "db_file": Path(request.app.state.ctx.db_path).name,
        },
        "revision": rev,
    }
    resp = JSONResponse(content=body, headers={"ETag": f'"rev-{rev}"'})
    resp.headers["set-cookie"] = (
        f"{CSRF_COOKIE}={token}; Path=/; SameSite=Strict"
    )
    return resp


@router.get("/api/v2/events")
async def events(request: Request):
    hub = request.app.state.ctx.hub
    db_path = request.app.state.ctx.db_path
    heartbeat = float(getattr(request.app.state, "sse_heartbeat_seconds", 15.0))

    def read_rev() -> int:
        with engine.connection(db_path) as conn:
            return engine.current_revision(conn)

    async def stream():
        sub = hub.subscribe()
        try:
            try:
                rev = await asyncio.to_thread(read_rev)
            except Exception:
                rev = 0
            if hub.closed:
                return
            yield format_sse(
                {"revision": rev, "scopes": ["workspace"], "ids": []},
                event="revision",
                event_id=max(rev, 0),
            )
            pending = None
            while not hub.closed:
                if await request.is_disconnected():
                    return
                if pending is None:
                    pending = asyncio.create_task(sub.queue.get())
                done, _ = await asyncio.wait({pending}, timeout=heartbeat)
                if not done:
                    yield ": ping\n\n"
                    continue
                item = pending.result()
                pending = None
                if item is CLOSE_SENTINEL or sub.closed:
                    return
                yield str(item)
        finally:
            sub.close()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

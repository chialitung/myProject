"""Composition root for FastAPI app (kept below 120 lines)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.ai import router as ai_router
from app.api.commands import router as commands_router
from app.api.core import router as core_router
from app.api.data_mgmt import router as data_mgmt_router
from app.api.diagnostics import router as diagnostics_router
from app.api.errors import register_exception_handlers
from app.api.home_board import router as home_board_router
from app.api.knowledge import router as knowledge_router
from app.api.records import router as records_router
from app.api.reminders import router as reminders_router
from app.api.reports import router as reports_router
from app.api.requirements import router as requirements_router
from app.api.settings_ai import router as settings_ai_router
from app.api.settings_smtp import router as settings_smtp_router
from app.api.views import router as views_router
from app.api.workspace import router as workspace_router
from app.bootstrap.context import AppContext
from app.errors import AppError
from app.platform.config import default_db_path
from app.platform.db.migrate import migrate
from app.platform.sandbox import RUNTIME_DIR, ensure_writable, resolve_checked
from app.platform.security.csrf import CSRFMiddleware
from app.platform.security.headers import BodySizeLimitMiddleware, SecurityHeadersMiddleware

DIST_DIR = Path(__file__).resolve().parent / "static" / "dist"


def create_app(
    db_path: str | Path | None = None,
    *,
    sse_heartbeat_seconds: float = 15.0,
    outbox_poll_seconds: float = 0.2,
    start_background: bool = True,
    enable_jobs: bool = True,
) -> FastAPI:
    resolved_db = resolve_checked(db_path or default_db_path())
    ctx = AppContext(
        resolved_db,
        sse_heartbeat_seconds=sse_heartbeat_seconds,
        outbox_poll_seconds=outbox_poll_seconds,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        parent = ensure_writable(resolved_db.parent, RUNTIME_DIR) if resolved_db.is_relative_to(RUNTIME_DIR) else resolved_db.parent
        parent.mkdir(parents=True, exist_ok=True)
        migrate(resolved_db)
        if enable_jobs:
            from app.modules.ai.integration import register_ai_jobs
            from app.modules.reminders.integration import register_reminder_jobs

            register_ai_jobs(ctx)
            register_reminder_jobs(ctx, start_scheduler=start_background)
        app.state.sse_heartbeat_seconds = sse_heartbeat_seconds
        if start_background:
            ctx.outbox_publisher.start()
            if enable_jobs:
                ctx.job_runner.start()
        try:
            yield
        finally:
            ctx.close_services()
            ctx.outbox_publisher.stop()
            ctx.hub.close()
            ctx.job_runner.stop(timeout=5.0)

    app = FastAPI(title="项目进展看板 2.0", lifespan=lifespan)
    app.state.ctx = ctx
    app.state.db_path = resolved_db
    app.state.sse_heartbeat_seconds = sse_heartbeat_seconds
    register_exception_handlers(app)
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(core_router)
    app.include_router(workspace_router)
    app.include_router(records_router)
    app.include_router(requirements_router)
    app.include_router(views_router)
    app.include_router(commands_router)
    app.include_router(settings_ai_router)
    app.include_router(ai_router)
    app.include_router(knowledge_router)
    app.include_router(reports_router)
    app.include_router(reminders_router)
    app.include_router(settings_smtp_router)
    app.include_router(diagnostics_router)
    app.include_router(data_mgmt_router)
    app.include_router(home_board_router)

    if (DIST_DIR / "index.html").is_file():
        if (DIST_DIR / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

        @app.get("/{full_path:path}")
        def spa_index(request: Request, full_path: str):
            if full_path.startswith(("api/", "healthz", "readyz")):
                raise AppError("not_found", "资源不存在", 404)
            return FileResponse(str(DIST_DIR / "index.html"))
    else:

        @app.get("/")
        def placeholder():
            return {"data": {"service": "tm-board2", "version": "2.0.0"}, "revision": 0}

    return app

"""Web environment (production/test) pointer and atomic AppContext switching."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse

from app.bootstrap.context import AppContext
from app.errors import AppError
from app.platform.config import paths_for_db
from app.platform.db.migrate import backup_database, migrate, verify_database
from app.platform.sandbox import ensure_private, resolve_checked


def clone_test_database(production: Path, target: Path) -> Path:
    """Online-backup production to a verified isolated test DB; never overwrite an existing test DB."""
    production = resolve_checked(production)
    target = resolve_checked(target)
    if production == target:
        raise AppError("validation_error", "测试库不能与生产库相同", 422)
    if target.is_symlink():
        raise AppError("environment_clone_failed", "测试库路径不能是符号链接", 422)
    if target.exists():
        report = verify_database(target)
        if not report.get("ok"):
            raise AppError("environment_clone_failed", "已有测试库校验失败，未覆盖原文件", 500)
        return target

    paths_for_db(target)
    fd, tmp_name = tempfile.mkstemp(prefix=".test-clone-", suffix=".sqlite3", dir=str(target.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        tmp.unlink(missing_ok=True)
        backup_database(production, tmp)
        report = verify_database(tmp)
        if not report.get("ok"):
            raise AppError("environment_clone_failed", "生产库复制校验未通过，未创建测试库", 500)

        now = datetime.now(UTC).isoformat()
        conn = sqlite3.connect(str(tmp))
        try:
            with conn:
                conn.execute(
                    "UPDATE records SET title = 'T' || COALESCE(title, '') "
                    "WHERE kind IN ('task', 'risk', 'agenda') AND substr(COALESCE(title, ''), 1, 1) <> 'T'"
                )
                conn.execute("DELETE FROM job_queue")
                conn.execute("UPDATE outbox_events SET published_at = ? WHERE published_at IS NULL", (now,))
        finally:
            conn.close()
        if not verify_database(tmp).get("ok"):
            raise AppError("environment_clone_failed", "测试库清理后校验未通过", 500)

        try:
            os.link(tmp, target)
        except OSError:
            if not target.exists():
                os.replace(tmp, target)
        ensure_private(target, is_dir=False)
        return target
    finally:
        tmp.unlink(missing_ok=True)


class EnvironmentManager:
    def __init__(
        self,
        production_db: Path,
        *,
        sse_heartbeat_seconds: float = 15.0,
        outbox_poll_seconds: float = 0.2,
        job_max_workers: int = 8,
        job_ai_workers: int = 4,
    ) -> None:
        self.production_db = resolve_checked(production_db)
        runtime_root = paths_for_db(self.production_db).root
        self.test_db = resolve_checked(runtime_root / "test-env" / "db" / self.production_db.name)
        if self.test_db == self.production_db:
            raise ValueError("测试库路径不能与生产库相同")
        self.marker_file = resolve_checked(
            self.production_db.with_name(self.production_db.name + ".environment")
        )
        self.config_params = {
            "sse_heartbeat_seconds": sse_heartbeat_seconds,
            "outbox_poll_seconds": outbox_poll_seconds,
            "job_max_workers": job_max_workers,
            "job_ai_workers": job_ai_workers,
        }
        self.lock = threading.RLock()
        self.pending = 0
        self.switching = False
        self.environment = self._read_marker()

    def _read_marker(self) -> str:
        try:
            if self.marker_file.is_file() and not self.marker_file.is_symlink():
                value = self.marker_file.read_text("ascii").strip()
                if value in ("production", "test"):
                    return value
        except (OSError, UnicodeDecodeError):
            pass
        return "production"

    def _write_marker(self, value: str) -> None:
        self.marker_file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".env-marker-", dir=str(self.marker_file.parent))
        try:
            with os.fdopen(fd, "w", encoding="ascii") as fh:
                fh.write(value)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.marker_file)
            ensure_private(self.marker_file, is_dir=False)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def resolve_initial_db(self) -> Path:
        if self.environment == "test":
            if not self.test_db.exists():
                try:
                    clone_test_database(self.production_db, self.test_db)
                except Exception:
                    self.environment = "production"
                    self._write_marker("production")
                    return self.production_db
            return self.test_db
        return self.production_db

    def begin_request(self) -> bool:
        with self.lock:
            if self.switching:
                return False
            self.pending += 1
            return True

    def end_request(self) -> None:
        with self.lock:
            self.pending = max(0, self.pending - 1)

    def info(self, app: Any) -> dict[str, Any]:
        with self.lock:
            env = self.environment
            return {
                "environment": env,
                "label": "生产环境" if env == "production" else "测试环境",
                "switchable": True,
                "active_db": str(Path(app.state.ctx.db_path)),
                "production_db": str(self.production_db),
                "test_db": str(self.test_db),
                "test_db_exists": self.test_db.is_file(),
            }

    @staticmethod
    def _stop_context(ctx: AppContext) -> None:
        for fn in (
            ctx.close_services,
            ctx.outbox_publisher.stop,
            ctx.hub.close,
            lambda: ctx.job_runner.stop(timeout=5.0),
        ):
            try:
                fn()
            except Exception:
                pass

    def switch(self, app: Any, target: str, *, start_background: bool, enable_jobs: bool) -> dict[str, Any]:
        if target not in ("production", "test"):
            raise AppError("validation_error", "environment 仅支持 production 或 test", 422)
        with self.lock:
            if self.switching or self.pending > 0:
                raise AppError("environment_busy", "环境正在切换或有请求尚未完成，请稍后重试", 409)
            if target == self.environment:
                return self.info(app)
            self.switching = True

        candidate: AppContext | None = None
        try:
            target_db = self.test_db if target == "test" else self.production_db
            if target == "test" and not target_db.exists():
                clone_test_database(self.production_db, target_db)
            migrate(target_db)

            candidate = AppContext(target_db, **self.config_params)
            from app.modules.ai.integration import register_ai_jobs
            from app.modules.reminders.integration import register_reminder_jobs

            if enable_jobs:
                register_ai_jobs(candidate)
                register_reminder_jobs(
                    candidate, start_scheduler=start_background and target == "production"
                )
            if start_background:
                candidate.outbox_publisher.start()
                if enable_jobs:
                    candidate.job_runner.start()

            self._write_marker(target)
            with self.lock:
                old = app.state.ctx
                app.state.ctx = candidate
                app.state.db_path = Path(target_db)
                self.environment = target
            candidate = None
        except AppError:
            if candidate is not None:
                self._stop_context(candidate)
            raise
        except Exception as exc:
            if candidate is not None:
                self._stop_context(candidate)
            raise AppError(
                "environment_switch_failed",
                f"切换数据库环境失败：{type(exc).__name__}",
                500,
            ) from exc
        finally:
            with self.lock:
                self.switching = False

        self._stop_context(old)
        return self.info(app)


class EnvironmentSwitchMiddleware:
    """Pure-ASGI in-flight guard and X-Board-Environment header for non-SSE API requests."""

    def __init__(self, app: Any, *, manager: EnvironmentManager) -> None:
        self.app = app
        self.manager = manager

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        path = scope.get("path", "") if scope.get("type") == "http" else ""
        tracked = (
            path.startswith("/api/")
            and not path.startswith("/api/v2/events")
            and not path.startswith("/api/v2/environment")
        )
        if not tracked:
            await self.app(scope, receive, send)
            return
        if not self.manager.begin_request():
            resp = JSONResponse(
                status_code=409,
                content={"error": {"code": "environment_switching", "message": "环境正在切换，请稍后重试"}},
            )
            await resp(scope, receive, send)
            return

        async def wrapped_send(message: dict) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.append((b"x-board-environment", self.manager.environment.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, wrapped_send)
        finally:
            self.manager.end_request()


def setup_environment_manager(
    app: Any,
    production_db: Path,
    *,
    sse_heartbeat_seconds: float,
    outbox_poll_seconds: float,
) -> tuple[Path, EnvironmentManager]:
    manager = EnvironmentManager(
        production_db,
        sse_heartbeat_seconds=sse_heartbeat_seconds,
        outbox_poll_seconds=outbox_poll_seconds,
    )
    initial_db = manager.resolve_initial_db()
    app.state.env_manager = manager
    return initial_db, manager

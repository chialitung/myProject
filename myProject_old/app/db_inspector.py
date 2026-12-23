"""Local-only SQLite inspection; does not initialize, mutate or repair the database."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from threading import BoundedSemaphore
from time import monotonic

from app.domain.checks import BoardError


def _inspect(path, operation, seconds=8):
    deadline = monotonic() + seconds
    with closing(
        sqlite3.connect(
            path.as_uri() + "?mode=ro", uri=True, timeout=1.5, isolation_level=None
        )
    ) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
        conn.execute("BEGIN")
        # Each request observes one committed snapshot, including in WAL mode.
        result = operation(conn)
    return result


def install(app, prefix, path, csrf_token, read_body):
    from fastapi import Request
    from starlette.concurrency import run_in_threadpool

    from app.db_catalog import catalog
    from app.db_health import health

    # Keep repeated or overlapping requests from piling up SQLite checks.
    slot = BoundedSemaphore(1)

    def run(operation, timestamp):
        if not slot.acquire(blocking=False):
            raise BoardError(
                "inspection_busy", "已有数据库检查在运行，请稍后重试。", 429
            )
        try:
            result = _inspect(path, operation)
            return {
                **result,
                timestamp: datetime.now(UTC).isoformat(timespec="seconds"),
            }
        except sqlite3.Error as exc:
            kind = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if kind == sqlite3.SQLITE_INTERRUPT:
                raise BoardError(
                    "inspection_timeout",
                    "检查超过时限，未得到完整结果。请稍后重试。",
                    503,
                ) from None
            if kind in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise BoardError(
                    "inspection_corrupt",
                    "SQLite 无法读取数据库结构。请先保留现有文件，并核对可用备份；未修改数据。",
                    503,
                ) from None
            raise BoardError(
                "inspection_unavailable",
                "无法读取数据库，可能正在忙。请稍后重试。",
                503,
            ) from None
        finally:
            slot.release()

    @app.get(prefix + "/database/session", include_in_schema=False)
    def database_session():
        # Opening this page must not depend on successfully loading the whole board.
        return {"csrf_token": csrf_token}

    @app.get(prefix + "/database/catalog")
    def database_catalog():
        return run(catalog, "observed_at")

    @app.post(prefix + "/database/check")
    async def database_check(request: Request):
        from app.domain.checks import decode

        if decode(await read_body(request)) != {}:
            raise BoardError(
                "invalid_inspection_scope", "自检不接受自定义查询或数据库地址。", 422
            )
        return await run_in_threadpool(run, health, "checked_at")

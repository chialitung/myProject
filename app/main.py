"""FastAPI entry point. Create on demand; importing this module never opens the production DB."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.background import BackgroundRunner
from app.domain.checks import MAX_BYTES, BoardError, check, decode, digest, export_bytes, json_equal
from app.domain.commands import deletion
from app.domain.requirement_export import export_requirements
from app.environments import Dispatch, Environments, prefix_titles
from app.legacy import counts, normalize
from app.legacy.diff import import_changes

PREFIX = "/api/v1/projects/1"
STATIC = Path(__file__).resolve().parent / "static"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'self'; "
    "frame-src 'self' blob:; base-uri 'none'; form-action 'self'; connect-src 'self'"
)


class PreviewCache:
    """Bounded local preview cache, never an HTTP-provided path to an existing file."""

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def put(self, entry):
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.monotonic()
            self.items = {k: v for k, v in self.items.items() if v[0] > now}
            if len(self.items) >= 6:
                self.items.pop(next(iter(self.items)))
            self.items[token] = (now + 600, entry)
        return token

    def get(self, token):
        with self.lock:
            item = self.items.get(token) if isinstance(token, str) else None
            if not item or item[0] <= time.monotonic():
                if item:
                    self.items.pop(token)
                raise BoardError("preview_expired", "导入预览已失效，请重新预检。", 409)
            return item[1]


def headers_for_write(request):
    etag = request.headers.get("if-match")
    if etag is None:
        raise BoardError("missing_version", "需要 If-Match 看板版本。", 428)
    m = re.fullmatch(r'"board-(\d{1,18})"', etag)
    check(m, "If-Match", "请使用服务器返回的强 ETag")
    key = request.headers.get("idempotency-key", "")
    check(re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key), "Idempotency-Key", "请提供有效幂等键")
    return int(m.group(1)), key


def error(request, exc):
    info = {
        "code": exc.code,
        "message": exc.message,
        "field_errors": exc.fields,
        "request_id": request.state.request_id,
    }
    if exc.revision is not None:
        info["current_revision"] = exc.revision
    return JSONResponse({"error": info}, status_code=exc.status)


def guard(request, secret):
    host = request.headers.get("host", "").lower()
    fake_test = host == "testserver" and request.client and request.client.host == "testclient"
    if not fake_test and not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", host):
        raise BoardError("bad_host", "仅允许本机访问。", 403)
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{host}":
        raise BoardError("bad_origin", "来源校验未通过。", 403)
    if request.headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api"):
        raise BoardError("cross_site", "请直接打开本机看板。", 403)
    if request.method not in ("GET", "HEAD"):
        if not secrets.compare_digest(request.headers.get("x-csrf-token", "").encode(), secret.encode()):
            raise BoardError("csrf", "会话已失效，请保留草稿并重新打开看板。", 403)
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
        ):
            raise BoardError("media", "仅接受 application/json。", 415)
        size = request.headers.get("content-length", "")
        if (
            len(request.headers.getlist("content-length")) != 1
            or not size.isascii()
            or not size.isdecimal()
            or len(size) > 12
            or int(size) > MAX_BYTES
        ):
            raise BoardError("too_large", "必须提供长度，且内容不得超过 8 MiB。", 413)


async def read_body(request):
    # Enforce the cap on received bytes too, including non-Uvicorn ASGI transports.
    size = int(request.headers["content-length"])
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > MAX_BYTES:
            raise BoardError("too_large", "内容不得超过 8 MiB。", 413)
        if len(buffer) + len(chunk) > size:
            raise BoardError("bad_length", "正文长度与请求头不符。", 400)
        buffer.extend(chunk)
    if len(buffer) != size:
        raise BoardError("bad_length", "正文长度与请求头不符。", 400)
    return bytes(buffer)


def create_app(db_path=None, timezone=None):
    env = Environments(db_path, timezone)
    app = env.root = env.build(env.name, initial=True)
    app.add_middleware(Dispatch, environments=env, prefix=PREFIX)
    return app


def _create_app(store, env, name):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, debug=False)
    app.state.db_path = store.path
    app.state.store = store
    app.state.started_at = datetime.now(UTC).isoformat(timespec="seconds")
    app.state.background = BackgroundRunner()
    token = secrets.token_urlsafe(32)
    previews = app.state.previews = PreviewCache()

    @app.exception_handler(BoardError)
    async def board_error(req, exc):
        return error(req, exc)

    @app.exception_handler(HTTPException)
    async def http_error(req, exc):
        msg = exc.detail if isinstance(exc.detail, str) and exc.status_code < 500 else "服务暂不可用"
        return error(req, BoardError("http_error", msg, exc.status_code))

    @app.exception_handler(RequestValidationError)
    async def validation_error(req, exc):
        return error(req, BoardError("bad_fields", "请求格式不符合要求。", 422))

    @app.middleware("http")
    async def protect(req, call_next):
        req.state.request_id = secrets.token_hex(12)
        try:
            guard(req, token)
            res = await call_next(req)
        except BoardError as exc:
            res = error(req, exc)
        except (sqlite3.IntegrityError, sqlite3.DataError):
            res = error(req, BoardError("constraint", "数据不满足完整性约束，未写入。", 422))
        except (sqlite3.DatabaseError, OSError):
            res = error(
                req, BoardError("storage_unavailable", "存储忙或不可用，请保留草稿后重试。", 503)
            )
        except Exception:
            res = error(req, BoardError("internal", "服务异常，请保留草稿并按请求编号核查。", 500))
        res.headers["X-Request-ID"] = req.state.request_id
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Cache-Control"] = "private, no-store"
        res.headers["Referrer-Policy"] = "no-referrer"
        res.headers.setdefault("Content-Security-Policy", CSP)
        return res

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def ready():
        with store.transaction() as c:
            ok = bool(
                c.execute(
                    "SELECT 1 FROM alembic_version,projects WHERE version_num='0002_requirements' AND projects.id=1"
                ).fetchone()
            )
        response = JSONResponse({"status": "ready" if ok else "not_ready"}, status_code=200 if ok else 503)
        # Let the launcher distinguish its ready child from a different service on the same port.
        if ok and (nonce := os.environ.get("TM_BOARD_STARTUP_NONCE")):
            response.headers["X-TM-Board-Startup"] = nonce
        return response

    @app.get("/")
    def index():
        return FileResponse(STATIC / "board.html")

    @app.get("/requirements", include_in_schema=False)
    def requirements_page():
        return FileResponse(STATIC / "requirements.html")

    @app.get("/settings", include_in_schema=False)
    def settings_page():
        return FileResponse(STATIC / "settings.html")

    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")

    def reply(s):
        return Response(
            store.reply_bytes(s, token),
            media_type="application/json",
            headers={"ETag": f'"board-{s["revision"]}"'},
        )

    @app.get(PREFIX + "/board")
    def board(request: Request):
        rev, payload = store.board_bytes(
            token,
            request.headers.get("if-none-match"),
            request.headers.get("x-board-key"),
            request.headers.get("x-board-day"),
        )
        etag = f'"board-{rev}"'
        if payload is None:
            return Response(status_code=304, headers={"ETag": etag, "X-CSRF-Token": token})
        return Response(payload, media_type="application/json", headers={"ETag": etag})

    @app.post(PREFIX + "/requirements/export")
    async def requirements_export(request: Request):
        raw = await read_body(request)

        def build():
            selection = decode(raw)
            _, payload = store.board_bytes(token)
            return export_requirements(json.loads(payload), selection)

        return Response(
            await run_in_threadpool(build),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="requirements.xlsx"'},
        )

    @app.post(PREFIX + "/mutations")
    async def mutate(request: Request):
        rev, key = headers_for_write(request)
        raw = await read_body(request)
        board_key = request.headers.get("x-board-key")
        return await run_in_threadpool(
            lambda: reply(store.mutate(decode(raw), rev, key, board_key=board_key))
        )

    @app.post(PREFIX + "/deletions/preview")
    async def deletion_preview(request: Request):
        return await run_in_threadpool(preview_delete, await read_body(request))

    def preview_delete(raw):
        data = decode(raw)
        s = store.read()
        return {"revision": s["revision"], **deletion(s["data"], data.get("type"), data.get("id"))}

    @app.post(PREFIX + "/imports/preview")
    async def preview(request: Request):
        raw = await read_body(request)
        return await run_in_threadpool(preview_body, raw)

    def preview_body(raw):
        body = decode(raw)
        source = body["data"] if set(body) == {"data"} else body
        check(isinstance(source, dict), "$", "根须为对象")
        exported = source.get("exportedAt")
        new, warnings = normalize(source, owned=True)
        if store.testing:
            prefix_titles(new)
        sha = digest(raw)
        snap = store.read()
        old = snap["data"]
        rev = snap["revision"]

        if old.get("requirementPool") and not new.get("requirementPool"):
            count = len(old["requirementPool"]["items"])
            warnings.insert(0, f"此文件不含需求。确认替换将清除 {count} 条需求及其进展、关系，请先导出当前数据。")
        unchanged = json_equal(new, old)
        ticket = previews.put((rev, new, sha, exported))
        return {
            "token": ticket,
            "revision": rev,
            "expires_in": 600,
            "sha256": sha,
            "normalized_sha256": digest(new),
            "counts": counts(new),
            "warnings": warnings,
            "previous_counts": counts(old),
            "changes": import_changes(old, new) if rev and not unchanged else {},
            "requires_replace": rev > 0 and not unchanged,
            "unchanged": unchanged,
        }

    @app.post(PREFIX + "/imports/commit")
    async def commit_import(request: Request):
        rev, key = headers_for_write(request)
        return await run_in_threadpool(
            commit_body, await read_body(request), rev, key, request.headers.get("x-board-key")
        )

    def commit_body(raw, rev, key, board_key):
        body = decode(raw)
        expected, data, sha, exported = previews.get(body.get("token"))
        if rev != expected:
            raise BoardError("preview_stale", "看板版本与预览不符，请重新预检。", 412)
        return reply(
            store.import_board(
                data,
                expected,
                sha,
                replace=body.get("replace") is True,
                key=key,
                exported_at=exported,
                board_key=board_key,
            )
        )

    @app.get(PREFIX + "/exports/legacy.json")
    def export():
        return Response(
            content=export_bytes(store.export()),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="board-export.json"'},
        )

    from app.reminders import register
    from app.reports import install
    from app.deepseek_api import register_deepseek
    from app.update_api import register_updates

    from app.stakeholders import install as install_stakeholders

    install_stakeholders(app, PREFIX, store)
    register(app, store.path, lambda p: store.read() if p == 1 else None)
    install(app, store.path, store.read)
    env.register(app, PREFIX, read_body, name)
    register_updates(app, PREFIX, read_body)
    register_deepseek(app, PREFIX, read_body)
    from app.ai_api import install as install_analysis
    install_analysis(app, PREFIX, store, read_body)
    from app.knowledge_api import install as install_knowledge
    install_knowledge(app, PREFIX, store, read_body)
    from app.record_check_api import install as install_record_check
    install_record_check(app, PREFIX, store, read_body)
    from app.db_inspector import install as install_database_inspector

    install_database_inspector(app, PREFIX, store.path, token, read_body)
    from app.diagnostics import install as install_diagnostics

    install_diagnostics(app, PREFIX, store, name)

    def on_startup():
        try:
            from app.deepseek_usage import reconcile_inflight

            reconcile_inflight()
        except Exception:  # noqa: BLE001 - startup accounting check never blocks the board
            pass

    def on_shutdown():
        for name_ in ("cancel_analysis", "cancel_knowledge"):
            callback = getattr(app.state, name_, None)
            if callable(callback):
                try:
                    callback()
                except Exception:  # noqa: BLE001
                    pass
        runner = getattr(app.state, "background", None)
        if runner is not None and hasattr(runner, "shutdown"):
            try:
                runner.shutdown(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
        try:
            from app import vector_client

            vector_client.shutdown()
        except Exception:  # noqa: BLE001
            pass

    app.router.add_event_handler("startup", on_startup)
    app.router.add_event_handler("shutdown", on_shutdown)
    return app

"""Switch the entire local web service, including routes bound to a concrete SQLite path."""

import os
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.db import Store, _connect, _secure_path, backup_database, default_path, restore_check
from app.domain.checks import BoardError, check, decode
from app.platform_fs import require_private


def test_path(production):
    return production.with_suffix(".test" + production.suffix)


def clone_test(production):
    """Publish only a verified copy. Never overwrite an existing test workspace."""
    production = _secure_path(production, create=False)
    target = test_path(production)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=production.parent) as scratch:
        copy = Path(scratch) / target.name
        backup_database(production, copy)
        with closing(_connect(copy)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("""UPDATE records SET title='T'||coalesce(title,'')
                         WHERE kind IN ('task','risk','agenda') AND substr(coalesce(title,''),1,1)<>'T'""")
        restore_check(copy)
        os.link(copy, target)
    return target


def prefix_titles(data):
    for table in ("tasks", "risks", "agenda"):
        for row in data.get(table, []):
            add_prefix(row)


def add_prefix(row):
    title = row.get("title")
    if isinstance(title, str) and title.strip() and not title.startswith("T"):
        row["title"] = "T" + title


def prefix_commands(body):
    for op in body.get("ops", []) if isinstance(body.get("ops"), list) else []:
        if not isinstance(op, dict) or not isinstance(op.get("data"), dict):
            continue
        data = op["data"]
        if op.get("op") == "replace_board":
            for table in ("tasks", "risks", "agenda"):
                if not isinstance(data.get(table), list) or not all(
                    isinstance(r, dict) for r in data[table]
                ):
                    break
            else:
                prefix_titles(data)
        elif op.get("type") in ("task", "risk", "agenda"):
            add_prefix(data)


class Environments:
    def __init__(self, path, zone):
        self.production = Path(path or default_path()).expanduser().absolute()
        self.test = test_path(self.production)
        self.marker = self.production.with_name(self.production.name + ".environment")
        self.zone = zone
        self.lock = threading.Lock()
        self.pending = 0
        self.switching = False
        self.name = "production"
        if self.marker.exists() or self.marker.is_symlink():
            require_private(self.marker, directory=False)
            self.name = self.marker.read_text("ascii").strip()
            if self.name not in ("production", "test"):
                raise ValueError("数据库环境设置无效")
        self.active = None

    def build(self, name, initial=False):
        from app.main import _create_app

        testing = name == "test"
        path = self.test if testing else self.production
        if not initial or testing:
            if testing and not initial and not path.exists():
                clone_test(self.production)
            _secure_path(path, create=False)
            if testing and path.samefile(self.production):
                raise ValueError("测试库不能指向生产库")
            restore_check(path)
        store = Store(path, self.zone)
        store.testing = testing
        return _create_app(store, self, name)

    def switch(self, current, target):
        with self.lock:
            if current != self.name or self.switching or self.pending:
                raise BoardError("environment_busy", "环境已变化或请求尚未完成，请稍后重试。", 409)
            if current == target:
                return
            self.switching = True
        try:
            candidate = self.build(target)
            with tempfile.NamedTemporaryFile(dir=self.production.parent, delete=False) as temp:
                temp.write(target.encode("ascii"))
                temp.flush()
                os.fsync(temp.fileno())
            try:
                os.replace(temp.name, self.marker)
            finally:
                Path(temp.name).unlink(missing_ok=True)
            with self.lock:
                self.root.state.cancel_analysis()
                cancel_knowledge = getattr(self.root.state, "cancel_knowledge", None)
                if callable(cancel_knowledge):
                    cancel_knowledge()
                background = getattr(self.root.state, "background", None)
                if background is not None and hasattr(background, "cancel_kind"):
                    background.cancel_kind("ai")
                self.active = candidate
                self.name = target
                self.root.state = candidate.state
        except (ValueError, OSError) as exc:
            raise BoardError(
                "environment_unavailable", "目标库无法创建或校验失败，仍使用原环境。", 409
            ) from exc
        finally:
            with self.lock:
                self.switching = False

    def register(self, app, prefix, read_body, name):
        path = prefix + "/environment"

        @app.get(path)
        def status():
            return {"environment": name, "test_exists": self.test.is_file()}

        @app.post(path)
        async def change(request: Request):
            body = decode(await read_body(request))
            check(
                set(body) == {"environment"} and body["environment"] in ("production", "test"),
                "环境",
                "请选择生产或测试环境",
            )
            await run_in_threadpool(self.switch, name, body["environment"])
            return {"environment": body["environment"]}


class Dispatch:
    """Pin a request to one app. Old pages may not silently adopt another board's CSRF token."""

    def __init__(self, app, environments, prefix):
        self.app = app
        self.env = environments
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        env = self.env
        path = scope["path"]
        write = scope["method"] not in ("GET", "HEAD")
        pinned = path.startswith("/api/") and path != self.prefix + "/environment"
        with env.lock:
            name = env.name
            active = env.active or self.app
            busy = env.switching and pinned
            if pinned and not busy:
                env.pending += 1

        async def tagged(message):
            if message["type"] == "http.response.start":
                message["headers"].append((b"x-board-environment", name.encode()))
            await send(message)

        try:
            expected = dict(scope["headers"]).get(b"x-board-environment")
            reason = None
            if busy or (expected and expected != name.encode()):
                reason = "运行环境已切换，请保留草稿并刷新页面。"
            elif (
                name == "test"
                and write
                and (path.rstrip("/").endswith(("/mail", "/mail/send", "/reminders/smtp")))
            ):
                reason = "测试环境不允许发送邮件或更改共用 SMTP 设置。"
            if reason:
                return await JSONResponse(
                    {"error": {"code": "environment_conflict", "message": reason}}, 409
                )(scope, receive, tagged)
            await active(scope, receive, tagged)
        finally:
            if pinned and not busy:
                with env.lock:
                    env.pending -= 1

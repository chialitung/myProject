"""Local SMTP configuration."""


from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.domain.checks import decode

from .rules import ReminderError
from .smtp import save_smtp, smtp_status


def install(app, prefix, db_path):
    @app.get(prefix + "/smtp")
    def read_smtp(project_id: int):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        return smtp_status()

    @app.post(prefix + "/smtp")
    async def edit_smtp(project_id: int, request: Request):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 8192:
                raise HTTPException(413, "SMTP 配置不能超过 8 KiB。")
            raw.extend(chunk)
        try:
            return await run_in_threadpool(save_smtp, db_path, decode(raw))
        except ReminderError as exc:
            raise HTTPException(422, str(exc)) from None

"""Read-only pre-save checks and text parsing for new records."""

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app import record_check
from app.domain.checks import BoardError, decode

LIMIT = 64 * 1024


def install(app, prefix, store, read_body):
    def local_only(request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在本机使用", 403)
        if request.query_params:
            raise BoardError("format", "检查接口不接受查询参数", 422)

    async def read(request):
        local_only(request)
        length = request.headers.get("content-length")
        if length is not None and int(length) > LIMIT:
            raise BoardError("too_large", "请求过大", 413)
        return decode(await read_body(request))

    def handle(action, body):
        try:
            return action(store, body)
        except (KeyError, TypeError, ValueError):
            raise BoardError("format", "输入格式或类型无效，请核对字段和长度") from None

    @app.post(prefix + "/record-check")
    async def check_record(request: Request):
        body = await read(request)
        return await run_in_threadpool(lambda: handle(record_check.check, body))

    @app.post(prefix + "/record-check/parse")
    async def parse_record(request: Request):
        body = await read(request)
        return await run_in_threadpool(lambda: handle(record_check.parse, body))

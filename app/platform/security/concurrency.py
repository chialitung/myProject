"""If-Match optimistic concurrency parsing and verification."""

from __future__ import annotations

import re

from fastapi import Header

from app.errors import AppError
from app.domain_common import field_error

_REV_RE = re.compile(r'^(?:W/)?"?(?:rev-)?([0-9]+)"?$')


def parse_if_match(value: str | None) -> int:
    if value is None or not str(value).strip():
        raise AppError("precondition_required", "缺少 If-Match 请求头", 428)
    match = _REV_RE.match(str(value).strip())
    if not match:
        raise field_error("If-Match", "If-Match 格式无效", code="invalid_if_match", http_status=400)
    return int(match.group(1))


def verify_if_match(value: str | int | None, current_revision: int) -> int:
    parsed = value if type(value) is int else parse_if_match(value)  # type: ignore[arg-type]
    if parsed != current_revision:
        raise AppError(
            "revision_conflict",
            "数据已被修改，请刷新后重试",
            412,
            {"current_revision": current_revision},
        )
    return parsed


async def if_match_dependency(if_match: str | None = Header(default=None, alias="If-Match")) -> int:
    return parse_if_match(if_match)


require_if_match = if_match_dependency

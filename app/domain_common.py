"""Pure standard-library validation primitives shared by domain modules."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from app.errors import AppError

MAX_ID = 2**53 - 1
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20000

STAGE_NAMES = {
    "product": "产品设计",
    "ui": "UI设计",
    "fs": "FS编写",
    "dev": "开发实施",
    "st": "系统测试",
    "uat": "用户验收",
    "deploy": "部署上线",
}
STAGE_KEYS = tuple(STAGE_NAMES)


def ident(value: Any) -> bool:
    return type(value) is int and 0 < value <= MAX_ID


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def bool01(value: Any) -> bool:
    return isinstance(value, (bool, int)) and value in (0, 1) and (
        isinstance(value, bool) or type(value) is int
    )


def valid_date(value: Any, *, allow_empty: bool = True) -> bool:
    if allow_empty and value in (None, ""):
        return True
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def valid_creation(value: Any, *, allow_empty: bool = True) -> bool:
    if allow_empty and value in (None, ""):
        return True
    if not isinstance(value, str):
        return False
    if len(value) >= 11 and value[10:11] in ("T", " "):
        try:
            datetime.fromisoformat(value)
            return True
        except ValueError:
            return False
    return valid_date(value, allow_empty=False)


def json_equal(a: Any, b: Any) -> bool:
    if a is b:
        return True
    if type(a) is not type(b) or a != b:
        return False
    if isinstance(a, dict):
        return len(a) == len(b) and all(k in b and json_equal(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    return True


def field_error(
    field: str,
    message: str,
    *,
    code: str = "validation_error",
    http_status: int = 422,
    extra: dict | None = None,
) -> AppError:
    details: dict[str, Any] = {
        "field": field,
        "fields": [{"field": field, "code": code, "message": message}],
    }
    if extra:
        details.update(extra)
    return AppError(code, message, http_status, details)


def check_str_field(data: dict, field: str, *, path_prefix: str = "") -> None:
    if field in data and data[field] is not None and not isinstance(data[field], str):
        raise field_error(f"{path_prefix}{field}", "须为文字")


def check_date_field(data: dict, field: str, *, creation: bool = False) -> None:
    if field not in data or data[field] in (None, ""):
        return
    ok = valid_creation(data[field]) if creation else valid_date(data[field])
    if not ok:
        raise field_error(f"{field}", "日期必须是真实的 YYYY-MM-DD" if not creation else "无效的创建时间")


def check_range(a: Any, b: Any, field: str) -> None:
    if a and b and a > b:
        raise field_error(field, "开始日不能晚于结束日")


def clean_label(text: str) -> str:
    s = " ".join(text.split())
    return re.sub(
        r"\[([^\]]+)\]\([^)]+\)", r"\1", re.sub(r"(\*\*|__|~~|`)(.+?)\1", r"\2", s)
    )


_TITLE_BLOCK_PREFIX = re.compile(r"^(?:#{1,6}\s+|>\s*|[-+*]\s+|\d{1,3}[.)]\s+)")
_TITLE_BARE_HEADING = re.compile(r"#{1,6}")
_TITLE_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_TITLE_PAIRS = tuple(
    re.compile(p) for p in (r"\*\*(.+?)\*\*", r"__(.+?)__", r"~~(.+?)~~", r"`(.+?)`")
)
_TITLE_SINGLE_STAR = re.compile(r"(?<!\w)\*(?![\s.])([^*]+?)(?<!\s)\*(?!\w)")


def clean_title(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    lines: list[str] = []
    for line in re.split(r"\r\n|\r|\n", text):
        line = line.lstrip()
        while line:
            m = _TITLE_BLOCK_PREFIX.match(line)
            if m:
                line = line[m.end():].lstrip()
            elif _TITLE_BARE_HEADING.fullmatch(line):
                line = ""
            else:
                break
        lines.append(line)
    s = _TITLE_LINK.sub(r"\1", " ".join(lines))
    changed = True
    while changed:
        changed = False
        for pat in _TITLE_PAIRS:
            s, n = pat.subn(r"\1", s)
            if n:
                changed = True
    s = _TITLE_SINGLE_STAR.sub(r"\1", s)
    s = " ".join(s.split())
    return "" if not s or re.fullmatch(r"[*_~`#\s]+", s) else s


def label_for(kind: str, row: dict) -> str:
    if kind in ("module", "stage"):
        raw = row.get("name") or (STAGE_NAMES.get(str(row.get("stage_key")), "") if kind == "stage" else "")
    else:
        raw = row.get("title")
        if kind == "risk" and not nonempty(raw):
            desc = row.get("desc") or row.get("description") or ""
            raw = next((line for line in str(desc).splitlines() if line.strip()), "未命名风险点")
    if not isinstance(raw, str):
        raise field_error("target", "删除对象名称须为文字")
    return clean_label(raw) if kind in ("module", "stage") else clean_title(raw)


def parse_acknowledgements(acknowledgements: list | None) -> dict[tuple[str, int], Any]:
    if acknowledgements is None:
        return {}
    if not isinstance(acknowledgements, list):
        raise field_error("acknowledgements", "确认须为对象列表")
    out: dict[tuple[str, int], Any] = {}
    for i, ack in enumerate(acknowledgements):
        if not isinstance(ack, dict) or ack.get("type") not in ("module", "stage", "dependencies") or not ident(ack.get("id")):
            raise field_error(f"acknowledgements[{i}]", "请确认有效的对象及 ID")
        out[(ack["type"], ack["id"])] = ack.get("name")
    return out


def confirm_deletions(items: list[dict], acknowledgements: list | None) -> list[dict]:
    confirmed = parse_acknowledgements(acknowledgements)
    deleted_modules = {it["id"] for it in items if it["kind"] == "module"}
    missing: list[dict] = []
    accepted: list[dict] = []
    for it in items:
        kind, uid = it["kind"], it["id"]
        parent = it.get("parent_module_id")
        if kind == "stage" and (it.get("parent_deleted") or (parent is not None and parent in deleted_modules)):
            continue
        row = it.get("row") or it
        label = it.get("label") or label_for(kind, row)
        raw_name = row.get("name")
        raw_title = row.get("title") if isinstance(row.get("title"), str) else None
        got = confirmed.get((kind, uid))
        if got is None or got not in (label, raw_name, raw_title):
            missing.append({"type": kind, "id": uid, "name": label})
        else:
            accepted.append({"type": kind, "id": uid, "name": got})
    if missing:
        raise AppError(
            "confirm_deletion",
            "请确认删除影响并输入当前完整名称",
            409,
            {"confirmations": missing, "fields": missing},
        )
    return accepted


def decode_tags(raw: Any) -> list[str]:
    try:
        val = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(val, list):
        return []
    return [str(x) for x in val if isinstance(x, str)]

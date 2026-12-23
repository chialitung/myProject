"""Canonical JSON, minimal JSON-Schema checks and syntax-only JSON repair."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: type(v) is int,
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _enum_equal(a: Any, b: Any) -> bool:
    if type(a) is type(b):
        return a == b
    if (
        isinstance(a, (int, float))
        and not isinstance(a, bool)
        and isinstance(b, (int, float))
        and not isinstance(b, bool)
    ):
        return a == b
    return False


def validate_schema(value: Any, schema: dict | None, path: str = "$") -> list[str]:
    if not schema:
        return []
    errors: list[str] = []
    if "anyOf" in schema:
        branches = schema.get("anyOf") or []
        if not any(not validate_schema(value, b, path) for b in branches):
            errors.append(f"{path}: 不匹配任何允许的 schema 分支")
        return errors
    if "enum" in schema and not any(_enum_equal(value, ev) for ev in schema["enum"]):
        errors.append(f"{path}: 值不在封闭枚举内 ({value!r})")
        return errors

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(t in _TYPE_CHECKS and _TYPE_CHECKS[t](value) for t in types):
            errors.append(f"{path}: 类型应为 {types}，实际为 {type(value).__name__}")
            return errors

    if isinstance(value, dict):
        for req in schema.get("required") or []:
            if req not in value or value[req] is None and req not in (schema.get("nullable_required") or []):
                if req not in value:
                    errors.append(f"{path}.{req}: 缺少必填字段")
        props = schema.get("properties") or {}
        for key, subschema in props.items():
            if key in value and value[key] is not None:
                errors.extend(validate_schema(value[key], subschema, f"{path}.{key}"))
            elif key in value and subschema:
                subtypes = subschema.get("type")
                subtypes_l = subtypes if isinstance(subtypes, list) else ([subtypes] if subtypes else [])
                if "null" not in subtypes_l and "enum" not in subschema:
                    errors.extend(validate_schema(None, subschema, f"{path}.{key}"))
    elif isinstance(value, list):
        item_schema = schema.get("items")
        if item_schema:
            for idx, item in enumerate(value):
                errors.extend(validate_schema(item, item_schema, f"{path}[{idx}]"))
    return errors


def validate_root_structure(data: Any, schema: dict | None) -> list[str]:
    """Gateway-level root shape check; per-item rules belong to the adjudicator."""
    if not schema:
        return []
    if not isinstance(data, dict):
        return ["根节点须为 JSON 对象"]
    errors: list[str] = []
    for req in schema.get("required") or []:
        if req not in data:
            errors.append(f"缺少顶层字段 {req}")
    props = schema.get("properties") or {}
    for key, subschema in props.items():
        if key not in data or not subschema:
            continue
        val = data[key]
        expected = subschema.get("type")
        if expected:
            types = expected if isinstance(expected, list) else [expected]
            if not any(t in _TYPE_CHECKS and _TYPE_CHECKS[t](val) for t in types):
                errors.append(f"顶层字段 {key} 类型不符合根约束")
    return errors


_FENCE_RE = re.compile(r"```(?:json|JSON)?[ \t]*\r?\n?(.*?)```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _try_json_candidate(text: str) -> dict | None:
    candidates = [text, _TRAILING_COMMA_RE.sub(r"\1", text)]
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list):
            return {"items": obj}
    return None


def _first_balanced_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def parse_llm_json(raw_text: str) -> tuple[dict, bool]:
    """Return (data, repaired_syntax_only). Raises ValueError when no JSON object exists."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("模型返回为空")
    stripped = raw_text.strip()
    try:
        direct = json.loads(stripped)
        if isinstance(direct, dict):
            return direct, False
        if isinstance(direct, list):
            return {"items": direct}, True
    except ValueError:
        pass

    for match in _FENCE_RE.finditer(raw_text):
        inner = match.group(1).strip()
        obj = _try_json_candidate(inner)
        if obj is not None:
            return obj, True

    balanced = _first_balanced_object(raw_text)
    if balanced is not None:
        obj = _try_json_candidate(balanced)
        if obj is not None:
            return obj, True

    obj = _try_json_candidate(stripped)
    if obj is not None:
        return obj, True
    raise ValueError("模型输出中未找到合法 JSON 对象")

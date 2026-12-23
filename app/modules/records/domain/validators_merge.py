"""Deep-merge helper for patch validation."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from app.domain_common import field_error


def merge_patch(prev: dict | None, data: Mapping[str, Any]) -> dict:
    if not isinstance(data, Mapping):
        raise field_error("$", "须为对象")
    base = deepcopy(prev) if prev is not None else {}
    base.update(deepcopy(dict(data)))
    if prev is not None and "id" in data and data["id"] != prev.get("id"):
        raise field_error("id", "不能更改记录 ID")
    return base

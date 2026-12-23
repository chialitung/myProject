"""Deletion name confirmation and retired ID guards for records/modules/stages."""

from __future__ import annotations

from app.domain_common import confirm_deletions, label_for
from app.errors import AppError


def confirm_deletion_for_targets(targets: list[dict], acknowledgements: list | None) -> list[dict]:
    return confirm_deletions(targets, acknowledgements)


def assert_id_not_retired(kind: str, entity_id: int, tombstones) -> None:
    items = tombstones.items() if isinstance(tombstones, dict) else tombstones
    for item in items:
        if isinstance(tombstones, dict):
            key = item[0]
            if key == (kind, entity_id) or key == entity_id:
                raise AppError("retired_id", "不能复用已删除的 ID", 409, {"kind": kind, "id": entity_id})
        elif isinstance(item, dict):
            if item.get("kind") == kind and item.get("entity_id", item.get("id")) == entity_id:
                raise AppError("retired_id", "不能复用已删除的 ID", 409, {"kind": kind, "id": entity_id})
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            if tuple(item) == (kind, entity_id):
                raise AppError("retired_id", "不能复用已删除的 ID", 409, {"kind": kind, "id": entity_id})


__all__ = [
    "assert_id_not_retired",
    "confirm_deletion_for_targets",
    "confirm_deletions",
    "label_for",
]

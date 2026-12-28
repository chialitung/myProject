"""Requirement pool command services running inside an open UnitOfWork."""

from __future__ import annotations

from datetime import UTC, datetime

from app.domain_common import field_error
from app.errors import AppError
from app.modules.requirements import queries as rq
from app.modules.requirements.domain import validate_item, validate_pool
from app.modules.requirements.infrastructure import repository as repo


def _now() -> str:
    return datetime.now(UTC).isoformat()


def assign_requirements(uow, ids, module_id) -> None:
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
        raise field_error("ids", "请选择不重复的待归类需求")
    if type(module_id) is not int or not uow.conn.execute(
        "SELECT 1 FROM modules WHERE id=? AND deleted=0 AND archived=0", (module_id,)
    ).fetchone():
        raise field_error("module_id", "请选择有效的所属模块")
    now = _now()
    for uid in ids:
        before = rq.get_requirement(uow.conn, uid)
        if before is None or before["module_id"] is not None:
            raise field_error("ids", "需求不存在或已归类，请刷新后重试")
        after = {**before, "module_id": module_id}
        repo.update_requirement(uow, after, now)
        uow.add_audit("save_requirement", "requirement", uid, before, after)
    uow.add_outbox("requirement.changed", {"ids": ids, "create": False})


def save_requirement(
    uow,
    item: dict,
    links: list,
    create: bool,
    expected_revision_check: bool = True,
) -> dict:
    """Save one requirement and replace the FULL pool link set with ``links``.

    Links semantics (matching 1.0 pool replacement, simplified for 2.0 callers):
    callers always pass the complete ``requirement_links`` list (not just edges touching
    this item). The whole pool (all items + proposed full link set) is validated before
    any write, then ``requirement_links`` is replaced atomically. ``links`` order is
    preserved on read-back. Returns the saved full item including ``progress``.
    """
    if not isinstance(item, dict) or not isinstance(links, list) or type(create) is not bool:
        raise field_error("item", "保存内容无效")

    existing = rq.get_requirement(uow.conn, item.get("id")) if isinstance(item.get("id"), str) else None
    if expected_revision_check:
        if create and existing is not None:
            raise AppError("requirement_exists", "需求已存在，请重新加载", 409, {"id": item.get("id")})
        if not create and existing is None:
            raise AppError("not_found", "需求不存在", 404, {"id": item.get("id")})
    elif not create and existing is None:
        raise AppError("not_found", "需求不存在", 404, {"id": item.get("id")})

    active_ids = {int(r[0]) for r in uow.conn.execute("SELECT id FROM modules WHERE deleted = 0").fetchall()}
    allowed_ids = set(active_ids)
    if existing is not None and not create and existing["module_id"] is not None:
        allowed_ids.add(int(existing["module_id"]))
    clean_item = validate_item(item, prev=existing, create=create, module_ids=allowed_ids)

    pool_items = [
        clean_item if r["id"] == clean_item["id"] else r
        for r in rq.list_requirements(uow.conn)
    ]
    if create:
        pool_items.append(clean_item)
    pool_module_ids = active_ids | {int(r["module_id"]) for r in pool_items if r["module_id"] is not None}
    checked = validate_pool(pool_items, links, pool_module_ids)

    now = _now()
    if create:
        repo.insert_requirement(uow, clean_item, now)
    else:
        repo.update_requirement(uow, clean_item, now)
    repo.replace_progress(uow, clean_item["id"], clean_item["progress"])
    repo.replace_all_links(uow, checked["links"])

    saved = rq.get_requirement(uow.conn, clean_item["id"])
    uow.add_audit("save_requirement" if not create else "create_requirement", "requirement", clean_item["id"], existing, saved)
    uow.add_outbox("requirement.changed", {"ids": [clean_item["id"]], "create": create})
    return saved


def delete_requirement(uow, requirement_id: str) -> dict:
    if not isinstance(requirement_id, str):
        raise field_error("id", "需求编号须为字符串")
    existing = rq.get_requirement(uow.conn, requirement_id)
    if existing is None:
        raise AppError("not_found", "需求不存在", 404)
    uow.execute("DELETE FROM requirements WHERE id = ?", (requirement_id,))
    uow.add_audit("delete_requirement", "requirement", requirement_id, existing, None)
    uow.add_outbox("requirement.changed", {"ids": [requirement_id], "deleted": True})
    return {"id": requirement_id, "deleted": True}

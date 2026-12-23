"""Workspace deletion confirmation and cascade impact helpers (pure)."""

from __future__ import annotations

from app.domain_common import confirm_deletions, label_for

__all__ = ["confirm_deletions", "label_for", "deletion_plan", "validate_delete"]


def _index(rows) -> dict[int, dict]:
    if isinstance(rows, dict):
        return {int(k): v for k, v in rows.items()}
    return {int(r["id"]): r for r in (rows or [])}


def deletion_plan(before: dict, kind: str, target_id: int) -> dict:
    modules = _index(before.get("modules"))
    stages = _index(before.get("stages"))
    if kind == "module":
        removed_modules = {target_id} if target_id in modules else set()
    elif kind == "stage":
        removed_modules = set()
    else:
        raise KeyError(f"不支持的删除类型: {kind}")

    removed_stages = {
        sid for sid, s in stages.items() if s.get("module_id") in removed_modules
    }
    if kind == "stage":
        removed_stages.add(target_id)

    removed_records: dict[str, set[int]] = {"task": set(), "risk": set(), "agenda": set()}
    records = before.get("records")
    if records is not None:
        seq = records.values() if isinstance(records, dict) else records
        for r in seq:
            k = r.get("kind")
            sid, mid = r.get("stage_id"), r.get("module_id")
            if k in removed_records and (sid in removed_stages or mid in removed_modules):
                removed_records[k].add(r["id"])
    else:
        for k, table_key in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
            for r in before.get(table_key, []) or []:
                if r.get("stage_id") in removed_stages or r.get("module_id") in removed_modules:
                    removed_records[k].add(r["id"])

    items: list[dict] = [
        {"kind": "module", "id": uid, "row": modules[uid], "parent_module_id": None}
        for uid in sorted(removed_modules)
    ] + [
        {
            "kind": "stage",
            "id": uid,
            "row": stages[uid],
            "parent_module_id": stages[uid].get("module_id"),
            "parent_deleted": stages[uid].get("module_id") in removed_modules,
        }
        for uid in sorted(removed_stages)
    ]
    tombstones = (
        [{"kind": "module", "entity_id": uid, "label": label_for("module", modules[uid])} for uid in sorted(removed_modules)]
        + [{"kind": "stage", "entity_id": uid, "label": label_for("stage", stages[uid])} for uid in sorted(removed_stages)]
        + [
            {"kind": k, "entity_id": uid, "label": ""}
            for k, ids in removed_records.items() for uid in sorted(ids)
        ]
    )
    return {
        "items": items,
        "modules": sorted(removed_modules),
        "stages": sorted(removed_stages),
        "records": {k: sorted(v) for k, v in removed_records.items()},
        "tombstones": tombstones,
    }


def validate_delete(
    before: dict, kind: str, target_id: int, acknowledgements: list | None = None
) -> dict:
    plan = deletion_plan(before, kind, target_id)
    plan["confirmed"] = confirm_deletions(plan["items"], acknowledgements)
    return plan

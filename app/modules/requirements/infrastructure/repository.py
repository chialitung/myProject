"""SQL writes for requirement pool persistence."""

from __future__ import annotations

from app.domain_common import clean_title


def insert_requirement(uow, item: dict, now: str) -> None:
    uow.execute(
        "INSERT INTO requirements (id, module_id, title, requester, proposed_at, description, "
        "status, version, reason, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            item["id"], item["module_id"], clean_title(item["title"]), item["requester"],
            item["proposed_at"], item["description"], item["status"],
            item["version"], item["reason"], now,
        ),
    )


def update_requirement(uow, item: dict, now: str) -> None:
    uow.execute(
        "UPDATE requirements SET module_id = ?, title = ?, requester = ?, proposed_at = ?, "
        "description = ?, status = ?, version = ?, reason = ?, updated_at = ? WHERE id = ?",
        (
            item["module_id"], clean_title(item["title"]), item["requester"], item["proposed_at"],
            item["description"], item["status"], item["version"], item["reason"],
            now, item["id"],
        ),
    )


def replace_progress(uow, requirement_id: str, entries: list[dict]) -> None:
    uow.execute("DELETE FROM requirement_progress WHERE requirement_id = ?", (requirement_id,))
    for seq, entry in enumerate(entries, start=1):
        uow.execute(
            "INSERT INTO requirement_progress (requirement_id, seq, id, entry_date, body) "
            "VALUES (?, ?, ?, ?, ?)",
            (requirement_id, seq, entry["id"], entry["date"], entry["body"]),
        )


def replace_all_links(uow, links: list[dict]) -> None:
    uow.execute("DELETE FROM requirement_links")
    for edge in links:
        uow.execute(
            "INSERT INTO requirement_links (src_id, dst_id, type) VALUES (?, ?, ?)",
            (edge["from"], edge["to"], edge["type"]),
        )

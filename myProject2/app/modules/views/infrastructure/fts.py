"""FTS5 index synchronization helpers for record_fts (rowid == records.id)."""

from __future__ import annotations


def sync_record_fts(executor, record_id: int, title: str, body: str = "", owner: str = "", kind: str = "task") -> None:
    executor.execute("DELETE FROM record_fts WHERE rowid = ?", (record_id,))
    executor.execute(
        "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)",
        (record_id, title or "", body or "", owner or "", kind),
    )


def delete_record_fts(executor, ids: list[int]) -> None:
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        marks = ",".join("?" for _ in chunk)
        executor.execute(f"DELETE FROM record_fts WHERE rowid IN ({marks})", tuple(chunk))

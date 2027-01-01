"""Public QA index entry points for file versions and combined synchronisation."""

from __future__ import annotations

from typing import Any

from app.modules.knowledge import entity_sync
from app.modules.knowledge.index_store import utc_now
from app.modules.knowledge.index_writer import (
    delete_docs_by_ids,
    delete_vectors_for_chunks,
    encode_chunks_to_store,
    upsert_doc_row_tx,
    write_doc_chunks_tx,
)
from app.modules.knowledge.version_index import (
    delete_version_docs,
    sync_versions,
    version_doc_id,
    version_in_scope,
)

__all__ = [
    "delete_docs_by_ids", "delete_vectors_for_chunks", "delete_version_docs", "encode_chunks_to_store",
    "sync_qa_index", "sync_versions", "upsert_doc_row_tx", "utc_now", "version_doc_id",
    "version_in_scope", "write_doc_chunks_tx",
]


def sync_qa_index(ctx: Any, full: bool = False, encode_vectors: bool = True) -> dict[str, Any]:
    ent_stats = entity_sync.sync_all_entities(ctx, encode_vectors=encode_vectors)
    file_stats = sync_versions(ctx, force=bool(full), encode_vectors=encode_vectors)
    return {
        "entities": ent_stats,
        "files": file_stats,
        "synced": int(ent_stats.get("synced", 0)) + int(file_stats.get("synced", 0)),
        "removed": int(ent_stats.get("removed", 0)) + int(file_stats.get("removed", 0)),
        "encoded_vectors": int(ent_stats.get("encoded_vectors", 0)) + int(file_stats.get("encoded_vectors", 0)),
    }

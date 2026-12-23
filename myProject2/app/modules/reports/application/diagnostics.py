"""Read-only runtime diagnostics service (never writes to the database)."""

from __future__ import annotations

import os
from pathlib import Path

from app.platform.db import engine
from app.platform.mail.mailer import load_smtp_config
from app.platform.sandbox import mount_info, posix_permissions_effective


def _table_exists(conn, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _count_by_status(conn, table: str) -> dict[str, int]:
    if not _table_exists(conn, table):
        return {}
    return {
        str(r[0]): int(r[1])
        for r in conn.execute(f"SELECT status, COUNT(*) FROM {table} GROUP BY status").fetchall()
    }


def collect_diagnostics(db_path: str | Path) -> tuple[dict, int]:
    resolved = Path(db_path).resolve()
    db_size = resolved.stat().st_size if resolved.exists() else 0
    with engine.connection(resolved, readonly=True) as conn:
        conn.execute("SELECT 1").fetchone()
        integrity_rows = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
        integrity_ok = integrity_rows == ["ok"]
        fk_count = sum(1 for _ in conn.execute("PRAGMA foreign_key_check"))
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
        schema_version = 0
        if _table_exists(conn, "schema_migrations"):
            schema_version = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
        rev = engine.current_revision(conn)

        queue_counts = _count_by_status(conn, "job_queue")
        delivery_counts = _count_by_status(conn, "reminder_deliveries")

        if _table_exists(conn, "ai_usage_ledger"):
            ledger_status = _count_by_status(conn, "ai_usage_ledger")
            ledger = {
                "available": True,
                "by_status": ledger_status,
                "reserved": ledger_status.get("reserved", 0),
                "unsettled": ledger_status.get("unsettled", 0),
                "unsettled_count": ledger_status.get("unsettled", 0),
            }
        else:
            ledger = {
                "available": False,
                "status": "not_configured",
                "by_status": {},
                "reserved": 0,
                "unsettled": 0,
                "unsettled_count": 0,
            }

        if _table_exists(conn, "knowledge_docs") and _table_exists(conn, "knowledge_chunks"):
            doc_count = int(conn.execute("SELECT COUNT(*) FROM knowledge_docs").fetchone()[0])
            chunk_count = int(conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0])
            meta: dict[str, str] = {}
            if _table_exists(conn, "knowledge_meta"):
                meta = {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM knowledge_meta").fetchall()}
            knowledge = {
                "status": "ready",
                "available": True,
                "doc_count": doc_count,
                "chunk_count": chunk_count,
                "knowledge_meta": meta,
                "active_generation": meta.get("active_generation"),
            }
        else:
            knowledge = {
                "status": "not_configured",
                "available": False,
                "doc_count": 0,
                "chunk_count": 0,
                "knowledge_meta": {},
                "active_generation": None,
            }

    sandbox_root = resolved.parent.parent if resolved.parent.name == "db" else resolved.parent / "sandbox_runtime"
    models_dir = sandbox_root / "models"
    vector_installed = bool(os.environ.get("TM_BOARD2_VECTOR_PYTHON")) or (
        models_dir.is_dir() and any(models_dir.iterdir())
    )
    vector = {
        "status": "ready" if vector_installed else "not_configured",
        "model_installed": vector_installed,
        "worker_status": "not_running",
        "circuit_breaker": "closed",
        "degraded": not vector_installed,
    }

    mp, fstype = mount_info(resolved)
    posix_eff = posix_permissions_effective(resolved)
    warnings: list[str] = []
    if not posix_eff:
        warnings.append(
            "当前数据库目录所在文件系统不支持 POSIX 0600 权限位，私有文件权限位依赖 FUSE/挂载策略，请确保目录访问受控"
        )
    if not integrity_ok:
        warnings.append("数据库 integrity_check 未通过，请立即备份并检查")

    smtp_cfg = load_smtp_config(resolved)
    data = {
        "database": {
            "file_name": resolved.name,
            "size_bytes": db_size,
            "db_size_bytes": db_size,
            "page_size": page_size,
            "page_count": page_count,
            "journal_mode": journal_mode,
            "schema_version": schema_version,
            "integrity_check": "ok" if integrity_ok else integrity_rows[:20],
            "integrity_ok": integrity_ok,
            "foreign_key_violations": fk_count,
            "foreign_key_check_count": fk_count,
            "revision": rev,
        },
        "job_queue": {"by_status": queue_counts, "counts": queue_counts},
        "reminder_deliveries": {"by_status": delivery_counts, "counts": delivery_counts},
        "ai_usage": ledger,
        "ai_usage_ledger": ledger,
        "knowledge": knowledge,
        "vector": vector,
        "filesystem": {
            "mount_point": mp,
            "fstype": fstype,
            "is_fuse": fstype.lower().startswith("fuse"),
            "posix_permissions_effective": posix_eff,
        },
        "posix_permissions_effective": posix_eff,
        "smtp_configured": bool(smtp_cfg.get("host")),
        "warnings": warnings,
    }
    return data, rev

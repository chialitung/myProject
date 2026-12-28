"""Local zero-egress pre-save check: domain issues + FTS similar-title duplicates."""

from __future__ import annotations

import sqlite3
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.records.domain import validate_record
from app.modules.records.infrastructure.query import escape_like, fts_query_expr
from app.modules.records.infrastructure.repository import (
    RECORD_KINDS,
    DbRecordContext,
    business_date_of,
    normalize_changes,
)
from app.platform.db import engine


def _similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _recall_candidates(conn: sqlite3.Connection, kind: str, title: str) -> list[dict]:
    if len(title) >= 3:
        try:
            rows = conn.execute(
                "SELECT r.id, r.kind, r.title, r.module_id FROM record_fts "
                "JOIN records r ON r.id = record_fts.rowid "
                "WHERE record_fts MATCH ? ORDER BY bm25(record_fts) LIMIT 16",
                (fts_query_expr(title),),
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError:
            pass
    rows = conn.execute(
        "SELECT id, kind, title, module_id FROM records WHERE title LIKE ? ESCAPE '\\' LIMIT 16",
        (f"%{escape_like(title)}%",),
    ).fetchall()
    return [dict(r) for r in rows]


def local_precheck(
    db_path: str | Path,
    kind: str,
    candidate: dict,
    exclude_id: int | None = None,
) -> dict:
    return _precheck(db_path, kind, candidate, exclude_id, defer_assignment=False)


def precheck_import(db_path, kind, candidate, exclude_id=None) -> dict:
    return _precheck(db_path, kind, candidate, exclude_id, defer_assignment=True)


def _precheck(
    db_path: str | Path, kind: str, candidate: dict, exclude_id: int | None, *, defer_assignment: bool,
) -> dict:
    start = time.perf_counter()
    issues: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []

    if kind not in RECORD_KINDS:
        issues.append({
            "field": "kind", "severity": "error", "code": "validation_error",
            "message": "记录类型须为 task、risk 或 agenda",
        })
        return {
            "issues": issues,
            "duplicates": [],
            "can_save": False,
            "check_ms": round((time.perf_counter() - start) * 1000.0, 3),
        }
    if not isinstance(candidate, dict):
        issues.append({
            "field": "$", "severity": "error", "code": "validation_error",
            "message": "候选记录须为对象",
        })
        return {
            "issues": issues,
            "duplicates": [],
            "can_save": False,
            "check_ms": round((time.perf_counter() - start) * 1000.0, 3),
        }

    with engine.connection(db_path, readonly=True) as conn:
        link_task_id = exclude_id if type(exclude_id) is int else candidate.get("id")
        out_links: list[dict] = []
        if type(link_task_id) is int:
            out_links = [
                dict(r) for r in conn.execute(
                    "SELECT src_kind, src_id, dst_kind, dst_id, type FROM record_links "
                    "WHERE src_kind = 'task' AND src_id = ?",
                    (link_task_id,),
                )
            ]
        rctx = DbRecordContext(conn, links=out_links)
        try:
            validate_record(
                kind,
                normalize_changes(kind, candidate),
                prev=None, defer_assignment=defer_assignment,
                ctx=rctx,
                business_date=business_date_of(conn),
            )
        except AppError as exc:
            sev = "warning" if exc.code in ("unfinished_dependencies", "confirm_deletion") else "error"
            fields = None
            if isinstance(exc.details, dict) and isinstance(exc.details.get("fields"), list):
                fields = exc.details["fields"]
            if fields:
                for f in fields:
                    if isinstance(f, dict):
                        issues.append({
                            "field": str(f.get("field") or exc.field or ""),
                            "severity": sev,
                            "code": str(f.get("code") or exc.code),
                            "message": str(f.get("message") or exc.message),
                        })
            else:
                issues.append({
                    "field": exc.field or "",
                    "severity": sev,
                    "code": exc.code,
                    "message": exc.message,
                })

        title = str(candidate.get("title") or "").strip()
        exact_warning_added = False
        if title:
            rows = _recall_candidates(conn, kind, title)
            scored: list[tuple[float, dict]] = []
            for row in rows:
                if exclude_id is not None and row["id"] == exclude_id:
                    continue
                if candidate.get("id") is not None and row["id"] == candidate.get("id") and exclude_id is None:
                    continue
                other_title = str(row["title"] or "")
                score = _similarity(title, other_title)
                if score >= 0.55 or title == other_title:
                    scored.append((score, row))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["kind"] != kind, pair[1]["id"]))
            for score, row in scored[:8]:
                same_module = (
                    candidate.get("module_id") is not None
                    and candidate.get("module_id") == row["module_id"]
                )
                rounded = round(score, 3)
                if score >= 0.999:
                    reason = "标题完全相同" + ("，同模块" if same_module else "")
                    if not exact_warning_added:
                        issues.append({
                            "field": "title",
                            "severity": "warning",
                            "code": "duplicate_title",
                            "message": "存在同名记录，请确认是否重复",
                        })
                        exact_warning_added = True
                else:
                    reason = f"标题相似 {int(round(score * 100))}%" + ("，同模块" if same_module else "")
                duplicates.append({
                    "kind": row["kind"],
                    "id": int(row["id"]),
                    "title": row["title"],
                    "score": rounded,
                    "reason": reason,
                })

    can_save = not any(i["severity"] == "error" for i in issues)
    return {
        "issues": issues,
        "duplicates": duplicates,
        "can_save": can_save,
        "check_ms": round((time.perf_counter() - start) * 1000.0, 3),
    }

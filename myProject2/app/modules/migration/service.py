"""Migration orchestration: preview, apply inside UoW, offline atomic migration and verification."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.migration.from_backup import (
    canonical_sha256,
    detect_json_format,
    load_json_file,
    read_backup_snapshot,
    sha256_file,
    to_v2_snapshot,
    validate_backup_file,
)
from app.modules.migration.import_apply import (
    apply_plan_to_uow,
    current_with_replace_tombstones,
    load_current_state,
    plan_import,
)
from app.modules.views.infrastructure.export_repo import load_export_snapshot
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.migrate import backup_database, migrate, verify_database
from app.platform.db.uow import UnitOfWork
from app.platform.sandbox import resolve_checked


def summary_of(normalized: dict[str, Any]) -> dict[str, int]:
    pool = normalized.get("requirement_pool") or {}
    return {
        "modules": len(normalized.get("modules") or []),
        "stages": len(normalized.get("stages") or []),
        "tasks": len(normalized.get("tasks") or []),
        "risks": len(normalized.get("risks") or []),
        "agendas": len(normalized.get("agenda") or []),
        "links": len(normalized.get("record_links") or []),
        "requirements": len(pool.get("items") or []),
    }


def _current_meta(conn) -> list[tuple[str, int, str]]:
    return [(str(r[0]), int(r[1]), str(r[2] or "")) for r in conn.execute("SELECT kind, id, title FROM records").fetchall()]


def preview_import(
    db_path: str | Path,
    json_data: Any,
    mode: str = "merge",
    source_sha256: str | None = None,
) -> dict[str, Any]:
    from app.modules.migration.from_backup import validate_json_structure

    if mode not in ("merge", "replace"):
        raise AppError("validation_error", "mode 必须为 merge 或 replace", 422, {"field": "mode"})
    validate_json_structure(json_data)
    normalized = to_v2_snapshot(json_data, detect_json_format(json_data))
    sha = source_sha256 or normalized["source_sha256"]
    with engine.connection(db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        current = load_current_state(conn)

    plan_current = current_with_replace_tombstones(current) if mode == "replace" else current
    plan = plan_import(normalized, plan_current, mode)
    src_summary = summary_of(normalized)
    id_conflicts = sum(
        1 for m in normalized.get("modules") or []
        if isinstance(m.get("id"), int) and m["id"] in {x["id"] for x in current["modules"]}
    )
    return {
        "summary": src_summary,
        "source_sha256": sha,
        "mode": mode,
        "issues": plan["issues"],
        "planned_applied": plan["applied_preview"],
        "reused": plan["reused"],
        "conflicts": {
            "existing_module_ids": id_conflicts,
            "name_matches": sum(1 for c in plan["conflicts"] if c["type"] == "module_name"),
            "detail": plan["conflicts"][:200],
        },
        "revision": rev,
    }


def run_import_in_uow(
    uow: UnitOfWork,
    json_data: dict[str, Any],
    mode: str,
    source_sha256: str | None = None,
) -> dict[str, Any]:
    normalized = to_v2_snapshot(json_data, detect_json_format(json_data))
    current = load_current_state(uow.conn)
    plan_current = current_with_replace_tombstones(current) if mode == "replace" else current
    plan = plan_import(normalized, plan_current, mode)
    out = apply_plan_to_uow(uow, plan, current_meta=_current_meta(uow.conn))
    out["summary"] = summary_of(normalized)
    out["source_sha256"] = source_sha256 or normalized.get("source_sha256")
    return out


def _rec_proj(kind: str, d: dict) -> dict:
    def txt(v):
        return "" if v is None else str(v)

    base = {
        "id": d.get("id"), "kind": kind, "title": txt(d.get("title")), "status": d.get("status"),
        "module_id": d.get("module_id"), "stage_id": d.get("stage_id"), "owner": txt(d.get("owner")),
        "order_no": d.get("order_no"), "plan_start": d.get("plan_start"), "due_date": d.get("due_date"),
        "actual_date": d.get("actual_date"),
    }
    if kind == "task":
        base.update(detail=txt(d.get("detail")), result=txt(d.get("result")))
    elif kind == "risk":
        base.update(desc=txt(d.get("desc", d.get("description"))), action=txt(d.get("action")))
    else:
        base.update(
            agenda_type=d.get("agenda_type") or d.get("type"),
            detail=txt(d.get("detail")), conclusion=txt(d.get("conclusion")), done_date=d.get("done_date"),
        )
    prog = sorted(
        (
            {"id": p.get("id"), "date": txt(p.get("date")), "body": txt(p.get("body"))}
            for p in (d.get("progress") or [])
        ),
        key=lambda x: str(x["id"]),
    )
    base["progress"] = prog
    return base


def _expected_digests(plan: dict[str, Any]) -> dict[str, str]:
    mods = [
        {"id": m["id"], "name": m["name"], "code": m.get("code") or "", "order_no": m.get("order_no", 0)}
        for m in plan["module_inserts"]
    ]
    stages = [
        {
            "id": s["id"], "module_id": s["module_id"], "stage_key": s["stage_key"], "name": s["name"],
            "status": s["status"], "plan_start": s.get("plan_start"), "plan_end": s.get("plan_end"),
            "progress": float(s["progress"]),
        }
        for s in plan["stage_inserts"]
    ]
    out = {
        "modules": canonical_sha256(sorted(mods, key=lambda x: x["id"])),
        "stages": canonical_sha256(sorted(stages, key=lambda x: x["id"])),
    }
    for kind, table in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
        rows = [_rec_proj(kind, r["data"]) for r in plan["record_inserts"] if r["kind"] == kind]
        out[table] = canonical_sha256(sorted(rows, key=lambda x: x["id"]))
    return out


def _actual_digests(snap: dict[str, Any]) -> dict[str, str]:
    mods = [
        {"id": m["id"], "name": m["name"], "code": m.get("code") or "", "order_no": m.get("order_no", 0)}
        for m in snap["modules"]
    ]
    stages = [
        {
            "id": s["id"], "module_id": s["module_id"], "stage_key": s["stage_key"], "name": s["name"],
            "status": s["status"], "plan_start": s.get("plan_start"), "plan_end": s.get("plan_end"),
            "progress": float(s["progress"]),
        }
        for s in snap["stages"]
    ]
    out = {
        "modules": canonical_sha256(sorted(mods, key=lambda x: x["id"])),
        "stages": canonical_sha256(sorted(stages, key=lambda x: x["id"])),
    }
    for kind, table in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda")):
        rows = [_rec_proj(kind, r) for r in snap[table]]
        out[table] = canonical_sha256(sorted(rows, key=lambda x: x["id"]))
    return out


def _cleanup_sqlite_files(path: Path) -> None:
    for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            if p.exists() and not p.is_symlink():
                p.unlink()
        except OSError:
            pass


def verify_migrated_target(
    tmp_db: Path,
    plan: dict[str, Any],
    source_summary: dict[str, int],
    source_progress_count: int,
) -> dict[str, Any]:
    fk_rows: list = []
    integrity = ""
    table_counts: dict[str, int] = {}
    orphan_links = -1
    rev = 0
    snap: dict[str, Any] | None = None
    progress_rows = 0
    req_progress_rows = 0

    ro = sqlite3.connect(f"{tmp_db.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        integrity = ro.execute("PRAGMA integrity_check").fetchone()[0]
        fk_rows = ro.execute("PRAGMA foreign_key_check").fetchall()
        orphan_links = int(ro.execute(
            "SELECT COUNT(*) FROM record_links l "
            "LEFT JOIN records s ON s.id = l.src_id AND s.kind = l.src_kind "
            "LEFT JOIN records d ON d.id = l.dst_id AND d.kind = l.dst_kind "
            "WHERE s.id IS NULL OR d.id IS NULL"
        ).fetchone()[0])
        for t in ("modules", "stages", "records", "record_links", "requirements", "progress_entries", "requirement_progress"):
            table_counts[t] = int(ro.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        rev = int(engine.current_revision(ro))
        snap = load_export_snapshot(ro, rev)
    finally:
        ro.close()

    id_alloc_ok = True
    id_alloc_min: dict[str, int] = {}
    rc = engine.connect(tmp_db, readonly=True)
    try:
        for pool, tbl in (("module", "modules"), ("stage", "stages"), ("record", "records")):
            row = rc.execute("SELECT next_id FROM id_alloc WHERE kind = ?", (pool,)).fetchone()
            nxt = int(row[0]) if row else 0
            mx = int(rc.execute(f"SELECT COALESCE(MAX(id), 0) FROM {tbl}").fetchone()[0] or 0)
            id_alloc_min[pool] = nxt
            if nxt <= mx:
                id_alloc_ok = False
    finally:
        rc.close()

    prog_count = sum(len(r["data"].get("progress") or []) for r in plan["record_inserts"])
    req_prog_expected = sum(len(it.get("progress") or []) for it in plan["req_items"])
    source_by_key = {
        "modules": source_summary["modules"],
        "stages": source_summary["stages"],
        "tasks": source_summary["tasks"],
        "risks": source_summary["risks"],
        "agendas": source_summary["agendas"],
        "links": source_summary["links"],
        "requirements": source_summary["requirements"],
    }
    imported = plan["applied_preview"]
    comparison: dict[str, dict[str, int | bool]] = {}
    counts_ok = True
    for key, src_n in source_by_key.items():
        imp = int(imported.get(key, 0))
        excl = int(src_n) - imp
        ok = (imp + excl == src_n) and (excl >= 0)
        if not ok:
            counts_ok = False
        comparison[key] = {"source": src_n, "imported": imp, "excluded": excl, "ok": ok}

    target_rows_ok = (
        table_counts.get("modules") == imported["modules"]
        and table_counts.get("stages") == imported["stages"]
        and table_counts.get("records") == imported["tasks"] + imported["risks"] + imported["agendas"]
        and table_counts.get("record_links") == imported["links"]
        and table_counts.get("requirements") == imported["requirements"]
        and table_counts.get("progress_entries") == prog_count
        and table_counts.get("requirement_progress") == req_prog_expected
    )

    expected_dig = _expected_digests(plan)
    actual_dig = _actual_digests(snap or {})
    digests = {
        k: {"expected_sha256": expected_dig[k], "actual_sha256": actual_dig[k], "match": expected_dig[k] == actual_dig[k]}
        for k in expected_dig
    }
    digest_match = all(v["match"] for v in digests.values())

    fk_ok = not fk_rows and integrity == "ok"
    orphans_ok = orphan_links == 0
    ok = all([fk_ok, orphans_ok, counts_ok, target_rows_ok, digest_match, id_alloc_ok])
    return {
        "ok": ok,
        "integrity_check": integrity,
        "foreign_key_errors": len(fk_rows),
        "foreign_key_ok": fk_ok,
        "orphan_links": orphan_links,
        "orphan_links_ok": orphans_ok,
        "counts_match": counts_ok and target_rows_ok,
        "source_vs_target": comparison,
        "target_table_rows": table_counts,
        "progress": {
            "source": source_progress_count, "expected_imported": prog_count,
            "target_rows": table_counts.get("progress_entries"),
            "requirement_progress_rows": table_counts.get("requirement_progress"),
            "progress_missing_date_rule": "历史进展缺少合法日期时保留原始字符串或空串写入 entry_date（列 NOT NULL），逐条记入 data_issues，不编造日期且不丢弃正文",
        },
        "canonical_sha256": digests,
        "canonical_digest_match": digest_match,
        "id_alloc_ok": id_alloc_ok,
        "id_alloc_next_id": id_alloc_min,
    }


def migrate_from_backup(
    *,
    from_backup: str | Path | None = None,
    from_json: str | Path | None = None,
    target: str | Path,
    execute: bool = False,
) -> dict[str, Any]:
    """Offline migration into <target>.importing-<pid>.sqlite3, verify, then atomic os.replace.

    Default is dry-run (no target write). Existing target is never modified on failure or dry-run.
    """
    if (from_backup is None) == (from_json is None):
        raise AppError("invalid_argument", "请且只需指定 --from-backup 或 --from-json 之一", 400)
    target_p = resolve_checked(target)
    if target_p.exists() and target_p.is_symlink():
        raise AppError("invalid_target", "目标数据库路径不能是符号链接", 400)
    target_sha_before = sha256_file(target_p) if target_p.is_file() else None

    source_kind: str
    source_name: str
    src_file_path: Path | None = None
    if from_backup is not None:
        src_resolved = validate_backup_file(from_backup)
        src_file_path = src_resolved
        if src_resolved == target_p:
            raise AppError("invalid_target", "目标路径不能与源备份文件相同", 400)
        board = read_backup_snapshot(src_resolved)
        source_kind = "sqlite_backup_v2" if board.get("_source_kind") == "v2_backup" else "sqlite_backup_v1"
        source_name = src_resolved.name
        source_sha = board.get("_source_sha256") or sha256_file(src_resolved)
        normalized = to_v2_snapshot(board, "v2" if source_kind == "sqlite_backup_v2" else "v1")
    else:
        obj, fmt, sha, fname = load_json_file(from_json)
        source_kind = "json_v1" if fmt == "v1" else "json_v2"
        source_name = fname
        source_sha = sha
        normalized = to_v2_snapshot(obj, fmt)

    src_summary = summary_of(normalized)
    src_progress_count = sum(
        len(r.get("progress") or []) for r in (normalized["tasks"] + normalized["risks"] + normalized["agenda"])
    )

    parent = target_p.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_db = parent / f"{target_p.name}.importing-{os.getpid()}.sqlite3"
    _cleanup_sqlite_files(tmp_db)

    report: dict[str, Any] = {
        "ok": False,
        "dry_run": not execute,
        "execute": execute,
        "target_written": False,
        "source": {
            "kind": source_kind, "file_name": source_name, "sha256": source_sha,
            "path_verified_offline": True,
        },
        "target": target_p.name,
        "id_map": {},
        "data_issues": [],
        "issues": [],
    }
    applied = False
    pre_backup: Path | None = None
    try:
        migrate(tmp_db)
        with engine.connection(tmp_db, readonly=True) as c0:
            current = load_current_state(c0)
        plan = plan_import(normalized, current, "fresh")
        with UnitOfWork(tmp_db, actor="migration", source="migrate-from-backup") as uow:
            out = apply_plan_to_uow(uow, plan, current_meta=[])
        report["id_map"] = out["id_map"]
        report["data_issues"] = out["issues"]
        report["issues"] = out["issues"]
        report["applied"] = out["applied"]
        report["summary_source"] = src_summary

        verification = verify_migrated_target(tmp_db, plan, src_summary, src_progress_count)
        report["verification"] = verification
        report["ok"] = bool(verification["ok"])

        if not report["ok"]:
            report["error"] = "迁移后完整性、外键、行数或摘要哈希校验未通过，已拒绝替换目标库"
        elif execute:
            if target_p.exists():
                bdir = paths_for_db(target_p).backups_dir
                stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
                pre_backup = bdir / f"pre-migrate-{stamp}.sqlite3"
                backup_database(target_p, dest=pre_backup)
                vrep = verify_database(pre_backup)
                if not vrep.get("ok"):
                    raise RuntimeError(f"既有目标库迁移前备份校验失败: {vrep}")
                report["pre_migrate_backup"] = pre_backup.name
            os.replace(tmp_db, target_p)
            applied = True
            report["target_written"] = True
            report["target_sha256_after"] = sha256_file(target_p)
        else:
            report["target_written"] = False
    except Exception as exc:
        report["ok"] = False
        report["target_written"] = False
        report["error"] = str(exc)[:500]
    finally:
        _cleanup_sqlite_files(tmp_db)
        target_sha_after = sha256_file(target_p) if target_p.is_file() else None
        report["target_sha256_before"] = target_sha_before
        report["target_sha256_after_check"] = target_sha_after
        report["existing_target_unchanged"] = (target_sha_before == target_sha_after) if not applied else None

    report["source_sha256_after"] = (
        sha256_file(src_file_path) if src_file_path is not None and src_file_path.is_file() else source_sha
    )
    report["source_unchanged"] = report["source_sha256_after"] == source_sha
    return report


import re
import secrets

from app.platform.sandbox import ensure_writable

BACKUP_NAME_RE = re.compile(r"^backup-[A-Za-z0-9-]+\.sqlite3$")


def summarize_id_map(id_map: dict[str, int]) -> dict[str, Any]:
    changed = 0
    for k, v in id_map.items():
        tail = k.rsplit(":", 1)[-1]
        if tail.lstrip("-").isdigit() and int(tail) != v:
            changed += 1
    return {"total": len(id_map), "remapped": changed, "sample": dict(list(id_map.items())[:50])}


def _new_backup_target(db_path: str | Path, filename: str) -> Path:
    bdir = paths_for_db(db_path).backups_dir
    dest = ensure_writable(bdir / filename, bdir)
    if dest.exists() or dest.is_symlink():
        raise AppError("conflict", "备份目标文件已存在", 409)
    return dest


def create_online_backup(db_path: str | Path) -> dict[str, Any]:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    filename = f"backup-{stamp}-{secrets.token_hex(4)}.sqlite3"
    dest = _new_backup_target(db_path, filename)
    backup_database(db_path, dest=dest)
    verify = verify_database(dest)
    if not verify.get("ok"):
        raise RuntimeError("在线备份完整性校验未通过")
    st = dest.stat()
    return {
        "backup_id": dest.stem,
        "file_name": dest.name,
        "size": st.st_size,
        "sha256": sha256_file(dest),
    }


def create_pre_import_backup(db_path: str | Path) -> tuple[str, str]:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    filename = f"pre-import-{stamp}-{secrets.token_hex(3)}.sqlite3"
    dest = _new_backup_target(db_path, filename)
    backup_database(db_path, dest=dest)
    verify = verify_database(dest)
    if not verify.get("ok"):
        raise RuntimeError("导入前自动备份校验未通过，已中止导入")
    return dest.name, sha256_file(dest)


def validate_backup_filename(file_name: Any) -> str:
    if (
        not isinstance(file_name, str)
        or not file_name
        or "/" in file_name
        or "\\" in file_name
        or ".." in file_name
        or "\x00" in file_name
        or not BACKUP_NAME_RE.fullmatch(file_name)
    ):
        raise AppError("bad_request", "非法备份文件名", 400)
    return file_name


def resolve_backup_file(db_path: str | Path, file_name: Any) -> Path:
    fname = validate_backup_filename(file_name)
    bdir = paths_for_db(db_path).backups_dir.resolve()
    candidate = bdir / fname
    if os.path.islink(candidate):
        raise AppError("not_found", "备份文件不存在", 404)
    resolved = candidate.resolve()
    if resolved.parent != bdir or candidate.is_symlink():
        raise AppError("not_found", "备份文件不存在", 404)
    if not resolved.is_file():
        raise AppError("not_found", "备份文件不存在", 404)
    if resolved.stat().st_nlink != 1:
        raise AppError("not_found", "备份文件不存在", 404)
    return resolved


def list_backups(db_path: str | Path) -> list[dict[str, Any]]:
    bdir = paths_for_db(db_path).backups_dir.resolve()
    items: list[dict[str, Any]] = []
    for p in sorted(bdir.iterdir(), key=lambda x: x.name, reverse=True):
        if not BACKUP_NAME_RE.fullmatch(p.name) or os.path.islink(p):
            continue
        if not p.is_file():
            continue
        st = p.stat()
        if st.st_nlink != 1:
            continue
        items.append({
            "file_name": p.name,
            "size": st.st_size,
            "sha256": sha256_file(p),
            "created_at": datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
        })
    return items


def restore_check_backup(db_path: str | Path, file_name: Any) -> dict[str, Any]:
    resolved = resolve_backup_file(db_path, file_name)
    try:
        rep = verify_database(resolved)
    except Exception as exc:
        return {"file_name": resolved.name, "ok": False, "integrity_check": "error", "error_type": type(exc).__name__}
    return {"file_name": resolved.name, **rep}

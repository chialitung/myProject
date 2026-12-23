"""Daily verified SQLite backup with count-based retention of successful backups."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.migrate import backup_database, current_version, verify_database
from app.platform.sandbox import ensure_private, resolve_checked

DAILY_NAME_RE = re.compile(r"^backup-(\d{4}-\d{2}-\d{2})\.sqlite3$")
DEFAULT_KEEP = 7


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _existing_daily_files(bdir: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for p in bdir.iterdir():
        m = DAILY_NAME_RE.fullmatch(p.name)
        if not m or p.is_symlink() or not p.is_file():
            continue
        day = m.group(1)
        try:
            if date.fromisoformat(day).isoformat() != day:
                continue
        except ValueError:
            continue
        st = p.stat()
        if st.st_nlink != 1:
            continue
        out.append((day, p))
    out.sort(key=lambda item: item[0], reverse=True)
    return out


def _prune_old_daily(bdir: Path, keep: int) -> list[str]:
    entries = _existing_daily_files(bdir)
    removed: list[str] = []
    for _, path in entries[keep:]:
        path.unlink(missing_ok=True)
        removed.append(path.name)
    return removed


def run_daily_backup(
    db_path: str | Path,
    *,
    keep: int = DEFAULT_KEEP,
    today: str | None = None,
) -> dict[str, Any]:
    if keep < 1:
        raise ValueError("保留份数须为正整数")
    day = today or date.today().isoformat()
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError(f"日期格式无效: {day}")

    src = resolve_checked(db_path)
    if not src.is_file():
        raise FileNotFoundError(f"数据库文件不存在: {src}")

    with engine.connection(src, readonly=True) as conn:
        source_schema_version = current_version(conn)

    bdir = paths_for_db(src).backups_dir.resolve()
    bdir.mkdir(parents=True, exist_ok=True)
    ensure_private(bdir, is_dir=True)
    target = bdir / f"backup-{day}.sqlite3"

    if target.exists() and not target.is_symlink() and target.is_file():
        try:
            existing_check: dict[str, Any] | None = verify_database(target)
        except Exception:
            existing_check = None
        if existing_check and existing_check.get("ok") and existing_check.get("schema_version") == source_schema_version:
            removed = _prune_old_daily(bdir, keep)
            st = target.stat()
            return {
                "ok": True,
                "action": "verified-existing",
                "skipped": True,
                "file": str(target),
                "file_name": target.name,
                "date": day,
                "size": st.st_size,
                "sha256": _sha256(target),
                "check": existing_check,
                "removed": removed,
                "kept": len(_existing_daily_files(bdir)),
                "keep": keep,
            }

    tmp = bdir / f".{target.name}.{os.getpid()}.tmp.sqlite3"
    if tmp.exists() or tmp.is_symlink():
        tmp.unlink()
    try:
        backup_database(src, dest=tmp)
        check = verify_database(tmp)
        if not check.get("ok") or check.get("schema_version") != source_schema_version:
            raise RuntimeError(f"每日备份校验未通过: {check}")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    ensure_private(target, is_dir=False)
    removed = _prune_old_daily(bdir, keep)
    st = target.stat()
    return {
        "ok": True,
        "action": "created",
        "skipped": False,
        "file": str(target),
        "file_name": target.name,
        "date": day,
        "size": st.st_size,
        "sha256": _sha256(target),
        "check": check,
        "removed": removed,
        "kept": len(_existing_daily_files(bdir)),
        "keep": keep,
    }

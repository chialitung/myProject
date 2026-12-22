"""Verified, date-based rotation for the production board, independent of web selection."""

import argparse
import os
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from app.db import _secure_path, backup_database, restore_check
from app.platform_fs import reject_windows_links, require_private

DAILY = re.compile(r"production-([0-9]{4}-[0-9]{2}-[0-9]{2})\.sqlite3")


def daily_backup(production: Path, *, today: date | None = None):
    source = _secure_path(production, create=False)
    if source.stem.lower().endswith(".test"):
        raise ValueError("每日生产备份不能使用测试库")
    today = today or date.today()
    folder = source.parent
    for component in ("backups", "daily" if source.name == "board.sqlite3" else f"{source.name}-daily"):
        folder = folder / component
        reject_windows_links(folder)
        folder.mkdir(mode=0o700, exist_ok=True)
        require_private(folder, directory=True)

    target = folder / f"production-{today.isoformat()}.sqlite3"
    if not target.exists():
        # A crash or failed restore check must never publish an incomplete snapshot.
        with TemporaryDirectory(dir=folder) as scratch:
            tmp = Path(scratch) / target.name
            backup_database(source, tmp)
            os.link(tmp, target)
    # Repeated runs reuse today's file, but must still verify it before pruning.
    require_private(target, directory=False)
    result = restore_check(target)
    cutoff = today - timedelta(days=6)
    removed = 0
    for file in folder.iterdir():
        match = DAILY.fullmatch(file.name)
        if not match:
            continue
        try:
            day = date.fromisoformat(match[1])
        except ValueError:
            continue
        if day < cutoff:
            require_private(file, directory=False)
            file.unlink()
            removed += 1
    return target, result["revision"], removed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生产库每日备份，保留当天和前六天")
    parser.add_argument("--db", type=Path, required=True, help="生产环境数据库路径")
    path, revision, removed = daily_backup(parser.parse_args().db)
    print(f"{path.name} 恢复校验通过，项目版本 {revision}，清理 {removed} 份过期备份")

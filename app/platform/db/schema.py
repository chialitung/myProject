"""Migration catalogue and version queries. No database creation or migration execution."""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MIGRATIONS_DIR = ROOT / "migrations" / "versions"


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    checksum: str
    path: Path
    module: Any


def discover(migrations_dir: str | Path | None = None) -> list[Migration]:
    directory = Path(migrations_dir) if migrations_dir is not None else DEFAULT_MIGRATIONS_DIR
    result: list[Migration] = []
    for path in sorted(directory.glob("v*.py")):
        stem = path.stem
        prefix = stem.split("_", 1)[0]
        if not (prefix.startswith("v") and prefix[1:].isdigit()):
            continue
        spec = importlib.util.spec_from_file_location(f"tm2_migration_{stem}", path)
        if spec is None or spec.loader is None:
            raise MigrationError(f"无法加载迁移文件: {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        ver = getattr(mod, "version", None)
        if type(ver) is not int or ver <= 0 or not callable(getattr(mod, "up", None)):
            raise MigrationError(f"迁移文件缺少合法 version/up: {path}")
        result.append(
            Migration(
                version=ver,
                name=str(getattr(mod, "name", stem)),
                checksum=hashlib.sha256(path.read_bytes()).hexdigest(),
                path=path,
                module=mod,
            )
        )
    result.sort(key=lambda m: m.version)
    if len({m.version for m in result}) != len(result):
        raise MigrationError("迁移版本号重复")
    return result


def latest_version(migrations_dir: str | Path | None = None) -> int:
    items = discover(migrations_dir)
    return items[-1].version if items else 0


def current_version(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not row:
        return 0
    val = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
    return int(val or 0)

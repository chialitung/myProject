"""Versioned SQLite migrations with SHA-256 checks and online pre-migration backups."""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.platform import sandbox
from app.platform.db import engine

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MIGRATIONS_DIR = ROOT / "migrations" / "versions"

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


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


def default_backup_dir(db_path: str | Path) -> Path:
    resolved = Path(db_path).resolve(strict=False)
    if resolved.parent.name == "db":
        return resolved.parent.parent / "backups"
    return resolved.parent / "backups"


def backup_database(
    db_path: str | Path,
    dest: str | Path | None = None,
    *,
    backup_dir: str | Path | None = None,
) -> Path:
    src_path = sandbox.assert_not_blacklisted(db_path)
    if dest is None:
        bdir = Path(backup_dir) if backup_dir is not None else default_backup_dir(src_path)
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        target_path = bdir / f"pre-migrate-{stamp}.sqlite3"
    else:
        target_path = sandbox.assert_not_blacklisted(dest)
        target_path.parent.mkdir(parents=True, exist_ok=True)
    sandbox.resolve_checked(target_path)
    src = engine.connect(src_path, readonly=True)
    try:
        dst = sqlite3.connect(str(target_path))
        try:
            src.backup(dst)
            check = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise MigrationError(f"备份完整性校验失败: {check}")
        finally:
            dst.close()
    finally:
        src.close()
    return target_path


def verify_database(path: str | Path) -> dict[str, Any]:
    p = sandbox.assert_not_blacklisted(path)
    conn = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        version = current_version(conn)
        return {
            "ok": integrity == "ok" and not fk,
            "integrity_check": integrity,
            "foreign_key_errors": len(fk),
            "schema_version": version,
        }
    finally:
        conn.close()


def migrate(
    db_path: str | Path,
    *,
    migrations_dir: str | Path | None = None,
    backup_dir: str | Path | None = None,
) -> int:
    p = sandbox.assert_not_blacklisted(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    sandbox.ensure_private(p.parent, is_dir=True)
    migrations = discover(migrations_dir)
    conn = engine.connect(p)
    try:
        conn.execute(SCHEMA_MIGRATIONS_DDL)
        applied = {
            int(r[0]): r[1]
            for r in conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
        }
        by_version = {m.version: m for m in migrations}
        for ver, checksum in applied.items():
            mig = by_version.get(ver)
            if mig is not None and mig.checksum != checksum:
                raise MigrationError(f"迁移 {ver} checksum 不匹配，拒绝启动")
            if mig is None and migrations and ver > migrations[-1].version:
                raise MigrationError(f"数据库版本 {ver} 高于当前代码已知迁移")

        pending = [m for m in migrations if m.version not in applied]
        if pending:
            user_tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if r[0] != "schema_migrations"
            ]
            current = current_version(conn)
            latest = migrations[-1].version if migrations else 0
            if current < latest and (user_tables or applied):
                backup_database(p, backup_dir=backup_dir)

        for mig in pending:
            fk_was_on = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
            fk_off = fk_was_on and bool(getattr(mig.module, "foreign_keys_off", False))
            if fk_off:
                conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("BEGIN IMMEDIATE")
            try:
                mig.module.up(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at) "
                    "VALUES (?, ?, ?, ?)",
                    (mig.version, mig.name, mig.checksum, datetime.now(UTC).isoformat()),
                )
                has_meta = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_meta'"
                ).fetchone()
                if has_meta:
                    conn.execute(
                        "UPDATE workspace_meta SET schema_version = ? WHERE id = 1", (mig.version,)
                    )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                if fk_off:
                    conn.execute("PRAGMA foreign_keys=ON")
                    if not bool(conn.execute("PRAGMA foreign_keys").fetchone()[0]):
                        raise MigrationError("迁移后恢复 foreign_keys 失败")
        return current_version(conn)
    finally:
        conn.close()

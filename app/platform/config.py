"""Runtime configuration for a single 2.0 AppContext."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.platform.sandbox import RUNTIME_DIR, ROOT

DEFAULT_PORT = 18765
FORBIDDEN_PORT = 8765


def default_db_path() -> Path:
    raw = os.environ.get("TM_BOARD2_DB")
    return Path(raw) if raw else RUNTIME_DIR / "db" / "board.sqlite3"


@dataclass(slots=True)
class AppConfig:
    db_path: Path
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    update_enabled: bool = False
    sse_heartbeat_seconds: float = 15.0
    outbox_poll_seconds: float = 0.2
    job_max_workers: int = 8
    job_ai_workers: int = 4

    @property
    def runtime_dir(self) -> Path:
        return RUNTIME_DIR

    @property
    def project_root(self) -> Path:
        return ROOT


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    root: Path
    db_dir: Path
    config_dir: Path
    backups_dir: Path
    models_dir: Path
    knowledge_dir: Path
    exports_dir: Path
    reports_dir: Path
    logs_dir: Path
    locks_dir: Path


def paths_for_db(db_path: str | Path) -> RuntimePaths:
    """Resolve isolated runtime subdirectories for a DB path (test-safe per-DB isolation)."""
    p = Path(db_path).resolve()
    if p.parent.name == "db":
        root = p.parent.parent
    else:
        root = p.parent / "sandbox_runtime"
    from app.platform.sandbox import ensure_private

    paths = RuntimePaths(
        root=root,
        db_dir=root / "db",
        config_dir=root / "config",
        backups_dir=root / "backups",
        models_dir=root / "models",
        knowledge_dir=root / "knowledge",
        exports_dir=root / "exports",
        reports_dir=root / "reports",
        logs_dir=root / "logs",
        locks_dir=root / "locks",
    )
    for field_name in paths.__dataclass_fields__:
        target = getattr(paths, field_name)
        target.mkdir(parents=True, exist_ok=True)
        ensure_private(target, is_dir=True)
    return paths

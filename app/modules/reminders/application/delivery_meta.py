"""Per-database delivery metadata shared by plan queries and mail delivery."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

from app.platform.config import paths_for_db
from app.platform.fs.atomic import atomic_write

_META_LOCK = threading.RLock()


def _meta_path(db_path) -> Path:
    return paths_for_db(db_path).config_dir / "delivery_meta.json"


def read_delivery_meta(db_path) -> dict:
    with _META_LOCK:
        return _read_delivery_meta_unlocked(db_path)


def _read_delivery_meta_unlocked(db_path) -> dict:
    target = _meta_path(db_path)
    try:
        if not target.is_file() or target.is_symlink() or target.stat().st_size > 256 * 1024:
            return {}
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update_delivery_meta(db_path, idem_key: str, **changes) -> None:
    with _META_LOCK:
        data = _read_delivery_meta_unlocked(db_path)
        entry = dict(data.get(idem_key) or {}) if isinstance(data.get(idem_key), dict) else {}
        entry.update(changes)
        entry["updated_at"] = datetime.now(UTC).isoformat()
        data[idem_key] = entry
        if len(data) > 600:
            ordered = sorted(data.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))
            data = dict(ordered[-600:])
        paths = paths_for_db(db_path)
        atomic_write(
            paths.config_dir / "delivery_meta.json",
            json.dumps(data, ensure_ascii=False, sort_keys=True),
            root=paths.root,
            private=True,
            mode=0o600,
        )

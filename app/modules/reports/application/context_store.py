"""JSON config storage for report context and board preferences (per-DB config dir)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.platform.config import paths_for_db
from app.platform.fs.atomic import atomic_write

MAX_CONFIG_BYTES = 256 * 1024
BOARD_PREF_FILENAME = "board-preferences.json"
REPORT_CONTEXT_FILENAME = "report-context.json"
REPORT_CONTEXT_FIELDS = ("purpose", "scope", "focus")
DEFAULT_REPORT_CONTEXT = {"purpose": "", "scope": "", "focus": ""}

store_lock = threading.RLock()


def read_json_config(db_path: str | Path, filename: str) -> dict[str, Any] | None:
    path = paths_for_db(db_path).config_dir / filename
    with store_lock:
        try:
            if not path.is_file():
                return None
            if path.stat().st_size > MAX_CONFIG_BYTES:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return data if isinstance(data, dict) else None


def write_json_config(db_path: str | Path, filename: str, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if len(raw.encode("utf-8")) > MAX_CONFIG_BYTES:
        raise AppError("payload_too_large", "配置内容超出大小上限", 413)
    paths = paths_for_db(db_path)
    target = paths.config_dir / filename
    with store_lock:
        atomic_write(target, raw, root=paths.root, private=True, mode=0o600)


def clean_report_context(raw: dict[str, Any] | None) -> dict[str, str]:
    data = raw if isinstance(raw, dict) else {}
    out: dict[str, str] = {}
    for key in REPORT_CONTEXT_FIELDS:
        value = data.get(key)
        out[key] = value if isinstance(value, str) else ""
    return out


def load_report_context(db_path: str | Path) -> dict[str, str]:
    return clean_report_context(read_json_config(db_path, REPORT_CONTEXT_FILENAME))


def load_report_context_for_conn(conn) -> dict[str, str]:
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        db_file = row[2] if row is not None else ""
    except Exception:
        return dict(DEFAULT_REPORT_CONTEXT)
    if not db_file:
        return dict(DEFAULT_REPORT_CONTEXT)
    return load_report_context(str(db_file))

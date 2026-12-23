"""Local read-only diagnostics summary. Never exposes keys, prompts, business text or user paths."""

from __future__ import annotations

import json
import os
import platform
import shutil
import sqlite3
from datetime import UTC, datetime

from fastapi import Request

from app import layout
from app.domain.checks import BoardError

DISK_OK_BYTES = 100 * 1024 * 1024


def _iso(timestamp):
    try:
        return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return ""


def _service_version():
    try:
        raw = json.loads((layout.ROOT / "release-update.json").read_text("utf-8"))
        manifest = raw.get("manifest") if isinstance(raw, dict) else None
        version = manifest.get("version") if isinstance(manifest, dict) else None
        return version if isinstance(version, str) and 1 <= len(version) <= 40 else "unknown"
    except (OSError, ValueError, AttributeError):
        return "unknown"


def _database(store):
    path = store.path
    info = {
        "ok": False,
        "name": path.name,
        "size_bytes": 0,
        "revision": None,
        "migrations_ok": False,
        "backup_count": 0,
        "latest_backup_at": "",
        "reason": "",
    }
    try:
        info["size_bytes"] = int(path.stat().st_size)
    except OSError:
        info["reason"] = "数据库文件不可访问"
        return info
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=2000")
            row = conn.execute("SELECT board_revision FROM projects WHERE id=1").fetchone()
            info["revision"] = int(row[0]) if row is not None and row[0] is not None else None
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            info["migrations_ok"] = bool(version and version[0] in ("0001_board", "0002_requirements"))
            info["ok"] = info["revision"] is not None and info["migrations_ok"]
            if not info["ok"]:
                info["reason"] = "数据库迁移或项目记录未就绪"
        finally:
            conn.close()
    except sqlite3.Error:
        info["reason"] = "数据库只读检查失败"
    backups = path.parent / "backups"
    try:
        if backups.is_dir() and not backups.is_symlink():
            items = [item for item in backups.iterdir() if item.suffix == ".sqlite3" and item.is_file() and not item.is_symlink()]
            info["backup_count"] = len(items)
            if items:
                info["latest_backup_at"] = _iso(max(item.stat().st_mtime for item in items))
    except OSError:
        pass
    return info


def _disk(store):
    try:
        usage = shutil.disk_usage(store.path.parent)
        return {
            "free_bytes": int(usage.free),
            "total_bytes": int(usage.total),
            "ok": usage.free >= DISK_OK_BYTES,
        }
    except OSError:
        return {"free_bytes": 0, "total_bytes": 0, "ok": False}


def _knowledge(app):
    manager = getattr(app.state, "knowledge", None)
    if manager is None:
        return {"state": "unavailable", "reason": "知识索引未初始化", "vector": {"state": "unavailable"}}
    try:
        if hasattr(manager, "diagnostics"):
            return manager.diagnostics()
        status = manager.status()
        status.pop("vector", None)
        return status
    except Exception:  # noqa: BLE001 - diagnostics never fails the board
        return {"state": "unavailable", "reason": "知识索引状态不可用", "vector": {"state": "unavailable"}}


def _semantic():
    try:
        from app import knowledge_models

        status = knowledge_models.component_status()
    except Exception:  # noqa: BLE001
        return {"enabled": False, "available": False, "reason": "语义组件状态不可用", "models": {}}
    worker = status.get("worker") if isinstance(status.get("worker"), dict) else {}
    return {
        "enabled": bool(status.get("enabled")),
        "available": bool(status.get("available")),
        "reason": status.get("reason") or "",
        "dependencies": status.get("dependencies") or {},
        "models": status.get("models") or {},
        "model_roles": status.get("model_roles") or {},
        "worker": {
            "state": worker.get("state", "unavailable"),
            "available": bool(worker.get("available")),
            "pid": worker.get("pid"),
            "restarts": int(worker.get("restarts") or 0),
            "consecutive_failures": int(worker.get("consecutive_failures") or 0),
            "circuit_open": bool(worker.get("circuit_open")),
            "last_error": worker.get("last_error") or "",
            "timeouts": int(worker.get("timeouts") or 0),
            "cancelled": int(worker.get("cancelled") or 0),
        },
    }


def _ai():
    result = {"enabled": False, "model": "", "has_key": False, "usage": {}, "recent_errors": []}
    try:
        from app.deepseek_config import get_config

        config = get_config()
        result.update(enabled=bool(config.enabled), model=config.model, has_key=bool(config.api_key))
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.deepseek_usage import diagnostics

        result["usage"] = diagnostics()
    except Exception:  # noqa: BLE001
        result["usage"] = {"ok": False, "state": "unavailable", "last_error": "用量账本状态不可用"}
    try:
        from app.http_policy import recent_errors

        result["recent_errors"] = recent_errors()[-5:]
    except Exception:  # noqa: BLE001
        pass
    return result


def _report_generating(store):
    try:
        conn = sqlite3.connect(store.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM report_runs WHERE status='generating'"
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _background(app, store):
    runner = getattr(app.state, "background", None)
    if runner is not None and hasattr(runner, "status"):
        info = runner.status()
    else:
        info = {"active": 0, "by_kind": {}, "tasks": [], "recent": [], "recent_errors": []}
    info["report_generating"] = _report_generating(store)
    return info


def _updates():
    pending = False
    try:
        transaction = layout.ROOT / ".tm-board-update" / "transaction.json"
        pending = bool(transaction.exists() and not transaction.is_symlink())
    except OSError:
        pending = False
    return {"pending": pending, "version": _service_version()}


def collect(app, store, environment_name):
    started = getattr(app.state, "started_at", "")
    uptime = 0
    if isinstance(started, str) and started:
        try:
            uptime = max(0, int((datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds()))
        except ValueError:
            uptime = 0
    return {
        "service": {
            "version": _service_version(),
            "started_at": started,
            "uptime_seconds": uptime,
            "pid": os.getpid(),
            "python": platform.python_version(),
            "environment": environment_name,
        },
        "database": _database(store),
        "disk": _disk(store),
        "knowledge": _knowledge(app),
        "semantic": _semantic(),
        "ai": _ai(),
        "background": _background(app, store),
        "updates": _updates(),
    }


def install(app, prefix, store, environment_name):
    path = prefix + "/system/diagnostics"

    @app.get(path)
    def system_diagnostics(request: Request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在本机查看运行诊断", 403)
        return collect(request.app, store, environment_name)

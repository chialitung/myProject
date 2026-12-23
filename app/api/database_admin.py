"""Database table catalog, business self-check and offline version info APIs."""

from __future__ import annotations

import hashlib
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.deps import get_context
from app.bootstrap.context import AppContext
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.migrate import current_version, discover
from app.platform.mail.mailer import load_smtp_config

router = APIRouter()

_TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_COLUMNS = ("plan_start", "due_date", "actual_date")
_ROOT = Path(__file__).resolve().parents[2]


def _rev(db_path: Path) -> int:
    with engine.connection(db_path, readonly=True) as conn:
        return int(engine.current_revision(conn))


def _json(data: Any, rev: int) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "revision": rev},
        headers={"ETag": f'"rev-{rev}"'},
    )


def _quoted_ident(name: str) -> str:
    if not _TABLE_NAME_RE.fullmatch(name):
        raise ValueError(f"非法表名: {name!r}")
    return f'"{name}"'


def _table_exists(conn: Any, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _project_version() -> str:
    try:
        data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data.get("project", {}).get("version") or "2.0.0")
    except (OSError, ValueError):
        return "2.0.0"


@router.get("/api/v2/database/tables")
def database_tables(ctx: AppContext = Depends(get_context)):
    tables: list[dict[str, Any]] = []
    with engine.connection(ctx.db_path, readonly=True) as conn:
        shadow_names = {
            str(r[1])
            for r in conn.execute("PRAGMA table_list").fetchall()
            if str(r[0]) == "main" and str(r[2]) == "shadow"
        }
        rows = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name ASC"
        ).fetchall()
        for row in rows:
            name = str(row[0])
            if not _TABLE_NAME_RE.fullmatch(name):
                continue
            qname = _quoted_ident(name)
            row_count = int(conn.execute(f"SELECT COUNT(*) FROM {qname}").fetchone()[0])
            columns = [
                {
                    "name": str(c[1]),
                    "type": str(c[2] or ""),
                    "notnull": bool(c[3]),
                    "default_value": c[4],
                    "pk": bool(c[5]),
                }
                for c in conn.execute(f"PRAGMA table_info({qname})").fetchall()
            ]
            foreign_keys = [
                {
                    "column": str(fk[3]),
                    "ref_table": str(fk[2]),
                    "ref_column": str(fk[4] or ""),
                }
                for fk in conn.execute(f"PRAGMA foreign_key_list({qname})").fetchall()
            ]
            indexes = [
                {"name": str(ix[1]), "unique": bool(ix[2])}
                for ix in conn.execute(f"PRAGMA index_list({qname})").fetchall()
            ]
            tables.append(
                {
                    "name": name,
                    "row_count": row_count,
                    "internal": name in shadow_names,
                    "columns": columns,
                    "foreign_keys": foreign_keys,
                    "indexes": indexes,
                }
            )
        schema_version = current_version(conn)
        rev = int(engine.current_revision(conn))
    return _json({"schema_version": schema_version, "tables": tables}, rev)


def _check_integrity(conn: Any) -> dict[str, Any]:
    rows = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
    ok_flag = rows == ["ok"]
    return {
        "key": "integrity_check",
        "label": "数据库完整性",
        "status": "ok" if ok_flag else "error",
        "count": 0 if ok_flag else len(rows),
        "detail": "PRAGMA integrity_check 返回 ok" if ok_flag else f"完整性异常：{'; '.join(rows[:5])}",
    }


def _check_foreign_keys(conn: Any) -> dict[str, Any]:
    count = sum(1 for _ in conn.execute("PRAGMA foreign_key_check"))
    return {
        "key": "foreign_keys",
        "label": "外键约束",
        "status": "error" if count > 0 else "ok",
        "count": count,
        "detail": f"发现 {count} 条外键违规记录" if count else "未发现外键违规",
    }


def _check_schema_migrations(conn: Any) -> dict[str, Any]:
    expected = [m.version for m in discover()]
    latest = expected[-1] if expected else 0
    current = current_version(conn)
    applied: list[int] = []
    if _table_exists(conn, "schema_migrations"):
        applied = sorted(int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall())
    mismatch = current != latest or applied != expected
    detail = (
        f"已应用迁移 {applied}，与代码最新版本 {latest} 一致"
        if not mismatch
        else f"数据库迁移版本 {current}（已应用 {applied}）与代码期望版本 {expected} 不一致"
    )
    return {
        "key": "schema_migrations",
        "label": "迁移版本一致性",
        "status": "warn" if mismatch else "ok",
        "count": len(applied),
        "detail": detail,
    }


def _check_empty_titles(conn: Any) -> dict[str, Any]:
    count = int(
        conn.execute(
            "SELECT COUNT(*) FROM records WHERE title IS NULL OR trim(title) = ''"
        ).fetchone()[0]
    )
    return {
        "key": "empty_titles",
        "label": "记录标题非空",
        "status": "warn" if count > 0 else "ok",
        "count": count,
        "detail": f"发现 {count} 条标题为空的记录" if count else "所有记录标题非空",
    }


def _check_invalid_dates(conn: Any) -> dict[str, Any]:
    existing = {str(r[1]) for r in conn.execute("PRAGMA table_info(records)").fetchall()}
    cols = [c for c in _DATE_COLUMNS if c in existing]
    invalid = 0
    if cols:
        select_cols = ", ".join(_quoted_ident(c) for c in cols)
        for row in conn.execute(f"SELECT {select_cols} FROM records"):
            for col in cols:
                val = row[col]
                if val is None or (isinstance(val, str) and not val.strip()):
                    continue
                if not isinstance(val, str) or not _DATE_RE.fullmatch(val):
                    invalid += 1
                    continue
                try:
                    datetime.strptime(val, "%Y-%m-%d")
                except ValueError:
                    invalid += 1
    return {
        "key": "invalid_dates",
        "label": "日期格式与日历有效性",
        "status": "warn" if invalid > 0 else "ok",
        "count": invalid,
        "detail": f"发现 {invalid} 处非 YYYY-MM-DD 或无效日历日期" if invalid else "日期字段格式均有效",
    }


def _check_knowledge_consistency(conn: Any, db_path: Path) -> dict[str, Any]:
    active_gen = 1
    if _table_exists(conn, "knowledge_meta"):
        row = conn.execute(
            "SELECT value FROM knowledge_meta WHERE key = 'active_generation'"
        ).fetchone()
        if row is not None and str(row[0]).isdigit():
            active_gen = int(row[0])
    chunk_ids = {
        str(r[0])
        for r in conn.execute(
            "SELECT id FROM knowledge_chunks WHERE generation = ?", (active_gen,)
        ).fetchall()
    } if _table_exists(conn, "knowledge_chunks") else set()
    chunk_count = len(chunk_ids)
    fts_count = int(conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0]) if _table_exists(conn, "knowledge_fts") else 0

    vec_count = 0
    vpath = paths_for_db(db_path).db_dir / "vectors.sqlite3"
    if vpath.is_file():
        try:
            with engine.connection(vpath, readonly=True) as vconn:
                has_cv = vconn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunk_vectors'"
                ).fetchone()
                if has_cv:
                    vec_count = sum(
                        1
                        for r in vconn.execute("SELECT chunk_id FROM chunk_vectors")
                        if str(r[0]) in chunk_ids
                    )
        except Exception:
            vec_count = 0

    mismatches: list[str] = []
    if fts_count != chunk_count:
        mismatches.append(f"FTS 行数 {fts_count} 与当前代际块数 {chunk_count} 不等")
    if vec_count < chunk_count:
        mismatches.append("存在缺失向量（向量未启用或模型未安装时仅作提示）")
    status = "warn" if mismatches else "ok"
    detail = f"当前代际块数 {chunk_count}，FTS 行数 {fts_count}，当前块向量数 {vec_count}"
    if mismatches:
        detail += "；" + "，".join(mismatches)
    return {
        "key": "knowledge_consistency",
        "label": "知识索引与向量一致性",
        "status": status,
        "count": abs(fts_count - chunk_count) + max(0, chunk_count - vec_count),
        "detail": detail,
    }


def _check_report_artifacts(conn: Any) -> dict[str, Any]:
    if not _table_exists(conn, "report_artifacts"):
        return {
            "key": "report_artifacts",
            "label": "报告产物完整性",
            "status": "ok",
            "count": 0,
            "detail": "暂无报告产物",
        }
    rows = conn.execute(
        "SELECT artifact_sha, file_path FROM report_artifacts "
        "ORDER BY created_at DESC, rowid DESC LIMIT 20"
    ).fetchall()
    if not rows:
        return {
            "key": "report_artifacts",
            "label": "报告产物完整性",
            "status": "ok",
            "count": 0,
            "detail": "暂无报告产物",
        }
    ok_count = 0
    for r in rows:
        expected_sha = str(r[0] or "")
        p = Path(str(r[1] or ""))
        try:
            if expected_sha and p.is_file():
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
                if digest == expected_sha:
                    ok_count += 1
        except OSError:
            continue
    bad = len(rows) - ok_count
    return {
        "key": "report_artifacts",
        "label": "报告产物完整性",
        "status": "warn" if bad > 0 else "ok",
        "count": ok_count,
        "detail": f"抽查 {len(rows)} 个产物：{ok_count} 个一致，{bad} 个缺失或 SHA-256 不一致",
    }


def _check_smtp_config(db_path: Path) -> dict[str, Any]:
    cfg = load_smtp_config(db_path)
    missing: list[str] = []
    if not str(cfg.get("host") or "").strip():
        missing.append("host")
    if not (str(cfg.get("from_addr") or "").strip() or str(cfg.get("user") or "").strip()):
        missing.append("from_addr/user")
    if not (cfg.get("has_password") or str(cfg.get("password") or "").strip()):
        missing.append("password")
    return {
        "key": "smtp_config",
        "label": "SMTP 邮件配置",
        "status": "warn" if missing else "ok",
        "count": len(missing),
        "detail": f"缺少配置项：{'、'.join(missing)}" if missing else "SMTP host、发件人/账号与密码配置齐备",
    }


def run_database_checks(ctx: AppContext) -> tuple[dict[str, Any], int]:
    checks: list[dict[str, Any]] = []
    db_path = Path(ctx.db_path)
    with engine.connection(ctx.db_path, readonly=True) as conn:
        runners = [
            ("integrity_check", "数据库完整性", lambda: _check_integrity(conn)),
            ("foreign_keys", "外键约束", lambda: _check_foreign_keys(conn)),
            ("schema_migrations", "迁移版本一致性", lambda: _check_schema_migrations(conn)),
            ("empty_titles", "记录标题非空", lambda: _check_empty_titles(conn)),
            ("invalid_dates", "日期格式与日历有效性", lambda: _check_invalid_dates(conn)),
            ("knowledge_consistency", "知识索引与向量一致性", lambda: _check_knowledge_consistency(conn, db_path)),
            ("report_artifacts", "报告产物完整性", lambda: _check_report_artifacts(conn)),
        ]
        for key, label, run in runners:
            try:
                checks.append(run())
            except Exception as exc:
                checks.append(
                    {
                        "key": key,
                        "label": label,
                        "status": "error",
                        "count": 0,
                        "detail": f"检查执行失败：{type(exc).__name__}",
                    }
                )
        rev = int(engine.current_revision(conn))
    try:
        checks.append(_check_smtp_config(db_path))
    except Exception as exc:
        checks.append(
            {
                "key": "smtp_config",
                "label": "SMTP 邮件配置",
                "status": "warn",
                "count": 0,
                "detail": f"SMTP 配置读取失败：{type(exc).__name__}",
            }
        )
    ok_flag = not any(c["status"] == "error" for c in checks)
    return {
        "ok": ok_flag,
        "checks": checks,
        "checked_at": datetime.now(UTC).isoformat(),
    }, rev


@router.get("/api/v2/database/check")
@router.post("/api/v2/database/check")
def database_check(ctx: AppContext = Depends(get_context)):
    data, rev = run_database_checks(ctx)
    return _json(data, rev)


@router.get("/api/v2/database/version-info")
def database_version_info(ctx: AppContext = Depends(get_context)):
    return _json(
        {
            "version": _project_version(),
            "update_enabled": False,
            "update_mode": "offline_package",
            "mode_label": "离线整包升级",
        },
        _rev(Path(ctx.db_path)),
    )

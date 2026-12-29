"""Command line interface: serve, backup and restore-check."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from pathlib import Path

from app.platform.config import DEFAULT_PORT, FORBIDDEN_PORT, default_db_path, paths_for_db


def validate_bind(host: str, port: int) -> tuple[str, int]:
    if port == FORBIDDEN_PORT:
        raise ValueError("端口 8765 属于 1.0 服务，2.0 禁止使用")
    if not (1 <= port <= 65535):
        raise ValueError("端口范围须为 1–65535")
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise ValueError("2.0 只允许绑定回环 IP")
        except ValueError as exc:
            if "回环" in str(exc):
                raise
            raise ValueError("2.0 只允许绑定回环 IP") from exc
    return host, port


def _serve_env_managed(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "env_managed", False) or args.db is None)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, default=None)
    parser = argparse.ArgumentParser(prog="python -m app", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve")
    serve.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    serve.add_argument("--host", default=os.environ.get("TM_BOARD2_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("TM_BOARD2_PORT", DEFAULT_PORT)))
    serve.add_argument("--no-jobs", action="store_true")
    serve.add_argument("--env-managed", action="store_true", help="允许网页切换并持久化生产/测试数据库环境")
    serve.add_argument("--no-ollama", action="store_true", help="不随后台自动启动和托管本地 Ollama")

    backup = sub.add_parser("backup")
    backup.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    backup.add_argument("file", type=Path)

    daily = sub.add_parser("daily-backup")
    daily.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    daily.add_argument("--keep", type=int, default=7)

    rc = sub.add_parser("restore-check")
    rc.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    rc.add_argument("file", type=Path)

    tick = sub.add_parser("jobs-tick")
    tick.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    tick.add_argument("--send", action="store_true")

    mig = sub.add_parser("migrate-from-backup")
    mig.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    mig.add_argument("--target", type=Path, default=None)
    mig.add_argument("--from-backup", "--file", dest="from_backup", type=Path, default=None)
    mig.add_argument("--from-json", type=Path, default=None)
    mig.add_argument("--dry-run", action="store_true")
    mig.add_argument("--execute", action="store_true")
    mig.add_argument("--report", type=Path, default=None)

    exp = sub.add_parser("export-json")
    exp.add_argument("--db", type=Path, default=argparse.SUPPRESS)
    exp.add_argument("file", type=Path, nargs="?", default=None)
    exp.add_argument("--output", type=Path, default=None)
    return parser


def export_db_json(db_path: Path, out_path: Path) -> dict:
    from app.modules.views.infrastructure.export_repo import load_export_snapshot
    from app.platform.db import engine
    from app.platform.sandbox import assert_not_blacklisted, ensure_private

    out = assert_not_blacklisted(out_path)
    if out.is_symlink():
        raise ValueError("导出目标不能是符号链接")
    if out.suffix.lower() != ".json":
        raise ValueError("导出文件后缀必须为 .json")
    with engine.connection(db_path, readonly=True) as conn:
        rev = int(engine.current_revision(conn))
        snap = load_export_snapshot(conn, rev)
    payload = (json.dumps(snap, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / f".{out.name}.tmp-{os.getpid()}"
    try:
        with open(tmp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, out)
        ensure_private(out, is_dir=False)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return {"ok": True, "file": str(out), "size": len(payload), "revision": rev, "schema_version": snap.get("schema_version")}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = args.db or default_db_path()

    if args.command == "serve":
        try:
            host, port = validate_bind(args.host, args.port)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        import threading

        import uvicorn

        from app.main import create_app
        from app.platform.ollama_runtime import OllamaSupervisor

        env_managed = _serve_env_managed(args)
        ollama_sup = OllamaSupervisor(
            log_path=paths_for_db(db_path).logs_dir / "ollama.log",
            enabled=not args.no_ollama,
        )
        ost = ollama_sup.start()
        print(f"ollama companion state={ost['state']} owned={ost['owned']} base_url={ost['base_url']}", flush=True)
        stop_ollama = threading.Event()
        ollama_thread = threading.Thread(
            target=ollama_sup.run_monitor, args=(stop_ollama, 2.0), name="tm2-ollama-monitor", daemon=True
        )
        if ollama_sup.enabled:
            ollama_thread.start()
        try:
            uvicorn.run(
                create_app(db_path=db_path, enable_jobs=not args.no_jobs, env_managed=env_managed),
                host=host,
                port=port,
                log_level="info",
                timeout_graceful_shutdown=5,
            )
        finally:
            stop_ollama.set()
            if ollama_thread.is_alive():
                ollama_thread.join(timeout=3.0)
            ollama_sup.stop()
        return 0

    if args.command == "backup":
        from app.platform.db.migrate import backup_database, verify_database

        try:
            out = backup_database(db_path, args.file)
            report = verify_database(out)
        except Exception as exc:
            print(f"备份失败: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"ok": True, "backup": str(out), "check": report}, ensure_ascii=False))
        return 0

    if args.command == "daily-backup":
        from app.modules.migration.daily_backup import run_daily_backup

        try:
            info = run_daily_backup(db_path, keep=args.keep)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
        print(json.dumps(info, ensure_ascii=False))
        return 0

    if args.command == "restore-check":
        from app.platform.db.migrate import verify_database

        try:
            report = verify_database(args.file)
        except Exception as exc:
            print(f"备份不可用: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["ok"] else 1

    if args.command == "jobs-tick":
        from app.modules.reminders.integration import run_jobs_tick
        from app.platform.db.migrate import migrate

        migrate(db_path)
        result = run_jobs_tick(db_path, send=args.send)
        print(json.dumps({"ok": True, "tick": result}, ensure_ascii=False, default=str))
        return 0

    if args.command == "migrate-from-backup":
        from app.errors import AppError
        from app.modules.migration.service import migrate_from_backup

        target = args.target or db_path
        execute = bool(args.execute) and not bool(args.dry_run)
        try:
            report = migrate_from_backup(
                from_backup=args.from_backup,
                from_json=args.from_json,
                target=target,
                execute=execute,
            )
        except AppError as exc:
            msg = json.dumps({"ok": False, "error": exc.message, "code": exc.code}, ensure_ascii=False)
            print(msg, file=sys.stderr)
            if args.report is not None:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps({"ok": False, "error": exc.message, "code": exc.code}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(exc.message, file=sys.stderr)
            return 2 if exc.http_status in (400, 403, 404) else 1
        except Exception as exc:
            print(f"迁移失败: {exc}", file=sys.stderr)
            return 1

        raw = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.report is not None:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(raw, encoding="utf-8")
            print(json.dumps({"ok": report["ok"], "dry_run": report["dry_run"], "report_file": str(args.report)}, ensure_ascii=False))
        else:
            print(raw, end="")
        return 0 if report.get("ok") else 1

    if args.command == "export-json":
        out_file = args.output or args.file
        if out_file is None:
            print("请指定导出目标文件路径", file=sys.stderr)
            return 2
        try:
            info = export_db_json(db_path, out_file)
        except Exception as exc:
            print(f"导出失败: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(info, ensure_ascii=False))
        return 0

    parser.error("未知命令")
    return 2

"""Run with python -m app [--db /private/dir/board.sqlite3] COMMAND."""

import argparse
import json
import os
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfoNotFoundError

from app import layout
from app.db import Store, default_path, restore_check
from app.domain.checks import MAX_BYTES, BoardError, decode, digest, export_bytes
from app.legacy import counts, normalize
from app.platform_fs import WINDOWS

LEGACY_JSON = layout.ROOT.parent / layout.JSON_NAME
PUBLIC_DIR = Path(__file__).resolve().with_name("static").resolve()


def publish_export(path, board):
    """Create a complete, private JSON file or leave the old destination untouched."""
    if path.is_symlink() or path.exists():
        raise FileExistsError("目标已存在，导出不会覆盖历史文件")
    if path.parent.is_symlink() or path.suffix.lower() != ".json":
        raise ValueError("请在非链接目录中指定新的 .json 文件")
    path = path.resolve()
    if (
        path.is_relative_to(PUBLIC_DIR)
        or path.is_relative_to(layout.ROOT / ".archive")
        or (path.parent in (LEGACY_JSON.parent, layout.ROOT)
            and path.name.casefold() == LEGACY_JSON.name.casefold())
    ):
        raise ValueError("导出不能写入原版数据文件、归档或服务公开目录")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".board-export-", delete=False) as tmp:
            temporary = Path(tmp.name)
            tmp.write(export_bytes(board))
            tmp.flush()
            os.fsync(tmp.fileno())
        # Close the temporary file before linking on NTFS. Never replace an existing target.
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    p = argparse.ArgumentParser(description="本机项目看板服务；不触碰现有 JSON 绑定。")
    p.add_argument("--db", type=Path, default=default_path(), help="私有数据库文件（所在目录 0700）")
    p.add_argument("--timezone", help="项目 IANA 时区，新项目默认 UTC；既有库按存储时区")
    cmd = p.add_subparsers(dest="command", required=True)
    serve = cmd.add_parser("serve", help="仅监听 127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    cmd.add_parser("check-import", help="仅预检，不创建或修改数据库").add_argument("file", type=Path)
    imp = cmd.add_parser("import-json", help="显式导入，非空时须提供 --replace 与预检 SHA-256")
    imp.add_argument("file", type=Path)
    imp.add_argument("--replace", action="store_true")
    imp.add_argument("--sha256", help="替换非空库时必填，使用预检输出的文件哈希")
    cmd.add_parser("export-json", help="导出到新文件，不覆盖").add_argument("file", type=Path)
    cmd.add_parser("backup", help="在线备份到新私有文件并检查").add_argument(
        "file", type=Path, nargs="?"
    )
    cmd.add_parser("restore-check", help="只读打开备份，恢复到内存验证").add_argument("file", type=Path)
    args = p.parse_args(argv)
    old_mask = os.umask(0o077)
    try:
        if args.command == "serve":
            import uvicorn

            from app.main import create_app
            from start_board import ServiceBusy, service_lock

            if not 1 <= args.port <= 65535:
                p.error("端口必须在 1 至 65535 之间")
            try:
                with service_lock():
                    uvicorn.run(
                        create_app(args.db, args.timezone),
                        host="127.0.0.1",
                        port=args.port,
                        access_log=False,
                        proxy_headers=False,
                        server_header=False,
                    )
            except ServiceBusy as exc:
                p.error(str(exc))
            return
        if args.command in ("check-import", "import-json"):
            with args.file.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            obj = decode(raw)
            data, warnings = normalize(obj)
            sha = digest(raw)
            result = dict(
                counts=counts(data), warnings=warnings, sha256=sha, normalized_sha256=digest(data)
            )
            if args.command == "import-json":
                if (args.sha256 or args.replace) and args.sha256 != sha:
                    p.error("源文件哈希与已确认值不符，请重新预检")
                store = Store(args.db, args.timezone)
                info = store.import_board(
                    data,
                    store.read()["revision"],
                    sha,
                    replace=args.replace,
                    exported_at=obj.get("exportedAt"),
                )
                result["revision"] = info["revision"]
        elif args.command == "restore-check":
            result = restore_check(args.file)
        else:
            store = Store(args.db, args.timezone, create=False)
            if args.command == "backup":
                result = store.backup(args.file)
            else:
                d = store.export()
                publish_export(args.file, d)
                result = {"counts": counts(d), "created": True}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (BoardError, ValueError, ZoneInfoNotFoundError) as exc:
        p.error(str(exc))
    except PermissionError:
        if WINDOWS:
            p.error("权限检查失败：请使用当前用户的私有 NTFS 目录（建议 %LOCALAPPDATA%），并确认 Windows PowerShell 可用。")
        p.error("读写失败：请检查私有目录、文件权限、文件是否已存在和数据库状态。")
    except (sqlite3.Error, OSError):
        p.error("读写失败：请检查私有目录、文件权限、文件是否已存在和数据库状态。")
    finally:
        os.umask(old_mask)


if __name__ == "__main__":
    main()

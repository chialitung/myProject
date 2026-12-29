"""Local file reveal/open helpers with path allowlist checks."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.platform.db import engine

Runner = Callable[[list[str]], Any]


def default_runner(cmd: list[str]) -> None:
    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def reveal_path(path: str, runner: Runner | None = None) -> dict[str, Any]:
    target = str(Path(str(path)).expanduser())
    run = runner if runner is not None else default_runner
    if sys.platform == "darwin":
        run(["open", "-R", target])
    elif sys.platform == "win32":
        run(["explorer", f"/select,{target}"])
    else:
        run(["xdg-open", str(Path(target).parent)])
    return {"ok": True, "action": "reveal", "path": target}


def open_file(path: str, runner: Runner | None = None) -> dict[str, Any]:
    target = str(Path(str(path)).expanduser())
    if sys.platform == "win32" and runner is None:
        os.startfile(target)  # type: ignore[attr-defined]
        return {"ok": True, "action": "open", "path": target}
    if sys.platform == "win32":
        cmd = ["explorer", target]
    elif sys.platform == "darwin":
        cmd = ["open", target]
    else:
        cmd = ["xdg-open", target]
    (runner if runner is not None else default_runner)(cmd)
    return {"ok": True, "action": "open", "path": target}


def assert_reveal_allowed(db_path: str | Path, path: str) -> Path:
    try:
        real = Path(str(path)).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        raise AppError("file_missing", "文件不存在", 404) from None
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM material_version WHERE file_path = ? LIMIT 1", (str(real),)
        ).fetchone()
        if row is not None:
            return real
        roots = [str(r[0]) for r in conn.execute("SELECT path FROM library_root").fetchall()]
    for root in roots:
        rp = Path(root).expanduser().resolve(strict=False)
        if real.is_relative_to(rp):
            return real
    raise AppError("path_forbidden", "路径不在资料库允许范围内", 403)

"""Atomic file replacement inside the sandbox with FS-aware permissions."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from app.platform import sandbox


def atomic_write(
    path: str | Path,
    data: bytes | str,
    *,
    root: str | Path | None = None,
    private: bool = True,
    mode: int = 0o600,
) -> Path:
    target = sandbox.ensure_writable(path, root)
    payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = target.parent / f".{target.name}.tmp-{os.getpid()}-{secrets.token_hex(6)}"
    fd: int | None = None
    try:
        fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "wb") as fh:
            fd = None
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, target)
    except BaseException:
        if fd is not None:
            os.close(fd)
        try:
            tmp_name.unlink()
        except FileNotFoundError:
            pass
        raise
    if private:
        sandbox.ensure_private(target, is_dir=False)
    return target

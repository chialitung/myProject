"""Filesystem sandbox, 1.0 blacklist and FUSE-aware private permission policy."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

from app.errors import AppError

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = ROOT / ".runtime"
LEGACY_ROOT = Path("/media/chialitung/数据盘/Project/项目管理")

_HOME = Path("/home/chialitung")
BLACKLIST_PATHS: tuple[Path, ...] = tuple(
    dict.fromkeys(
        [
            _HOME / ".local/state/tm-board",
            Path.home() / ".local/state/tm-board",
            LEGACY_ROOT / ".archive",
            LEGACY_ROOT / ".tm-board-update",
            LEGACY_ROOT / "board.json",
            LEGACY_ROOT / "board.sqlite3",
            LEGACY_ROOT / "board.test.sqlite3",
            LEGACY_ROOT / "app",
        ]
    )
)
BLACKLIST = BLACKLIST_PATHS

NON_POSIX_FSTYPES = ("fuseblk", "ntfs", "vfat", "exfat")

_mount_cache: dict[str, str] | None = None
_effective_cache: dict[str, bool] = {}


class SandboxViolation(AppError):
    def __init__(self, message: str, details: dict | list | None = None) -> None:
        super().__init__("sandbox_violation", message, 403, details)


def _unescape_mount(field: str) -> str:
    return field.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")


def mount_table() -> dict[str, str]:
    global _mount_cache
    if _mount_cache is not None:
        return _mount_cache
    mounts: dict[str, str] = {}
    try:
        lines = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 3:
            mounts[_unescape_mount(parts[1])] = parts[2]
    _mount_cache = mounts
    return mounts


def mount_info(path: str | Path) -> tuple[str, str]:
    resolved = str(Path(path).resolve(strict=False))
    matches = [
        mp for mp in mount_table() if mp == "/" or resolved == mp or resolved.startswith(mp.rstrip("/") + "/")
    ]
    best_mp = max(matches, key=len) if matches else "/"
    return best_mp, mount_table().get(best_mp, "")


def posix_permissions_effective(
    path: str | Path, *, override: bool | None = None
) -> bool:
    if override is not None:
        return override
    env = os.environ.get("TM_BOARD2_POSIX_PERMISSIONS")
    if env is not None and env != "":
        return env.strip().lower() in ("1", "true", "yes")
    mp, fstype = mount_info(path)
    if mp in _effective_cache:
        return _effective_cache[mp]
    fs = fstype.lower()
    result = not (fs.startswith("fuse") or fs in NON_POSIX_FSTYPES)
    _effective_cache[mp] = result
    return result


def clear_fs_cache() -> None:
    global _mount_cache
    _mount_cache = None
    _effective_cache.clear()


def is_blacklisted(path: str | Path) -> bool:
    raw = Path(path).expanduser()
    try:
        resolved = raw.resolve(strict=False)
    except OSError:
        return True
    for banned in BLACKLIST_PATHS:
        b = banned.resolve(strict=False)
        if resolved == b or resolved.is_relative_to(b):
            return True
    return False


def assert_not_blacklisted(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve(strict=False)
    if is_blacklisted(path):
        raise SandboxViolation(f"禁止访问 1.0 受保护路径: {path}", {"path": str(resolved)})
    return resolved


def _check_segments_no_symlink(abs_path: Path) -> None:
    current = Path(abs_path.anchor)
    for part in abs_path.parts[1:]:
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise SandboxViolation(f"无法检查路径: {current}", {"error": str(exc)}) from exc
        if stat.S_ISLNK(st.st_mode):
            raise SandboxViolation(f"拒绝符号链接路径段: {current}")


def resolve_checked(path: str | Path) -> Path:
    raw = Path(path).expanduser()
    if ".." in raw.parts:
        raise SandboxViolation(f"路径不允许包含 ..: {path}")
    absolute = raw if raw.is_absolute() else Path.cwd() / raw
    assert_not_blacklisted(absolute)
    _check_segments_no_symlink(absolute)
    resolved = absolute.resolve(strict=False)
    assert_not_blacklisted(resolved)
    return resolved


def ensure_writable(path: str | Path, root: str | Path | None = None) -> Path:
    root_path = Path(root) if root is not None else RUNTIME_DIR
    resolved_root = resolve_checked(root_path)
    resolved = resolve_checked(path)
    if resolved != resolved_root and not resolved.is_relative_to(resolved_root):
        raise SandboxViolation(
            f"路径逃逸沙箱，拒绝写入: {path}", {"path": str(resolved), "root": str(resolved_root)}
        )
    return resolved


def ensure_private(
    path: str | Path,
    is_dir: bool | None = None,
    *,
    posix_effective: bool | None = None,
    **kwargs: Any,
) -> bool:
    if "posix_permissions_effective" in kwargs:
        posix_effective = kwargs.pop("posix_permissions_effective")
    if kwargs:
        raise TypeError(f"未知参数: {next(iter(kwargs))}")
    p = Path(path)
    try:
        st = os.lstat(p)
    except OSError as exc:
        raise SandboxViolation(f"私有路径不存在或不可读: {p}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise SandboxViolation(f"拒绝软链接私有文件: {p}")
    if st.st_uid != os.getuid():
        raise SandboxViolation(f"文件属主不是当前账户: {p}")
    dir_flag = stat.S_ISDIR(st.st_mode) if is_dir is None else is_dir
    effective = posix_permissions_effective(p, override=posix_effective)
    target_mode = 0o700 if dir_flag else 0o600
    if effective:
        if (stat.S_IMODE(st.st_mode) & 0o077) != 0:
            os.chmod(p, target_mode)
        after = os.lstat(p)
        if (stat.S_IMODE(after.st_mode) & 0o077) != 0:
            raise SandboxViolation(f"POSIX 私有权限收紧失败: {p}")
    else:
        try:
            os.chmod(p, target_mode)
        except OSError:
            pass
    return effective


def clean_env(env: dict[str, str] | None = None, *, runtime_dir: Path | None = None) -> dict[str, str]:
    src = dict(os.environ if env is None else env)
    runtime = runtime_dir or RUNTIME_DIR
    cleaned: dict[str, str] = {}
    for key, value in src.items():
        if key.startswith("TM_SMTP_") or key in ("DEEPSEEK_API_KEY",):
            continue
        if key.startswith("TM_BOARD_") and not key.startswith("TM_BOARD2_"):
            continue
        cleaned[key] = value
    for sub, name in (
        ("state", "XDG_STATE_HOME"),
        ("config", "XDG_CONFIG_HOME"),
        ("cache", "XDG_CACHE_HOME"),
    ):
        p = runtime / "xdg" / sub
        p.mkdir(parents=True, exist_ok=True)
        cleaned[name] = str(p)
    tmp = runtime / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    for name in ("TMPDIR", "TMP", "TEMP"):
        cleaned[name] = str(tmp)
    cleaned["TM_BOARD2_ROOT"] = str(ROOT)
    cleaned["TM_BOARD2_RUNTIME_DIR"] = str(runtime)
    cleaned["TM_BOARD2_UPDATE_ENABLED"] = "false"
    cleaned["PYTHONDONTWRITEBYTECODE"] = "1"
    return cleaned

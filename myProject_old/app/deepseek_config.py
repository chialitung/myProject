"""Per-user DeepSeek settings. Never store credentials in the project or its SQLite database."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from app.db import PROTECTED_TREE
from app.domain.checks import BoardError, check, decode, dump
from app.platform_fs import WINDOWS, reject_windows_links, require_private

MODELS = {"deepseek-flash": "DeepSeek Flash", "deepseek-v4-pro": "DeepSeek V4 Pro"}
DEFAULT = next(iter(MODELS))
LIMIT = 4096
_SESSION = secrets.token_bytes(32)
_IO = threading.RLock()


@dataclass(frozen=True, slots=True)
class Config:
    enabled: bool = False
    model: str = DEFAULT
    api_key: str = field(default="", repr=False)
    source: str = "unavailable"
    revision: str = ""


def _valid_key(key):
    return isinstance(key, str) and 1 <= len(key) <= 512 and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", key)


def _environment_key():
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    return key if _valid_key(key) else ""


def _config(enabled, model, key, source, nonce):
    # An opaque, process-bound revision also invalidates a stale approval on manual key rotation.
    material = dump([enabled, model, key, source, nonce]).encode()
    revision = hmac.digest(_SESSION, material, "sha256").hex()
    return Config(bool(enabled and key), model, key, source if key else "none", revision)


def _environment():
    key = _environment_key()
    model = os.environ.get("TM_BOARD_DEEPSEEK_MODEL", "").strip()
    # Preserve valid legacy model names, but do not display an accidentally pasted credential.
    if (
        not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", model)
        or model.lower().startswith("sk-")
        or model == key
        or (len(key) >= 8 and key in model)
    ):
        model = ""
    enabled = os.environ.get("TM_BOARD_DEEPSEEK_ENABLED") == "1" and bool(model)
    return _config(enabled, model or DEFAULT, key, "environment", "")


def _path(*, create=False, filename="deepseek.json"):
    if WINDOWS:
        state = Path(os.environ.get("LOCALAPPDATA", ""))
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    folder = state / "tm-board"
    if not folder.is_absolute() or ".." in folder.parts or folder.is_relative_to(PROTECTED_TREE):
        raise PermissionError
    reject_windows_links(folder)
    if not WINDOWS and any(part.is_symlink() for part in (*folder.parents, folder)):
        raise PermissionError
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        folder.lstat()
    except FileNotFoundError:
        if create:
            raise
    else:
        require_private(folder, directory=True)
    return folder / filename


def _verify_open(path, handle):
    info = path.lstat()
    require_private(path, directory=False)
    if not os.path.samestat(info, os.fstat(handle.fileno())):
        raise PermissionError


def _read(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return _environment()
    if info.st_size > LIMIT:
        raise ValueError
    require_private(path, directory=False)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as handle:
        if not os.path.samestat(info, os.fstat(handle.fileno())):
            raise PermissionError
        raw = handle.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    data = decode(raw)
    if set(data) != {"nonce", "enabled", "model", "api_key"}:
        raise ValueError
    enabled, model, key, nonce = data["enabled"], data["model"], data["api_key"], data["nonce"]
    if (
        not isinstance(nonce, str)
        or not re.fullmatch(r"[0-9a-f]{32}", nonce)
        or type(enabled) is not bool
        or not isinstance(model, str)
        or model not in MODELS
    ):
        raise ValueError
    # null references the environment without copying its key. "" means explicitly no key.
    if key is None:
        return _config(enabled, model, _environment_key(), "environment", nonce)
    if (key != "" or enabled) and not _valid_key(key):
        raise ValueError
    return _config(enabled, model, key, "local", nonce)


def get_config() -> Config:
    """A missing file uses legacy environment settings. An unsafe file never does."""
    with _IO:
        try:
            return _read(_path())
        except (BoardError, OSError, ValueError, RuntimeError):
            return Config()


@contextmanager
def _writer(path, *, code="deepseek_busy"):
    # Atomic replace protects readers; an independent OS lock serializes writers across installations.
    lock = path.with_suffix(".lock")
    reject_windows_links(lock)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(lock, flags, 0o600), "r+b") as handle:
        _verify_open(lock, handle)
        try:
            if WINDOWS:
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BoardError(code, "正在保存其他更改，请稍后重试。", 409) from None
        yield


def _replace(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            _verify_open(temporary, handle)  # Verify inherited ACLs before writing any secret.
            handle.write(dump(data).encode())
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if not WINDOWS:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def save_config(body: dict) -> Config:
    required = {"revision", "enabled", "model"}
    check(required <= set(body) <= required | {"api_key", "clear_key"}, "$", "请核对配置字段")
    enabled, model, clear = body["enabled"], body["model"], body.get("clear_key", False)
    check(isinstance(body["revision"], str), "revision", "缺少配置版本")
    check(type(enabled) is bool and type(clear) is bool, "$", "开关必须为布尔值")
    check(isinstance(model, str) and model in MODELS, "model", "请选择支持的模型")
    check(
        not clear or (not enabled and "api_key" not in body),
        "clear_key",
        "清除密钥时须关闭服务且不填写新密钥",
    )
    if "api_key" in body:
        check(_valid_key(body["api_key"]), "api_key", "请检查密钥格式，不能包含空白或超过 512 个字符")
    try:
        with _IO, _writer(path := _path(create=True)):
            current = get_config()
            if current.source == "unavailable":
                raise PermissionError
            if body["revision"] != current.revision:
                raise BoardError("deepseek_conflict", "配置已更改，请重新载入后再保存。", 409)
            key = body.get("api_key", current.api_key) if not clear else ""
            check(not enabled or bool(key), "api_key", "请先配置密钥再启用")
            if not clear and "api_key" not in body and current.source == "environment":
                key = None
            _replace(
                path,
                {"nonce": secrets.token_hex(16), "model": model, "enabled": enabled, "api_key": key},
            )
            saved = get_config()
            if saved.source == "unavailable":
                raise PermissionError
            return saved
    except (OSError, ValueError, RuntimeError):
        raise BoardError(
            "deepseek_unavailable", "无法安全保存，请检查本机私有配置及目录权限。", 503
        ) from None

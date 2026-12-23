from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from app.platform import sandbox
from app.platform.sandbox import (
    BLACKLIST_PATHS,
    RUNTIME_DIR,
    SandboxViolation,
    ensure_private,
    ensure_writable,
)


def test_blacklist_covers_required_1_0_paths():
    strings = [str(p) for p in BLACKLIST_PATHS]
    assert any(p.endswith("/.local/state/tm-board") for p in strings)
    for suffix in ("/.archive", "/.tm-board-update", "/board.json", "/app"):
        assert any(p.startswith(str(sandbox.LEGACY_ROOT)) and p.endswith(suffix) for p in strings)


@pytest.mark.parametrize("banned", list(BLACKLIST_PATHS))
def test_blacklist_rejected_without_any_io(banned, monkeypatch):
    io_calls = []

    def spy_open(file, *args, **kwargs):
        io_calls.append(str(file))
        raise AssertionError("不应触发真实 IO")

    monkeypatch.setattr("builtins.open", spy_open)
    monkeypatch.setattr(os, "open", spy_open)
    target = banned / "some-sub" / "file.sqlite3"
    with pytest.raises(SandboxViolation):
        ensure_writable(target)
    with pytest.raises(SandboxViolation):
        sandbox.resolve_checked(banned)
    assert io_calls == []


def test_sqlite_connection_to_1_0_db_blocked_by_guard():
    with pytest.raises(AssertionError, match="1.0"):
        sqlite3.connect("/home/chialitung/.local/state/tm-board/board.sqlite3")


def test_traversal_and_symlink_rejected(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "link_dir"
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(SandboxViolation):
        ensure_writable(tmp_path / ".." / "escape.sqlite3", tmp_path)
    with pytest.raises(SandboxViolation):
        ensure_writable(tmp_path / "a" / ".." / "b.sqlite3", tmp_path)
    with pytest.raises(SandboxViolation):
        ensure_writable(link / "evil.sqlite3", tmp_path)

    symlink_file = tmp_path / "symlink.sqlite3"
    symlink_file.symlink_to(outside / "real.sqlite3")
    with pytest.raises(SandboxViolation):
        ensure_writable(symlink_file, tmp_path)

    allowed = ensure_writable(tmp_path / "ok" / "data.sqlite3", tmp_path)
    assert allowed == (tmp_path / "ok" / "data.sqlite3").resolve()


def test_runtime_default_root():
    p = ensure_writable(RUNTIME_DIR / "tmp" / "abc" / "x.sqlite3")
    assert p.is_relative_to(RUNTIME_DIR)


def test_clean_env_strips_1_0_and_keeps_2_0():
    src = {
        "TM_BOARD_DB": "/x", "TM_BOARD_TIMEZONE": "UTC", "DEEPSEEK_API_KEY": "secret",
        "TM_SMTP_PASS": "pw", "TM_BOARD2_PORT": "18888", "PATH": "/usr/bin",
    }
    cleaned = sandbox.clean_env(src, runtime_dir=RUNTIME_DIR / "tmp" / "envtest")
    assert "TM_BOARD_DB" not in cleaned and "DEEPSEEK_API_KEY" not in cleaned
    assert "TM_SMTP_PASS" not in cleaned and "TM_BOARD_TIMEZONE" not in cleaned
    assert cleaned["TM_BOARD2_PORT"] == "18888"
    assert Path(cleaned["TMPDIR"]).is_relative_to(RUNTIME_DIR)
    assert Path(cleaned["XDG_STATE_HOME"]).is_relative_to(RUNTIME_DIR)
    assert cleaned["TM_BOARD2_UPDATE_ENABLED"] == "false"


def test_fuse_permission_mode_does_not_fail(tmp_path):
    f = tmp_path / "fuse-like.json"
    f.write_text("{}")
    os.chmod(f, 0o777)
    effective = ensure_private(f, posix_permissions_effective=False)
    assert effective is False

    d = tmp_path / "fuse-dir"
    d.mkdir(mode=0o777)
    assert ensure_private(d, is_dir=True, posix_permissions_effective=False) is False


def test_native_permission_mode_enforced(tmp_path, monkeypatch):
    f = tmp_path / "native.json"
    f.write_text("{}")
    os.chmod(f, 0o777)

    real_chmod = os.chmod
    chmod_modes = []

    def fake_chmod(path, mode, *args, **kwargs):
        chmod_modes.append(mode)
        real_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", fake_chmod)
    real_lstat = os.lstat

    class FakeStat:
        def __init__(self, st, mode):
            self.st_mode = (st.st_mode & ~0o777) | mode
            self.st_uid = st.st_uid

    state = {"chmod_mode": None}

    def fake_chmod2(path, mode, *args, **kwargs):
        state["chmod_mode"] = mode

    def fake_lstat(path):
        st = real_lstat(path)
        return FakeStat(st, state["chmod_mode"] if state["chmod_mode"] is not None else (st.st_mode & 0o777))

    monkeypatch.setattr(os, "chmod", fake_chmod2)
    monkeypatch.setattr(os, "lstat", fake_lstat)
    assert ensure_private(f, posix_permissions_effective=True) is True
    assert state["chmod_mode"] == 0o600

    state["chmod_mode"] = None
    monkeypatch.setattr(os, "lstat", lambda p: FakeStat(real_lstat(p), 0o777))
    with pytest.raises(SandboxViolation):
        ensure_private(f, posix_permissions_effective=True)


def test_ensure_private_rejects_symlink_and_wrong_owner(tmp_path, monkeypatch):
    target = tmp_path / "t"
    target.write_text("x")
    link = tmp_path / "l"
    link.symlink_to(target)
    with pytest.raises(SandboxViolation):
        ensure_private(link)

    real_lstat = os.lstat

    class OwnerStat:
        st_mode = 0o100600
        st_uid = os.getuid() + 1

    monkeypatch.setattr(os, "lstat", lambda p: OwnerStat())
    with pytest.raises(SandboxViolation):
        ensure_private(target, posix_permissions_effective=False)


def test_fs_detection_fuse_vs_ext4():
    assert posix_result_for_fstype("fuseblk") is False
    assert posix_result_for_fstype("ext4") is True


def posix_result_for_fstype(fs: str) -> bool:
    sandbox.clear_fs_cache()
    sandbox.mount_table()["/fake-mount"] = fs
    try:
        return sandbox.posix_permissions_effective("/fake-mount/file")
    finally:
        sandbox.clear_fs_cache()

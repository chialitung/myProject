from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

import start_board2
from app.errors import AppError
from app.platform import autostart


class FakeSystemctl:
    def __init__(self, *, enabled: bool = False, bus_ok: bool = True, raise_missing: bool = False) -> None:
        self.enabled = enabled
        self.bus_ok = bus_ok
        self.raise_missing = raise_missing
        self.calls: list[list[str]] = []
        self.fail_subcommands: set[str] = set()

    def __call__(self, args):
        assert isinstance(args, list)
        self.calls.append(list(args))
        if self.raise_missing:
            raise FileNotFoundError("systemctl")
        assert args[:2] == ["systemctl", "--user"]
        sub = args[2]
        if sub == "is-enabled" and not self.bus_ok:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="Failed to connect to bus: No such file or directory")
        if sub in self.fail_subcommands:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="simulated failure")
        if sub == "is-enabled":
            return subprocess.CompletedProcess(
                args, 0 if self.enabled else 1,
                stdout="enabled\n" if self.enabled else "disabled\n", stderr="",
            )
        if sub == "enable":
            self.enabled = True
        elif sub == "disable":
            self.enabled = False
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")


def _linux_kwargs(tmp_path: Path, runner) -> dict:
    root = tmp_path / "project root"
    root.mkdir(parents=True, exist_ok=True)
    script = root / "start-linux.sh"
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    script.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {"root": root, "home": home, "platform_name": "linux", "runner": runner}


def test_linux_systemd_enable_status_disable_and_unit_content(tmp_path):
    runner = FakeSystemctl(enabled=False)
    kw = _linux_kwargs(tmp_path, runner)

    initial = autostart.get_autostart(**kw)
    assert initial == {"enabled": False, "supported": True, "platform": "linux", "method": "systemd"}

    enabled = autostart.set_autostart(True, **kw)
    assert enabled["enabled"] is True and enabled["method"] == "systemd"
    unit = Path(kw["home"]) / ".config" / "systemd" / "user" / "tm-board2.service"
    assert unit.is_file()
    text = unit.read_text(encoding="utf-8")
    assert "WantedBy=default.target" in text
    assert "Restart=on-failure" in text
    assert f'ExecStart="{kw["root"]}/start-linux.sh"' in text
    assert f'WorkingDirectory="{kw["root"]}"' in text
    assert ["systemctl", "--user", "daemon-reload"] in runner.calls
    assert ["systemctl", "--user", "enable", "tm-board2.service"] in runner.calls

    runner.enabled = False
    assert autostart.get_autostart(**kw)["enabled"] is False

    disabled = autostart.set_autostart(False, **kw)
    assert disabled["enabled"] is False
    assert unit.exists()
    assert ["systemctl", "--user", "disable", "tm-board2.service"] in runner.calls
    assert not any(c[2] == "stop" for c in runner.calls)


def test_linux_systemd_escapes_percent_and_space(tmp_path):
    runner = FakeSystemctl(enabled=False)
    root = tmp_path / "100% root dir"
    home = tmp_path / "home"
    kw = {"root": root, "home": home, "platform_name": "linux", "runner": runner}
    autostart.set_autostart(True, **kw)
    unit_text = (Path(home) / ".config" / "systemd" / "user" / "tm-board2.service").read_text(encoding="utf-8")
    assert "100%% root dir" in unit_text
    assert 'ExecStart="' in unit_text and 'WorkingDirectory="' in unit_text


def test_linux_systemd_command_failure_raises_actionable_apperror(tmp_path):
    runner = FakeSystemctl(enabled=False)
    runner.fail_subcommands.add("enable")
    kw = _linux_kwargs(tmp_path, runner)
    with pytest.raises(AppError) as exc_info:
        autostart.set_autostart(True, **kw)
    assert exc_info.value.code == "autostart_failed"
    assert "systemd" in exc_info.value.message


@pytest.mark.parametrize("raise_missing", [False, True])
def test_linux_xdg_fallback_enable_status_disable(tmp_path, raise_missing):
    runner = FakeSystemctl(bus_ok=False, raise_missing=raise_missing)
    kw = _linux_kwargs(tmp_path, runner)
    if raise_missing:
        kw["runner"] = runner

    enabled = autostart.set_autostart(True, **kw)
    assert enabled == {"enabled": True, "supported": True, "platform": "linux", "method": "xdg"}
    desktop = Path(kw["home"]) / ".config" / "autostart" / "tm-board2.desktop"
    assert desktop.is_file()
    assert not (Path(kw["home"]) / ".config" / "systemd" / "user" / "tm-board2.service").exists()
    text = desktop.read_text(encoding="utf-8")
    assert 'Exec="' in text and "start-linux.sh" in text
    assert f'Path={kw["root"]}' in text or f'Path="{kw["root"]}"' in text
    assert "Terminal=false" in text

    assert autostart.get_autostart(**kw)["enabled"] is True
    disabled = autostart.set_autostart(False, **kw)
    assert disabled["enabled"] is False
    assert not desktop.exists()


def test_linux_xdg_exec_escapes_percent(tmp_path):
    runner = FakeSystemctl(bus_ok=False)
    root = tmp_path / "app 100% dir"
    home = tmp_path / "home"
    autostart.set_autostart(True, root=root, home=home, platform_name="linux", runner=runner)
    desktop = Path(home) / ".config" / "autostart" / "tm-board2.desktop"
    exec_line = next(
        line for line in desktop.read_text(encoding="utf-8").splitlines() if line.startswith("Exec=")
    )
    assert "app 100%% dir" in exec_line


class _FakeKey:
    def __init__(self, winreg):
        self.winreg = winreg

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1

    def __init__(self):
        self.key_exists = True
        self.values: dict[str, str] = {}
        self.fail_set = False

    def OpenKey(self, hive, subkey, reserved=0, access=0):
        assert hive == self.HKEY_CURRENT_USER
        assert subkey == autostart.WIN_RUN_KEY
        if not self.key_exists:
            raise FileNotFoundError(subkey)
        return _FakeKey(self)

    def CreateKeyEx(self, hive, subkey, reserved=0, access=0):
        self.key_exists = True
        return _FakeKey(self)

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, reg_type, value):
        if self.fail_set:
            raise PermissionError("access denied")
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def _windows_setup(tmp_path, monkeypatch, *, pythonw=True) -> FakeWinreg:
    fake = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", fake)
    bin_dir = tmp_path / "venv" / "Scripts"
    bin_dir.mkdir(parents=True)
    py = bin_dir / "python.exe"
    py.write_bytes(b"py")
    if pythonw:
        (bin_dir / "pythonw.exe").write_bytes(b"pyw")
    monkeypatch.setattr(sys, "executable", str(py))
    return fake


def test_windows_registry_autostart_with_pythonw_and_fallback(tmp_path, monkeypatch):
    fake = _windows_setup(tmp_path, monkeypatch, pythonw=True)
    root = tmp_path / "win project"
    kw = {"root": root, "platform_name": "win32"}

    assert autostart.get_autostart(**kw)["enabled"] is False
    status = autostart.set_autostart(True, **kw)
    assert status == {"enabled": True, "supported": True, "platform": "win32", "method": "registry"}
    value = fake.values[autostart.WIN_VALUE_NAME]
    pythonw = tmp_path / "venv" / "Scripts" / "pythonw.exe"
    assert str(pythonw) in value
    assert str(root / "start_board2.py") in value
    assert f'--python "{pythonw}"' in value or f"--python {pythonw}" in value

    off = autostart.set_autostart(False, **kw)
    assert off["enabled"] is False and autostart.WIN_VALUE_NAME not in fake.values

    fake.values[autostart.WIN_VALUE_NAME] = r"C:\other\pythonw.exe"
    assert autostart.get_autostart(**kw)["enabled"] is True

    pythonw.unlink()
    autostart.set_autostart(True, **kw)
    assert "pythonw.exe" not in fake.values[autostart.WIN_VALUE_NAME]
    assert fake.values[autostart.WIN_VALUE_NAME].count("python.exe") == 2


def test_windows_registry_permission_error_raises_apperror(tmp_path, monkeypatch):
    fake = _windows_setup(tmp_path, monkeypatch, pythonw=True)
    fake.fail_set = True
    with pytest.raises(AppError) as exc_info:
        autostart.set_autostart(True, root=tmp_path, platform_name="win32")
    assert exc_info.value.http_status == 500 and "权限" in exc_info.value.message


def test_unsupported_platform_and_non_bool_rejected(tmp_path):
    st = autostart.get_autostart(root=tmp_path, home=tmp_path, platform_name="darwin")
    assert st["supported"] is False and st["enabled"] is False
    with pytest.raises(AppError):
        autostart.set_autostart(True, root=tmp_path, home=tmp_path, platform_name="darwin")
    with pytest.raises(AppError):
        autostart.set_autostart("true", root=tmp_path, home=tmp_path, platform_name="linux")  # type: ignore[arg-type]


def test_start_board2_windows_lock_spawn_terminate(tmp_path, monkeypatch):
    events: list[tuple] = []
    fake_msvcrt = types.SimpleNamespace(
        LK_NBLCK=1, LK_UNLCK=0,
        locking=lambda fd, mode, nbytes: events.append(("locking", mode, nbytes)),
    )
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(start_board2.sys, "platform", "win32")
    monkeypatch.setenv("TM_BOARD2_VENV", str(tmp_path / "venv"))
    assert start_board2.build_parser().parse_args([]).python.endswith("Scripts/python.exe")

    sup = start_board2.Supervisor(start_board2.build_parser().parse_args([
        "--lock-file", str(tmp_path / "svc.lock"), "--log-file", str(tmp_path / "svc.log"),
        "--python", sys.executable, "--runtime-dir", str(tmp_path / "rt"),
    ]))
    assert sup.acquire_lock() is True
    sup.release_lock()
    assert events == [("locking", 1, 1), ("locking", 0, 1)]

    captured: dict = {}

    class FakeProc:
        pid = 1234
        returncode = None

        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return 0 if (self.terminated or self.killed) else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    proc = FakeProc()
    monkeypatch.setattr(start_board2.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(start_board2.subprocess, "Popen", lambda cmd, **kwargs: captured.update(cmd=cmd, kwargs=kwargs) or proc)
    monkeypatch.setattr(start_board2.os, "killpg", lambda *a, **k: (_ for _ in ()).throw(AssertionError("killpg on windows")))
    sup.spawn()
    expected_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | 0x08000000
    assert captured["kwargs"]["creationflags"] == expected_flags
    assert "start_new_session" not in captured["kwargs"]
    sup.terminate_child(proc)
    assert proc.terminated is True

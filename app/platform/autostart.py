"""OS user-login autostart management (systemd user, XDG autostart, Windows Run key)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from app.errors import AppError

UNIT_NAME = "tm-board2.service"
XDG_FILE_NAME = "tm-board2.desktop"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_VALUE_NAME = "TmBoard2"

Runner = Callable[[list[str]], Any]

_BUS_UNAVAILABLE_MARKERS = (
    "failed to connect to bus",
    "connect to bus",
    "system has not been booted with systemd",
    "d-bus",
    "dbus",
)


def _default_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, shell=False, capture_output=True, text=True, timeout=15, check=False,
    )


def _systemd_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if re.search(r'[\s"\\]', value):
        return f'"{escaped}"'
    return escaped


def _desktop_exec_arg(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\").replace('"', '\\"')
        .replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
    )
    if re.search(r'[\s"`$\\]', value):
        return f'"{escaped}"'
    return escaped


def _desktop_value(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_name, 0o644)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _unit_path(home: Path) -> Path:
    return home / ".config" / "systemd" / "user" / UNIT_NAME


def _xdg_path(home: Path) -> Path:
    return home / ".config" / "autostart" / XDG_FILE_NAME


def _unit_content(root: Path) -> str:
    script = root / "start-linux.sh"
    return (
        "[Unit]\n"
        "Description=TM Board 2.0\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={_systemd_quote(str(root))}\n"
        f"ExecStart={_systemd_quote(str(script))}\n"
        "Restart=on-failure\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _desktop_content(root: Path) -> str:
    script = root / "start-linux.sh"
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=项目进展看板\n"
        f"Exec={_desktop_exec_arg(str(script))}\n"
        f"Path={_desktop_value(str(root))}\n"
        "Terminal=false\n"
        "StartupNotify=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def _run_systemctl(run: Runner, *args: str):
    try:
        return run(["systemctl", "--user", *args])
    except (OSError, subprocess.SubprocessError):
        return None


def _probe_systemd(run: Runner) -> tuple[bool, bool]:
    result = _run_systemctl(run, "is-enabled", UNIT_NAME)
    if result is None:
        return False, False
    stdout = (getattr(result, "stdout", "") or "").strip()
    stderr = (getattr(result, "stderr", "") or "").lower()
    rc = getattr(result, "returncode", 1)
    if rc != 0 and any(marker in stderr for marker in _BUS_UNAVAILABLE_MARKERS):
        return False, False
    enabled = rc == 0 and (not stdout or stdout.splitlines()[0].strip().startswith("enabled"))
    return True, enabled


def _systemd_error(action: str, detail: str = "") -> AppError:
    msg = f"{action}开机自启动失败"
    if "bus" in detail.lower():
        msg += "：当前用户 systemd 会话不可用，请确认已登录桌面会话或重新登录"
    else:
        msg += "：请检查 systemd 用户服务（systemctl --user）状态和用户目录权限后重试"
    return AppError("autostart_failed", msg, 500)


def _winreg_module():
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise AppError("autostart_unsupported", "当前环境不支持 Windows 注册表自启动", 501) from exc
    return winreg


def _windows_command(root: Path, python_exe: str) -> str:
    interpreter = Path(python_exe)
    pythonw = interpreter.with_name("pythonw.exe")
    launcher = pythonw if pythonw.is_file() else interpreter
    return subprocess.list2cmdline([
        str(launcher), str(root / "start_board2.py"), "--python", str(launcher),
    ])


def _windows_get(root: Path, python_exe: str) -> dict[str, Any]:
    winreg = _winreg_module()
    enabled = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, WIN_VALUE_NAME)
            enabled = isinstance(value, str) and bool(value.strip())
    except FileNotFoundError:
        enabled = False
    except OSError as exc:
        raise AppError("autostart_failed", "读取开机自启动注册表失败，请检查当前用户注册表权限", 500) from exc
    return {"enabled": enabled, "supported": True, "platform": "win32", "method": "registry"}


def _windows_set(enabled: bool, root: Path, python_exe: str) -> dict[str, Any]:
    winreg = _winreg_module()
    try:
        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(
                    key, WIN_VALUE_NAME, 0, winreg.REG_SZ, _windows_command(root, python_exe),
                )
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, WIN_VALUE_NAME)
            except FileNotFoundError:
                pass
    except OSError as exc:
        raise AppError(
            "autostart_failed",
            "写入开机自启动注册表失败，请确认当前用户有 HKCU 注册表写入权限",
            500,
        ) from exc
    return _windows_get(root, python_exe)


def get_autostart(
    *,
    root: str | Path | None = None,
    home: str | Path | None = None,
    platform_name: str | None = None,
    runner: Runner | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    plat = platform_name if platform_name is not None else sys.platform
    root_path = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    home_path = Path(home) if home is not None else Path.home()
    run = runner or _default_runner

    if plat.startswith("win"):
        return _windows_get(root_path, python_exe or sys.executable)
    if plat.startswith("linux"):
        available, enabled = _probe_systemd(run)
        if available:
            return {"enabled": enabled, "supported": True, "platform": plat, "method": "systemd"}
        xdg = _xdg_path(home_path)
        try:
            enabled = xdg.is_file() and "X-GNOME-Autostart-enabled=false" not in xdg.read_text(encoding="utf-8")
        except OSError as exc:
            raise AppError("autostart_failed", "读取开机自启动桌面项失败，请检查用户目录权限", 500) from exc
        return {"enabled": enabled, "supported": True, "platform": plat, "method": "xdg"}
    return {"enabled": False, "supported": False, "platform": plat, "method": "unsupported"}


def set_autostart(
    enabled: bool,
    *,
    root: str | Path | None = None,
    home: str | Path | None = None,
    platform_name: str | None = None,
    runner: Runner | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    if not isinstance(enabled, bool):
        raise AppError("validation_error", "enabled 须为布尔值", 422, {"field": "enabled"})
    plat = platform_name if platform_name is not None else sys.platform
    root_path = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    home_path = Path(home) if home is not None else Path.home()
    run = runner or _default_runner

    if plat.startswith("win"):
        return _windows_set(enabled, root_path, python_exe or sys.executable)
    if not plat.startswith("linux"):
        raise AppError("autostart_unsupported", "当前操作系统不支持开机自启动设置", 501)

    available, _ = _probe_systemd(run)
    if available:
        if enabled:
            try:
                _atomic_write_text(_unit_path(home_path), _unit_content(root_path))
            except OSError as exc:
                raise AppError(
                    "autostart_failed", "写入开机自启动服务文件失败，请检查用户目录权限后重试", 500,
                ) from exc
            reload_res = _run_systemctl(run, "daemon-reload")
            if reload_res is None or getattr(reload_res, "returncode", 1) != 0:
                raise _systemd_error("刷新 systemd 用户配置", getattr(reload_res, "stderr", "") or "")
            res = _run_systemctl(run, "enable", UNIT_NAME)
        else:
            res = _run_systemctl(run, "disable", UNIT_NAME)
        if res is None or getattr(res, "returncode", 1) != 0:
            raise _systemd_error("启用" if enabled else "关闭", getattr(res, "stderr", "") or "")
        return get_autostart(root=root_path, home=home_path, platform_name=plat, runner=run)

    xdg = _xdg_path(home_path)
    try:
        if enabled:
            _atomic_write_text(xdg, _desktop_content(root_path))
        else:
            xdg.unlink(missing_ok=True)
    except OSError as exc:
        raise AppError("autostart_failed", "更新开机自启动桌面项失败，请检查用户目录权限后重试", 500) from exc
    return get_autostart(root=root_path, home=home_path, platform_name=plat, runner=run)

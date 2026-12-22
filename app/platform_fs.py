"""Keep the local service's private-state and no-link rules on Linux and Windows."""

from __future__ import annotations

import base64
import os
import stat
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
_REPARSE_POINT = 0x400
ROOT = Path(__file__).resolve().parents[1]
PROTECTED_TREE = (
    ROOT.parent if (ROOT.parent / "项目进展看板.html").is_file() else ROOT
)

# Windows ACLs cannot be inferred from chmod, st_mode, or a directory name.
# Use the system Windows PowerShell and the actual SID rather than localized names.
_ACL = r"""
$ErrorActionPreference = 'Stop'
try {
  $target = $env:TM_BOARD_ACL_PATH
  $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
  $current = $identity.User.Value
  $sid = [System.Security.Principal.SecurityIdentifier]
  $acl = Get-Acl -LiteralPath $target
  if ($acl.GetOwner($sid).Value -ne $current) { exit 1 }
  $raw = [System.Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
  if ($null -eq $raw.DiscretionaryAcl) { exit 1 }
  $trusted = @($current, 'S-1-5-18', 'S-1-5-32-544')
  $effectiveCurrent = $false
  foreach ($rule in $acl.GetAccessRules($true, $true, $sid)) {
    if ($rule.AccessControlType -ne 'Allow') { continue }
    $inheritOnly = $rule.PropagationFlags -band [System.Security.AccessControl.PropagationFlags]::InheritOnly
    $sidValue = $rule.IdentityReference.Value
    if ($inheritOnly -and $sidValue -eq 'S-1-3-0') { continue }
    if ($trusted -notcontains $sidValue) { exit 1 }
    if (!$inheritOnly -and $sidValue -eq $current) { $effectiveCurrent = $true }
  }
  if (!$effectiveCurrent) { exit 1 }
  exit 0
} catch { exit 1 }
"""


def is_reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def reject_windows_links(path):
    """Reject Windows junctions, symlinks, and redirected network paths."""
    if not WINDOWS:
        return
    if path.drive.startswith("\\\\"):
        raise PermissionError("数据库须位于本机私有磁盘，不支持网络路径")
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or is_reparse(info):
            raise PermissionError("数据库路径不能使用符号链接或 Windows 目录联接")


def _windows_private(path):
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = base64.b64encode(_ACL.encode("utf-16-le")).decode("ascii")
    try:
        checked = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
            env={**os.environ, "TM_BOARD_ACL_PATH": str(path)},
            capture_output=True,
            timeout=10,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("无法检查 Windows 私有 NTFS 权限") from exc
    if checked.returncode:
        raise PermissionError("Windows 数据目录和数据库须由当前用户拥有且不与普通用户共享")


def require_private(path, *, directory):
    """Verify an existing user-owned directory or independent regular file."""
    info = path.lstat()
    regular = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not regular or is_reparse(info):
        raise PermissionError("不能使用链接或特殊文件作为私有数据路径")
    if WINDOWS:
        if not directory and path.stat().st_nlink != 1:
            raise PermissionError("数据库不允许使用硬链接")
        _windows_private(path)
    elif info.st_uid != os.getuid() or info.st_mode & 0o077 or (not directory and info.st_nlink != 1):
        kind, mode = ("目录", "0700") if directory else ("文件", "0600")
        raise PermissionError(f"私有数据{kind}须由当前用户拥有且权限为 {mode}")

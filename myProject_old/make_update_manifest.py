"""Build release-update.json from the reviewed runtime allowlist. Never stages, uploads or generates keys."""

import argparse
import base64
import json
import os
import re
import runpy
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
VERSION = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"


def validate_key(key):
    if not key.is_absolute() or key.is_relative_to(ROOT) or key.resolve(strict=True).is_relative_to(ROOT):
        raise ValueError("请指定项目目录外已有签名私钥的绝对路径")
    info = key.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("签名私钥必须是普通文件，不允许链接")
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("请仅允许当前账户访问签名私钥，例如权限 0600")


def sign(manifest, key):
    payload = json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    result = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)], input=payload,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, check=True,
    )
    envelope = {"manifest": manifest, "signature": base64.b64encode(result.stdout).decode("ascii")}
    return (json.dumps(envelope, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def replace_manifest(target, raw):
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("签名清单目标不能是链接或特殊文件")
    fd, name = tempfile.mkstemp(dir=ROOT, prefix=".manifest-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", required=True, help="三段正式版本号，例如 0.2.0")
    parser.add_argument("--key", type=Path, required=True, help="项目目录外 RSA 签名私钥的绝对路径")
    args = parser.parse_args()
    if not re.fullmatch(VERSION, args.version):
        parser.error("版本号必须为三个无前导零、各不超过六位的十进制整数，例如 0.2.0")
    try:
        validate_key(args.key)
        # Load only the reviewed gate, without adding arbitrary project files to the import path.
        path = ROOT / "verify_release.py"
        if path.is_symlink() or not path.is_file():
            raise ValueError("请使用已审阅的本地发布核验脚本")
        gate = SimpleNamespace(**runpy.run_path(str(path)))
        files = {name: gate.fingerprint(name, gate.read_local(name)) for name in sorted(gate.RUNTIME)}
        raw = sign({"version": args.version, "files": files}, args.key)
        gate.verify_signed(raw, files)  # Reject a mismatched key before replacing the last signed baseline.
        replace_manifest(ROOT / gate.MANIFEST, raw)
    except ValueError as exc:
        sys.exit(f"未生成：{exc}")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        sys.exit("未生成：请核对运行文件、私钥权限、OpenSSL 和输出目录。")
    print(f"已签名并验签：{gate.MANIFEST} · {args.version} · {len(files)} 个运行文件。")


if __name__ == "__main__":
    main()

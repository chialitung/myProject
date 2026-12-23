#!/usr/bin/env python3
"""Sign a 2.0 release manifest with an RSA private key located outside the project directory.

Uses system `openssl dgst -sha256 -sign` (RSA PKCS#1 v1.5). Never generates keys and never
reads or signs with 1.0's production signing key unless explicitly pointed outside ROOT.
"""

from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"


def validate_key(key: Path, project_root: Path) -> Path:
    key = Path(key).expanduser()
    if not key.is_absolute():
        raise ValueError("请指定项目目录外已有签名私钥的绝对路径")
    resolved = key.resolve(strict=True)
    proj = project_root.resolve()
    if resolved == proj or resolved.is_relative_to(proj):
        raise ValueError("签名私钥必须位于项目目录外，拒绝项目内私钥")
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_ISLNK(info.st_mode):
        raise ValueError("签名私钥必须是单一普通文件，不允许硬链接或软链接")
    if os.name == "posix":
        if info.st_uid != os.getuid() or (info.st_mode & 0o077):
            raise ValueError("签名私钥权限必须为 0600 且属主为当前账户")
    return key


def canonical_manifest_bytes(manifest: dict) -> bytes:
    return json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_manifest(manifest: dict, key: Path) -> bytes:
    proc = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)],
        input=canonical_manifest_bytes(manifest),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
    )
    if proc.returncode != 0:
        raise ValueError("OpenSSL 签名命令执行失败")
    envelope = {"manifest": manifest, "signature": base64.b64encode(proc.stdout).decode("ascii")}
    return (json.dumps(envelope, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("ascii")


def atomic_write(target: Path, raw: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("签名清单目标不能是符号链接")
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".manifest-", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def build_and_sign(version: str, key: Path, project_root: Path = ROOT, out: Path | None = None, pubkey: Path | None = None) -> Path:
    if not re.fullmatch(VERSION_RE, version):
        raise ValueError("版本号必须为三段十进制整数，例如 2.0.0")
    gate = SimpleNamespace(**runpy.run_path(str(project_root / "tools" / "verify_release.py")))
    gate.verify_local_files(project_root)
    key = validate_key(key, project_root)
    files = {
        name: gate.fingerprint(name, gate.read_local(name, project_root))
        for name in sorted(gate.runtime_files(project_root))
    }
    manifest = {"version": version, "files": files}
    raw = sign_manifest(manifest, key)
    target = out or (project_root / "release-update.json")

    if pubkey is not None:
        gate.verify_manifest_signature(raw, pubkey, files)
    else:
        # Verify with a temporary public key exported to a temp dir (never persisted next to key).
        with tempfile.TemporaryDirectory(prefix="tm2-pub-") as td:
            pub_path = Path(td) / "pub.pem"
            proc = subprocess.run(
                ["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub_path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
            )
            if proc.returncode != 0:
                raise ValueError("无法从私钥导出公钥进行自检验签")
            gate.verify_manifest_signature(raw, pub_path, files)

    atomic_write(target, raw)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="三段版本号，例如 2.0.0")
    parser.add_argument("--key", type=Path, required=True, help="项目目录外 RSA 私钥绝对路径（权限 0600）")
    parser.add_argument("--pubkey", type=Path, default=None, help="可选：用于额外独立验签的公钥 PEM 路径")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        target = build_and_sign(
            args.version, args.key, args.root.resolve(), args.out, args.pubkey,
        )
    except ValueError as exc:
        print(f"未生成签名清单: {exc}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"未生成签名清单: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"已签名并自检验签: {target} · {args.version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

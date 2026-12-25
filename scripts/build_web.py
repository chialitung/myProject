#!/usr/bin/env python3
"""Sync web/ to native ext4 sandbox and run npm ci, typecheck, Vitest and Vite build."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = ROOT / "web"
SANDBOX_ROOT = Path.home() / ".cache" / "tm-board2-build"
SANDBOX_WEB = SANDBOX_ROOT / "web"
NPM_CACHE = SANDBOX_ROOT / "npm-cache"
TMP_DIR = SANDBOX_ROOT / "tmp"
NODE_BIN = Path("/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin")
DIST_TARGET = ROOT / "app" / "static" / "dist"
EXCLUDED = {"node_modules", "dist", ".vite", ".DS_Store"}
MAX_LICENSE_CHARS = 40000


def build_env() -> dict[str, str]:
    env = os.environ.copy()
    node_dir = str(NODE_BIN) if NODE_BIN.is_dir() else ""
    env["PATH"] = os.pathsep.join(p for p in [node_dir, "/usr/local/bin", "/usr/bin", "/bin", env.get("PATH", "")] if p)
    env["npm_config_cache"] = str(NPM_CACHE)
    env["TMPDIR"] = str(TMP_DIR)
    env["npm_config_update_notifier"] = "false"
    env["npm_config_audit"] = "false"
    env["npm_config_fund"] = "false"
    return env


def check_no_symlinks(directory: Path) -> None:
    for current, dirs, files in os.walk(directory, followlinks=False):
        if Path(current) == directory:
            dirs[:] = [name for name in dirs if name not in EXCLUDED]
            files = [name for name in files if name not in EXCLUDED]
        for name in dirs + files:
            if name in EXCLUDED and Path(current) == directory:
                continue
            full = Path(current) / name
            if full.is_symlink():
                raise RuntimeError(f"Refusing symlink in web source: {full}")


def sync_sources() -> None:
    check_no_symlinks(WEB_SRC)
    if SANDBOX_WEB.is_symlink():
        SANDBOX_WEB.unlink()
    elif SANDBOX_WEB.exists():
        shutil.rmtree(SANDBOX_WEB)
    SANDBOX_WEB.parent.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    NPM_CACHE.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        WEB_SRC,
        SANDBOX_WEB,
        ignore=shutil.ignore_patterns(*sorted(EXCLUDED)),
        symlinks=False,
    )


def run(cmd: list[str], env: dict[str, str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=SANDBOX_WEB, env=env, check=True)


def ensure_dependencies(env: dict[str, str], force_install: bool = False) -> None:
    has_lock = (WEB_SRC / "package-lock.json").is_file()
    if force_install or not has_lock:
        run(["npm", "install", "--no-audit", "--no-fund"], env)
        shutil.copy2(SANDBOX_WEB / "package-lock.json", WEB_SRC / "package-lock.json")
        print(f"Copied package-lock.json to {WEB_SRC / 'package-lock.json'}", flush=True)
    else:
        run(["npm", "ci", "--no-audit", "--no-fund"], env)


def collect_licenses(dist_dir: Path) -> None:
    pkg = json.loads((SANDBOX_WEB / "package.json").read_text(encoding="utf-8"))
    names = sorted(set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {})))
    out: list[str] = ["Third-party licenses for tm-board2-web\n", "=" * 40 + "\n"]
    for name in names:
        mod_dir = SANDBOX_WEB / "node_modules" / Path(name)
        pj_path = mod_dir / "package.json"
        if not pj_path.is_file():
            continue
        meta = json.loads(pj_path.read_text(encoding="utf-8"))
        lic = meta.get("license") or meta.get("licenses") or "UNKNOWN"
        out.append(f"\nPackage: {meta.get('name', name)}@{meta.get('version', '')}\nLicense: {lic}\n")
        candidates = sorted(
            p for p in mod_dir.iterdir()
            if p.is_file() and p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING"))
        )
        for lic_file in candidates[:3]:
            text = lic_file.read_text(encoding="utf-8", errors="replace")[:MAX_LICENSE_CHARS]
            out.append(f"--- {lic_file.name} ---\n{text}\n")
        if not candidates and meta.get("licenseFile"):
            lic_file = mod_dir / str(meta["licenseFile"])
            if lic_file.is_file():
                out.append(f"--- {lic_file.name} ---\n{lic_file.read_text(encoding='utf-8', errors='replace')[:MAX_LICENSE_CHARS]}\n")
    (dist_dir / "THIRD_PARTY_LICENSES.txt").write_text("".join(out), encoding="utf-8")


def publish_dist() -> None:
    built = SANDBOX_WEB / "dist"
    if not (built / "index.html").is_file():
        raise RuntimeError("Sandbox build did not produce dist/index.html")
    if DIST_TARGET.is_symlink():
        raise RuntimeError(f"Refusing symlink dist target: {DIST_TARGET}")
    if DIST_TARGET.exists():
        shutil.rmtree(DIST_TARGET)
    DIST_TARGET.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(built, DIST_TARGET, symlinks=False)
    collect_licenses(DIST_TARGET)
    print(f"Published build output to {DIST_TARGET}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="build", choices=["build", "test", "typecheck", "install"])
    args = parser.parse_args()
    env = build_env()
    sync_sources()
    ensure_dependencies(env, force_install=args.action == "install")
    bindir = SANDBOX_WEB / "node_modules" / ".bin"
    if args.action == "install":
        return 0
    if args.action in ("build", "typecheck"):
        run([str(bindir / "vue-tsc"), "--noEmit"], env)
    if args.action in ("build", "test"):
        run([str(bindir / "vitest"), "run"], env)
    if args.action == "build":
        run([str(bindir / "vite"), "build"], env)
        publish_dist()
    return 0


if __name__ == "__main__":
    sys.exit(main())

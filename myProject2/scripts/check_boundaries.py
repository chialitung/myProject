#!/usr/bin/env python3
"""Pure-stdlib AST dependency boundary checker (plan section 3.4)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_DOMAIN_PKGS = ("sqlite3", "fastapi", "httpx", "starlette")


def _module_parts(rel_path: Path) -> tuple[list[str], list[str]]:
    pkg = list(rel_path.parent.parts)
    if rel_path.name == "__init__.py":
        return pkg, pkg
    return pkg, list(rel_path.with_suffix("").parts)


def _boundary_of(parts: list[str]) -> str:
    if len(parts) >= 3 and parts[0] == "app" and parts[1] in ("modules", "platform"):
        return ".".join(parts[:3])
    return ".".join(parts)


def _resolve_from(pkg_parts: list[str], level: int, module: str | None) -> list[str] | None:
    if level <= 0:
        return module.split(".") if module else []
    trim = level - 1
    if trim > len(pkg_parts):
        return None
    base = pkg_parts[: len(pkg_parts) - trim]
    return base + (module.split(".") if module else [])


def _starts(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(prefix + ".")


def check_source(source: str, rel_path: Path) -> list[str]:
    rel_parts = list(rel_path.parts)
    pkg_parts, mod_parts = _module_parts(rel_path)
    importer_boundary = _boundary_of(mod_parts)
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{rel_path}:{exc.lineno or 1}: 语法错误 {exc.msg}"]

    is_platform = len(rel_parts) >= 2 and rel_parts[0] == "app" and rel_parts[1] == "platform"
    is_api = len(rel_parts) >= 2 and rel_parts[0] == "app" and rel_parts[1] == "api"
    ctx: str | None = None
    in_domain = False
    if (
        len(rel_parts) >= 4 and rel_parts[0] == "app" and rel_parts[1] == "modules"
        and rel_parts[3] == "domain"
    ):
        ctx = rel_parts[2]
        in_domain = True

    problems: list[tuple[int, str]] = []

    def inspect_target(target: str, lineno: int, symbols: list[str]) -> None:
        if is_platform and (_starts(target, "app.modules") or _starts(target, "app.api")):
            problems.append((lineno, f"platform 不得 import {target}"))
        if in_domain and any(_starts(target, pkg) for pkg in FORBIDDEN_DOMAIN_PKGS):
            problems.append((lineno, f"domain 不得 import {target}"))
        if target.startswith("app.modules."):
            tparts = target.split(".")
            if ctx is not None:
                for i in range(len(tparts) - 1):
                    if tparts[i] == "infrastructure" and i >= 3 and tparts[i - 1] != ctx:
                        problems.append((lineno, f"domain 不得 import 其他上下文 infrastructure: {target}"))
                        break
                if len(tparts) >= 3 and tparts[2] != ctx:
                    other = tparts[2]
                    allowed = _starts(target, f"app.modules.{other}.queries")
                    if not allowed:
                        problems.append(
                            (lineno, f"跨上下文 import 只能引用 app.modules.{other}.queries: {target}")
                        )
        if is_api and _starts(target, "sqlite3"):
            problems.append((lineno, "app/api 不得直接 import sqlite3"))

        t_boundary = _boundary_of(target.split("."))
        for sym in symbols:
            if sym.startswith("_") and t_boundary != importer_boundary:
                problems.append((lineno, f"禁止跨模块 import 私有符号: {target}.{sym}"))
        last_seg = target.split(".")[-1] if target else ""
        if not symbols and last_seg.startswith("_") and t_boundary != importer_boundary:
            problems.append((lineno, f"禁止跨模块 import 私有模块: {target}"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                inspect_target(alias.name, node.lineno, [])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            resolved = _resolve_from(pkg_parts, node.level, node.module)
            if resolved is None:
                problems.append((node.lineno, f"相对 import 层级越界: level={node.level}"))
                continue
            target = ".".join(resolved)
            symbols = [a.name for a in node.names]
            inspect_target(target, node.lineno, symbols)
            if is_api and not target and any(s == "sqlite3" for s in symbols):
                problems.append((node.lineno, "app/api 不得直接 import sqlite3"))

    return [f"{rel_path}:{ln}: {msg}" for ln, msg in sorted(problems)]


def check_file(path: Path, *, root: Path = ROOT) -> list[str]:
    path = Path(path)
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        rel = Path("app") / path.name
    source = path.read_text(encoding="utf-8")
    return [line.replace(f"{rel}:", f"{path}:", 1) for line in check_source(source, rel)]


def iter_python_files(paths: list[Path], root: Path) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        target = p if p.is_absolute() else root / p
        if target.is_dir():
            files.extend(sorted(target.rglob("*.py")))
        elif target.is_file():
            files.append(target)
    return files


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if len(argv) >= 2 and argv[0] == "--root":
        root = Path(argv[1]).resolve()
        argv = argv[2:]
    paths = [Path(a) for a in argv] or [root / "app"]
    violations: list[str] = []
    for file in iter_python_files(paths, root):
        violations.extend(check_file(file, root=root))
    for line in violations:
        print(line)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())

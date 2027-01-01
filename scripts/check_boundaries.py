#!/usr/bin/env python3
"""Pure-stdlib AST dependency boundary checker (plan section 3.4)."""

from __future__ import annotations

import ast
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINTS = ("app.bootstrap", "app.api", "app.main", "app.cli", "app.__main__")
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


# Permitted sibling imports for database, index and model layers. Entry points compose them.
INTERNAL_IMPORTS = {
    "app.platform.db": {
        "connections": set(),
        "schema": set(),
        "engine": {"connections", "schema"},
        "migrate": {"connections", "schema"},
    },
    "app.modules.knowledge": {
        "index_store": {"infrastructure"},
        "index_writer": {"index_store"},
        "queries": {"index_store"},
        "entity_sync": {"index_store", "index_writer"},
        "version_index": {"extractors", "index_store", "index_writer"},
    },
    "app.modules.ai": {
        "model_contracts": set(),
        "providers": {"model_contracts", "config", "errors", "jsonutil", "prompts"},
        "provider_factory": {"model_contracts", "providers", "config"},
        "calls": {"model_contracts", "provider_factory", "config", "errors", "jsonutil"},
    },
}

# Keep context edges and file edges separate by using their fully qualified names.
Edges = dict[tuple[str, str], tuple[Path, int]]


def check_source(source: str, rel_path: Path, *, edges: Edges | None = None) -> list[str]:
    rel_parts = list(rel_path.parts)
    pkg_parts, mod_parts = _module_parts(rel_path)
    importer_boundary = _boundary_of(mod_parts)
    importer = ".".join(mod_parts)
    internal = INTERNAL_IMPORTS.get(importer_boundary, {}) if len(mod_parts) >= 4 else {}
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{rel_path}:{exc.lineno or 1}: 语法错误 {exc.msg}"]

    is_platform = len(rel_parts) >= 2 and rel_parts[0] == "app" and rel_parts[1] == "platform"
    is_module = rel_parts[:2] == ["app", "modules"]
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
        targets = [target]
        if target in ("app", "app.modules", "app.modules.ai.pipeline") or (internal and target == importer_boundary):
            targets.extend(f"{target}.{sym}" for sym in symbols)
        for dependency in targets:
            if (is_module or is_platform) and any(
                _starts(dependency, prefix) for prefix in ENTRY_POINTS
            ):
                problems.append((lineno, f"底层模块不得反向引用入口或装配层 {dependency}"))
            if is_platform and _starts(dependency, "app.modules"):
                problems.append((lineno, f"platform 不得 import {dependency}"))
            if internal and dependency.startswith(importer_boundary + "."):
                sibling = dependency.split(".")[3]
                allowed = internal.get(mod_parts[3])
                if allowed is not None and sibling not in allowed:
                    problems.append((lineno, f"{importer} 不得反向或跨层引用 {dependency}"))
                if (importer.startswith("app.modules.ai.pipeline.") and importer != "app.modules.ai.pipeline.material"
                        and dependency == "app.modules.ai.pipeline.material"):
                    problems.append((lineno, "材料处理步骤不得反向引用流程入口"))
                if edges is not None and dependency != importer:
                    edges.setdefault((importer, dependency), (rel_path, lineno))
            if edges is not None and is_module and dependency.startswith("app.modules."):
                other = _boundary_of(dependency.split("."))
                if other != importer_boundary:
                    edges.setdefault((importer_boundary, other), (rel_path, lineno))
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


def check_cycles(edges: Edges) -> list[str]:
    graph = TopologicalSorter()
    for src, dst in edges:
        graph.add(dst, src)
    try:
        graph.prepare()
    except CycleError as exc:
        cycle = exc.args[1]
        issues = []
        for src, dst in zip(cycle, cycle[1:]):
            path, line = edges[src, dst]
            issues.append(f"{path}:{line}: 业务模块循环依赖 {src} -> {dst}")
        return issues
    return []


def check_file(path: Path, *, root: Path = ROOT, edges: Edges | None = None) -> list[str]:
    path = Path(path)
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        rel = Path("app") / path.name
    source = path.read_text(encoding="utf-8")
    return [line.replace(f"{rel}:", f"{path}:", 1) for line in check_source(source, rel, edges=edges)]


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
    edges: Edges = {}
    for file in iter_python_files(paths, root):
        violations.extend(check_file(file, root=root, edges=edges))
    violations.extend(check_cycles(edges))
    for line in violations:
        print(line)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_boundaries  # noqa: E402


def _write(root: Path, rel: str, content: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_boundary_checker_catches_relative_and_absolute_violations(tmp_path, capsys):
    root = tmp_path
    bad_platform = _write(root, "app/platform/pbad.py", "from ..modules.records.domain import validate_task\n")
    bad_domain = _write(
        root,
        "app/modules/records/domain/dbad.py",
        "import sqlite3\nfrom fastapi import APIRouter\n"
        "from starlette.responses import Response\nimport httpx\n"
        "from ...ai.infrastructure import gateway\n"
        "from app.modules.workspace.domain import validate_module\n",
    )
    bad_api = _write(root, "app/api/ab.py", "from sqlite3 import connect\n")
    bad_priv = _write(
        root,
        "app/modules/records/application/svc.py",
        "from app.platform.jobs.queue import _internal\n",
    )

    good_domain = _write(
        root,
        "app/modules/records/domain/good.py",
        "import math\nfrom app.domain_common import ident\nfrom .validators import validate_task\n"
        "from app.modules.records.domain.validators import validate_record\n",
    )
    same_pkg_priv = _write(
        root,
        "app/modules/records/application/ok.py",
        "from ..domain import _helper_same_ctx\n",
    )

    out = capsys.readouterr()
    assert check_boundaries.main(["--root", str(root), "app/modules/records/domain/good.py"]) == 0
    assert check_boundaries.main(["--root", str(root), "app/modules/records/application/ok.py"]) == 0
    capsys.readouterr()

    assert check_boundaries.main(["--root", str(root), "app"]) == 1
    text = capsys.readouterr().out
    for f in (bad_platform, bad_domain, bad_api, bad_priv):
        assert f"{f}:" in text
    assert ":1:" in text and ":2:" in text
    for line in text.strip().splitlines():
        path_part, line_part, reason = line.split(":", 2)
        assert line_part.isdigit() and reason.strip()


def test_relative_import_resolution_for_private_symbol():
    issues = check_boundaries.check_source(
        "from ...db.engine import _hidden\nfrom ..other_pkg.util import _same_boundary\n",
        Path("app/platform/jobs/sub/worker.py"),
    )
    assert len(issues) == 1 and "_hidden" in issues[0] and "_same_boundary" not in issues[0]


def test_current_app_has_zero_boundary_violations():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_boundaries.py")],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_domain_packages_have_no_forbidden_ast_imports():
    import ast

    for rel in ("app/modules/workspace/domain", "app/modules/records/domain"):
        for f in (ROOT / rel).rglob("*.py"):
            tree = ast.parse(f.read_text())
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module] if isinstance(node, ast.ImportFrom) else []
                )
                for m in mods:
                    if m:
                        top = m.split(".")[0]
                        assert top not in ("sqlite3", "fastapi", "httpx", "starlette"), f"{f}: {m}"

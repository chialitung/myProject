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


@pytest.mark.parametrize("source", [
    "from app import bootstrap",
    "from ...api import core",
    "def f():\n    import app.main",
    "from app.bootstrap.context import AppContext",
])
def test_modules_cannot_import_entry_points(source):
    assert check_boundaries.check_source(source, Path("app/modules/workspace/service.py"))


def test_context_cycle_includes_local_and_package_imports(tmp_path, capsys):
    _write(tmp_path, "app/modules/a/x.py", "from app.modules import b")
    _write(tmp_path, "app/modules/b/y.py", "def f():\n    from ..c import helper")
    args = ["--root", str(tmp_path)]
    assert check_boundaries.main(args) == 0
    _write(tmp_path, "app/modules/c/z.py", "import app.modules.a.x")
    assert check_boundaries.main(args) == 1
    output = capsys.readouterr().out
    assert output.count("业务模块循环依赖") == 3
    assert "b/y.py:2:" in output


@pytest.mark.parametrize(("module", "source"), [
    ("knowledge/index_store", "from . import service"),
    ("knowledge/entity_sync", "from app.modules.knowledge.file_indexer import sync_versions"),
    ("knowledge/queries", "def f():\n    from . import entity_sync"),
    ("ai/model_contracts", "from . import providers"),
    ("ai/providers", "from app.modules.ai.gateway import LlmRequest"),
    ("ai/calls", "from .providers import DeepSeekProvider"),
])
def test_index_and_model_layers_reject_reverse_dependencies(module, source):
    issues = check_boundaries.check_source(source, Path(f"app/modules/{module}.py"))
    assert any("跨层" in issue for issue in issues)


def test_knowledge_internal_cycle_includes_local_imports(tmp_path, capsys):
    _write(tmp_path, "app/modules/knowledge/a.py", "from . import b")
    _write(tmp_path, "app/modules/knowledge/b.py", "def work():\n    from .a import query")
    assert check_boundaries.main(["--root", str(tmp_path)]) == 1
    assert capsys.readouterr().out.count("业务模块循环依赖") == 2


@pytest.mark.parametrize("source", [
    "from app.modules.ai.pipeline.material import split_in_half_with_pos",
    "def run():\n    from . import material",
])
def test_material_stages_do_not_import_orchestration(source):
    issues = check_boundaries.check_source(source, Path("app/modules/ai/pipeline/layered.py"))
    assert any("流程入口" in issue for issue in issues)


@pytest.mark.parametrize(("module", "source"), [
    ("connections", "from . import schema"),
    ("engine", "def probe():\n    from app.platform.db.migrate import latest_version"),
    ("migrate", "from app.platform.db import engine"),
    ("schema", "import app.platform.db.connections"),
])
def test_db_connection_and_migration_import_directions(module, source):
    issues = check_boundaries.check_source(source, Path(f"app/platform/db/{module}.py"))
    assert any("跨层" in issue for issue in issues)

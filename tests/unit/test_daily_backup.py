"""Daily production backup command: online backup, same-day skip, 7-successful retention."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.modules.migration import daily_backup
from app.modules.migration.daily_backup import run_daily_backup
from app.modules.migration.service import list_backups, resolve_backup_file
from app.platform.db.migrate import migrate, verify_database

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def sample_db(tmp_path: Path) -> Path:
    db = tmp_path / "db" / "board.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    migrate(db)
    return db


def _daily_names(db: Path) -> list[str]:
    bdir = db.parent.parent / "backups"
    return sorted(p.name for p in bdir.glob("backup-????-??-??.sqlite3") if p.is_file())


def test_create_and_same_day_skip_keeps_mtime(sample_db: Path) -> None:
    first = run_daily_backup(sample_db, today="2026-12-23")
    assert first["ok"] and first["action"] == "created" and not first["skipped"]
    target = Path(first["file"])
    assert target.name == "backup-2026-12-23.sqlite3"
    assert target.stat().st_nlink == 1
    assert verify_database(target)["ok"]
    before_mtime = target.stat().st_mtime_ns

    second = run_daily_backup(sample_db, today="2026-12-23")
    assert second["ok"] and second["skipped"] and second["action"] == "verified-existing"
    assert second["sha256"] == first["sha256"]
    assert target.stat().st_mtime_ns == before_mtime
    assert _daily_names(sample_db) == ["backup-2026-12-23.sqlite3"]


def test_retains_latest_7_successful_and_leaves_manual_files(sample_db: Path) -> None:
    days = [
        "2026-11-15", "2026-11-20", "2026-11-21", "2026-12-01", "2026-12-03",
        "2026-12-05", "2026-12-10", "2026-12-12", "2026-12-13", "2026-12-14",
    ]
    for d in days:
        res = run_daily_backup(sample_db, today=d, keep=7)
        assert res["ok"]

    bdir = sample_db.parent.parent / "backups"
    manual = bdir / "backup-20261101-120000-a1b2c3d4.sqlite3"
    pre_migrate = bdir / "pre-migrate-20261101-000000-1.sqlite3"
    manual.write_bytes(b"manual-backup-keep")
    pre_migrate.write_bytes(b"pre-migrate-keep")

    last = run_daily_backup(sample_db, today="2026-12-14", keep=7)
    expected_dates = sorted(days, reverse=True)[:7]
    expected_names = sorted(f"backup-{d}.sqlite3" for d in expected_dates)
    assert _daily_names(sample_db) == expected_names
    assert last["kept"] == 7
    assert manual.exists() and manual.read_bytes() == b"manual-backup-keep"
    assert pre_migrate.exists()


def test_backup_visible_and_downloadable_in_web_list(sample_db: Path) -> None:
    res = run_daily_backup(sample_db, today="2026-12-23")
    listed = list_backups(sample_db)
    names = [item["file_name"] for item in listed]
    assert res["file_name"] in names
    resolved = resolve_backup_file(sample_db, res["file_name"])
    assert resolved == Path(res["file"])


def test_failed_verify_does_not_prune_or_leave_partial(sample_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(1, 8):
        run_daily_backup(sample_db, today=f"2026-12-{i:02d}")
    names_before = _daily_names(sample_db)
    assert len(names_before) == 7

    monkeypatch.setattr(daily_backup, "verify_database", lambda path: {"ok": False, "integrity_check": "boom", "schema_version": 1})
    with pytest.raises(RuntimeError):
        run_daily_backup(sample_db, today="2026-12-23")

    assert _daily_names(sample_db) == names_before
    bdir = sample_db.parent.parent / "backups"
    leftovers = [p.name for p in bdir.iterdir() if ".tmp" in p.name or p.name.startswith(".backup")]
    assert leftovers == []


def test_corrupt_existing_today_file_is_replaced_atomically(sample_db: Path) -> None:
    first = run_daily_backup(sample_db, today="2026-12-23")
    target = Path(first["file"])
    target.write_bytes(b"corrupted-not-sqlite")

    repaired = run_daily_backup(sample_db, today="2026-12-23")
    assert repaired["ok"] and repaired["action"] == "created" and not repaired["skipped"]
    assert verify_database(target)["ok"]


def test_cli_daily_backup_subprocess(sample_db: Path) -> None:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-B", "-m", "app", "--db", str(sample_db), "daily-backup", "--keep", "7"]

    r1 = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert r1.returncode == 0, r1.stderr
    j1 = json.loads(r1.stdout.strip())
    assert j1["ok"] is True and j1["skipped"] is False and j1["keep"] == 7

    r2 = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert r2.returncode == 0, r2.stderr
    j2 = json.loads(r2.stdout.strip())
    assert j2["ok"] is True and j2["skipped"] is True

    missing = sample_db.parent / "missing.sqlite3"
    r3 = subprocess.run(
        [sys.executable, "-B", "-m", "app", "--db", str(missing), "daily-backup"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    assert r3.returncode == 1
    assert json.loads(r3.stderr.strip())["ok"] is False

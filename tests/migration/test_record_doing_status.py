from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from app.platform.db import migrate

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "migrations" / "versions"
CHILD_TABLES = (
    "task_details",
    "risk_details",
    "agenda_details",
    "agenda_task_links",
    "agenda_risk_links",
    "progress_entries",
)


def snapshot_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = ("records", *CHILD_TABLES)
    return {name: int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]) for name in tables}


def test_v006_expands_status_check_preserves_children_and_restores_from_backup(tmp_path: Path):
    v5_dir = tmp_path / "v5-migrations"
    v5_dir.mkdir()
    for path in MIGRATIONS.glob("v*.py"):
        if int(path.name.split("_")[0][1:]) <= 5:
            shutil.copy2(path, v5_dir / path.name)

    db_path = tmp_path / "db" / "board.sqlite3"
    migrate.migrate(db_path, migrations_dir=v5_dir)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("INSERT INTO modules (id, name, order_no, created_at, updated_at) VALUES (1, 'M', 1, '2026-01-01', '2026-01-01')")
    conn.execute("INSERT INTO stages (id, module_id, stage_key, name, order_no) VALUES (11, 1, 'dev', 'S', 1)")
    conn.executemany(
        "INSERT INTO records (id, kind, title, status, module_id, stage_id, owner, order_no, due_date, created_at, updated_at, need_info, revision) VALUES (?, ?, ?, ?, 1, 11, '甲', 1, '2026-02-01', '2026-01-01', '2026-01-01', 0, 1)",
        [
            (1, "task", "任务", "doing"),
            (2, "risk", "风险", "open"),
            (3, "agenda", "事项", "open"),
        ],
    )
    conn.execute("INSERT INTO task_details (record_id, detail, result) VALUES (1, '详情', '')")
    conn.execute("INSERT INTO risk_details (record_id, description, action, note) VALUES (2, '风险描述', '规避', '')")
    conn.execute("INSERT INTO agenda_details (record_id, agenda_type) VALUES (3, 'communicate')")
    conn.execute("INSERT INTO agenda_task_links (agenda_id, task_id) VALUES (3, 1)")
    conn.execute("INSERT INTO agenda_risk_links (agenda_id, risk_id) VALUES (3, 2)")
    conn.execute("INSERT INTO progress_entries (record_id, id, entry_date, body) VALUES (1, 'p1', '2026-01-02', '推进')")
    conn.commit()

    before = snapshot_counts(conn)
    assert before == {
        "records": 3,
        "task_details": 1,
        "risk_details": 1,
        "agenda_details": 1,
        "agenda_task_links": 1,
        "agenda_risk_links": 1,
        "progress_entries": 1,
    }
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE records SET status='doing' WHERE id=2")
    conn.rollback()
    conn.close()

    backups = tmp_path / "backups"
    assert migrate.migrate(db_path, migrations_dir=MIGRATIONS, backup_dir=backups) == 7
    backup_files = sorted(backups.glob("pre-migrate-*.sqlite3"))
    assert len(backup_files) == 1
    assert migrate.verify_database(backup_files[0])["schema_version"] == 5

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys=ON")
    assert snapshot_counts(conn) == before
    assert conn.execute("SELECT detail FROM task_details WHERE record_id=1").fetchone()[0] == "详情"
    assert conn.execute("SELECT COUNT(*) FROM progress_entries WHERE record_id=1 AND id='p1'").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT schema_version FROM workspace_meta WHERE id=1").fetchone()[0] == 7

    conn.execute("UPDATE records SET status='doing' WHERE id=2")
    conn.execute("UPDATE records SET status='doing' WHERE id=3")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE records SET status='todo' WHERE id=2")
    conn.rollback()
    conn.close()

    restored = tmp_path / "restored" / "board.sqlite3"
    restored.parent.mkdir(parents=True)
    shutil.copy2(backup_files[0], restored)
    rconn = sqlite3.connect(restored)
    rconn.execute("PRAGMA foreign_keys=ON")
    assert snapshot_counts(rconn) == before
    with pytest.raises(sqlite3.IntegrityError):
        rconn.execute("UPDATE records SET status='doing' WHERE id=2")
    rconn.close()


def test_v006_failure_rolls_back_without_partial_table_or_fk_state(tmp_path: Path):
    v5_dir = tmp_path / "v5-migrations"
    v5_dir.mkdir()
    for path in MIGRATIONS.glob("v*.py"):
        if int(path.name.split("_")[0][1:]) <= 5:
            shutil.copy2(path, v5_dir / path.name)
    db_path = tmp_path / "board.sqlite3"
    migrate.migrate(db_path, migrations_dir=v5_dir)
    only_v6_dir = tmp_path / "only-v6"
    only_v6_dir.mkdir()
    shutil.copy2(MIGRATIONS / "v006_record_doing_status.py", only_v6_dir / "v006_record_doing_status.py")
    spec_path = only_v6_dir / "v006_record_doing_status.py"
    spec_path.write_text(
        spec_path.read_text(encoding="utf-8").replace(
            'conn.execute("ALTER TABLE records_new_status_check RENAME TO records")',
            'raise RuntimeError("simulated migration failure")',
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="simulated migration failure"):
        migrate.migrate(db_path, migrations_dir=only_v6_dir, backup_dir=tmp_path / "backups")

    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "records_new_status_check" not in tables
    assert migrate.current_version(conn) == 5
    conn.close()

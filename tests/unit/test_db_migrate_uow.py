from __future__ import annotations

import concurrent.futures
import shutil
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from app.errors import AppError
from app.platform.db import engine
from app.platform.db.migrate import (
    MigrationError,
    backup_database,
    discover,
    latest_version,
    migrate,
    verify_database,
)
from app.platform.db.uow import UnitOfWork

EXPECTED_TABLES = {
    "projects", "modules", "stages", "stakeholders", "records",
    "task_details", "risk_details", "agenda_details", "agenda_task_links",
    "agenda_risk_links", "progress_entries", "record_links", "tombstones",
    "id_alloc", "workspace_meta", "audit_log", "idempotency_keys",
    "outbox_events", "job_queue", "saved_views", "schema_migrations",
    "requirements", "requirement_progress", "requirement_links", "record_fts",
}


def test_v001_schema_tables_indexes_fts_and_pragmas(tmp_path):
    db = tmp_path / "db" / "board.sqlite3"
    assert migrate(db) == latest_version()
    assert migrate(db) == latest_version()
    conn = engine.connect(db)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert EXPECTED_TABLES <= tables
        fts_def = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='record_fts'"
        ).fetchone()[0]
        assert "trigram" in fts_def and "kind UNINDEXED" in fts_def

        conn.execute(
            "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (1, ?, ?, ?, ?)",
            ("开发风险分析与上线保障", "合成正文", "张三", "risk"),
        )
        assert conn.execute(
            "SELECT rowid FROM record_fts WHERE record_fts MATCH ?", ("开发风险",)
        ).fetchall()[0][0] == 1
        assert conn.execute(
            "SELECT rowid FROM record_fts WHERE title LIKE ?", ("%风险%",)
        ).fetchone()[0] == 1

        for idx_table in ("modules", "stages", "records", "record_links", "audit_log", "job_queue", "outbox_events"):
            assert conn.execute(f"PRAGMA index_list({idx_table})").fetchall(), idx_table

        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        kinds = {r[0] for r in conn.execute("SELECT kind FROM id_alloc")}
        assert {"module", "stage", "record"} <= kinds
        meta = conn.execute("SELECT id, revision FROM workspace_meta").fetchone()
        assert meta[0] == 1 and meta[1] == 0
    finally:
        conn.close()
    report = verify_database(db)
    assert report["ok"] is True


def test_schema_has_expected_indexes_and_checks(tmp_path):
    db = tmp_path / "b.sqlite3"
    migrate(db)
    conn = engine.connect(db)
    try:
        with pytest.raises(Exception):
            conn.execute("INSERT INTO modules (id, project_id, name) VALUES (2, 2, 'x')")
        with pytest.raises(Exception):
            conn.execute("INSERT INTO modules (id, project_id, name, archived) VALUES (2, 1, 'x', 5)")
        with pytest.raises(Exception):
            conn.execute(
                "INSERT INTO records (id, kind, title, status) VALUES (1, 'task', 't', 'open')"
            )
        with pytest.raises(Exception):
            conn.execute(
                "INSERT INTO record_links (src_kind, src_id, dst_kind, dst_id, type, created_at) "
                "VALUES ('task', 3, 'task', 3, 'related', '2026-01-01')"
            )
    finally:
        conn.close()


def test_migration_checksum_mismatch_and_pre_migrate_backup(tmp_path):
    real_migs = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    migs = tmp_path / "migs"
    migs.mkdir()
    shutil.copy2(real_migs / "v001_init.py", migs / "v001_init.py")

    db = tmp_path / "db" / "board.sqlite3"
    backups = tmp_path / "backups"
    assert migrate(db, migrations_dir=migs, backup_dir=backups) == 1
    with UnitOfWork(db) as uow:
        uow.conn.execute("INSERT INTO projects (id, name, updated_at) VALUES (1, '项目甲', '2026-01-01')")

    (migs / "v002_more.py").write_text(
        "version = 2\nname = 'more'\n"
        "def up(conn):\n    conn.execute('CREATE TABLE extra_t (id INTEGER PRIMARY KEY)')\n",
        encoding="utf-8",
    )
    assert migrate(db, migrations_dir=migs, backup_dir=backups) == 2
    baks = list(backups.glob("pre-migrate-*.sqlite3"))
    assert len(baks) == 1
    assert verify_database(baks[0])["ok"] is True

    # Backup is restorable into a fresh DB and preserves pre-v2 data.
    restored = tmp_path / "restored.sqlite3"
    src = engine.connect(baks[0], readonly=True)
    try:
        import sqlite3

        dst = sqlite3.connect(restored)
        src.backup(dst)
        dst.close()
    finally:
        src.close()
    rconn = sqlite3.connect(restored)
    assert rconn.execute("SELECT name FROM projects WHERE id=1").fetchone()[0] == "项目甲"
    rconn.close()

    # Second run is idempotent and creates no extra backups.
    assert migrate(db, migrations_dir=migs, backup_dir=backups) == 2
    assert len(list(backups.glob("pre-migrate-*.sqlite3"))) == 1

    # Tamper stored checksum -> refuse migration.
    conn = engine.connect(db)
    conn.execute("UPDATE schema_migrations SET checksum='deadbeef' WHERE version=1")
    conn.close()
    with pytest.raises(MigrationError, match="checksum"):
        migrate(db, migrations_dir=migs, backup_dir=backups)


def test_v003_to_v004_future_modules_preserves_formal_data(tmp_path):
    from app.modules.workspace.queries import list_modules

    real_migs = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    migs = tmp_path / "migs"
    migs.mkdir()
    for fname in ("v001_init.py", "v002_knowledge_ai.py", "v003_reports_reminders.py"):
        shutil.copy2(real_migs / fname, migs / fname)

    db = tmp_path / "db" / "board.sqlite3"
    assert migrate(db, migrations_dir=migs, backup_dir=tmp_path / "backups") == 3
    conn = engine.connect(db)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (10, '既有正式模块')")
        conn.execute(
            "INSERT INTO requirements (id, module_id, title, requester, proposed_at, description, "
            "status, updated_at) VALUES ('REQ-V3', 10, '既有需求', '张三', '2026-12-01', '描述', 'review', '2026-12-01')"
        )
    finally:
        conn.close()

    shutil.copy2(real_migs / "v004_future_modules.py", migs / "v004_future_modules.py")
    assert migrate(db, migrations_dir=migs, backup_dir=tmp_path / "backups") == 4

    conn = engine.connect(db)
    try:
        row = conn.execute("SELECT name, kind, deleted FROM modules WHERE id = 10").fetchone()
        assert tuple(row) == ("既有正式模块", "formal", 0)
        req = conn.execute("SELECT title, module_id FROM requirements WHERE id = 'REQ-V3'").fetchone()
        assert tuple(req) == ("既有需求", 10)
        conn.execute("INSERT INTO modules (id, name, kind) VALUES (11, '未来模块', 'future')")
        assert [m["id"] for m in list_modules(conn)] == [10]
        with pytest.raises(Exception):
            conn.execute("INSERT INTO modules (id, name, kind) VALUES (12, '坏类型', 'unknown')")
        with pytest.raises(Exception):
            conn.execute("INSERT INTO modules (id, name, deleted) VALUES (13, '坏标记', 2)")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_backup_restore_check_verification(tmp_path):
    db = tmp_path / "a" / "board.sqlite3"
    migrate(db)
    with UnitOfWork(db) as uow:
        uow.conn.execute("INSERT INTO modules (id, name) VALUES (10, '模块甲')")
    dest = tmp_path / "backups" / "manual.sqlite3"
    backup_database(db, dest)
    assert verify_database(dest)["ok"]
    conn = engine.connect(dest, readonly=True)
    assert conn.execute("SELECT name FROM modules WHERE id=10").fetchone()[0] == "模块甲"
    conn.close()


def test_uow_rollback_revision_and_outbox(tmp_path):
    db = tmp_path / "db" / "b.sqlite3"
    migrate(db)
    with pytest.raises(RuntimeError):
        with UnitOfWork(db) as uow:
            uow.conn.execute("INSERT INTO modules (id, name) VALUES (1, 'A')")
            uow.conn.execute("INSERT INTO modules (id, name) VALUES (2, 'B')")
            uow.add_audit("create", "module", 1, after={"name": "A"})
            uow.add_outbox("module.changed", {"ids": [1]})
            raise RuntimeError("mid-tx failure")

    with engine.connection(db) as conn:
        assert engine.current_revision(conn) == 0
        assert conn.execute("SELECT COUNT(*) FROM modules").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0] == 0

    with UnitOfWork(db) as uow:
        uow.conn.execute("INSERT INTO modules (id, name) VALUES (1, 'A')")
        uow.conn.execute("UPDATE modules SET name='A2' WHERE id=1")
        uow.add_audit("update", "module", 1, before={"name": "A"}, after={"name": "A2"})
        uow.add_outbox("module.changed", {"ids": [1]})
        uow.add_outbox("module.changed", {"ids": [1, 2]})
        assert uow.revision == 0  # not yet committed

    with engine.connection(db) as conn:
        assert engine.current_revision(conn) == 1
        assert conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0] == 2
        assert conn.execute("SELECT workspace_revision FROM audit_log").fetchone()[0] == 1

    # Read-only UoW does not bump revision.
    with UnitOfWork(db) as uow:
        uow.conn.execute("SELECT * FROM modules").fetchall()
    with engine.connection(db) as conn:
        assert engine.current_revision(conn) == 1


def test_concurrent_uow_writes_no_lock_errors_and_exact_revision(tmp_path):
    db = tmp_path / "db" / "b.sqlite3"
    migrate(db)
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker(tid: int):
        for i in range(8):
            try:
                with UnitOfWork(db) as uow:
                    uow.conn.execute(
                        "INSERT INTO stakeholders (id, name) VALUES (?, ?)",
                        (tid * 100 + i + 1, f"人{tid}-{i}"),
                    )
                    uow.add_outbox("stakeholder.changed", {"ids": [tid * 100 + i + 1]})
            except Exception as exc:  # pragma: no cover
                with lock:
                    errors.append(exc)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    with engine.connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM stakeholders").fetchone()[0] == 80
        assert engine.current_revision(conn) == 80
        assert conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0] == 80


def test_alloc_id_1000_concurrent_unique_and_tombstone_guard(tmp_path):
    db = tmp_path / "db" / "b.sqlite3"
    migrate(db)
    allocated: list[int] = []
    lock = threading.Lock()

    def worker():
        local = []
        for _ in range(100):
            with UnitOfWork(db) as uow:
                local.append(uow.alloc_id("task"))
        with lock:
            allocated.extend(local)

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(worker) for _ in range(10)]
        for f in futs:
            f.result(timeout=30)
    assert len(allocated) == 1000 and len(set(allocated)) == 1000
    assert min(allocated) >= 1 and max(allocated) == 1000

    with UnitOfWork(db) as uow:
        uow.add_tombstone("task", 500, "旧任务")
    with UnitOfWork(db) as uow:
        with pytest.raises(AppError) as ei:
            uow.ensure_id_available("task", 500)
        assert ei.value.code == "retired_id" and ei.value.http_status == 409
        uow.rollback()
    with UnitOfWork(db) as uow:
        uow.ensure_id_available("task", 1001)


@given(seed_seq=st.lists(st.integers(min_value=1, max_value=10**6), min_size=1, max_size=1))
@settings(max_examples=50, deadline=None)
def test_hypothesis_create_delete_200_steps_ids_monotonic_never_reuse(tmp_path_factory, seed_seq):
    steps = 200
    db = tmp_path_factory.mktemp("idseq") / "seq.sqlite3"
    migrate(db)
    live: dict[int, str] = {}
    retired: set[int] = set()
    next_expected = 1

    # 50 examples x 200 steps, committed in batches of 20 steps per UoW.
    import random

    rng = random.Random(seed_seq[0])
    for batch in range(0, steps, 20):
        with UnitOfWork(db) as uow:
            for _ in range(batch, min(steps, batch + 20)):
                do_create = not live or (len(retired) < 150 and rng.random() < 0.62)
                if do_create:
                    uid = uow.alloc_id("task")
                    assert uid >= next_expected
                    assert uid not in retired and uid not in live
                    uow.ensure_id_available("task", uid)
                    live[uid] = f"t{uid}"
                    next_expected = uid + 1
                else:
                    victim = rng.choice(sorted(live))
                    uow.conn.execute("DELETE FROM modules WHERE id = ?", (victim,))
                    uow.add_tombstone("task", victim, live.pop(victim))
                    retired.add(victim)
                    assert victim not in live

    with engine.connection(db) as conn:
        tstone_ids = {r[0] for r in conn.execute("SELECT entity_id FROM tombstones WHERE kind='task'")}
    assert tstone_ids == retired
    assert live.keys().isdisjoint(retired)
    assert max(list(live) + list(retired)) < next_expected


def test_readiness_does_not_create_or_upgrade_database(tmp_path):
    db = tmp_path / "db" / "board.sqlite3"
    assert not engine.readiness_report(db)[0]
    assert not db.exists()

    scripts = tmp_path / "versions"
    scripts.mkdir()
    shutil.copy2(Path(__file__).resolve().parents[2] / "migrations/versions/v001_init.py", scripts)
    assert migrate(db, migrations_dir=scripts) == 1
    before = db.read_bytes()
    ready, info = engine.readiness_report(db)
    assert not ready and info["schema_version"] == 1
    assert info["required_version"] == latest_version() > 1
    assert db.read_bytes() == before
    assert not (tmp_path / "backups").exists()


def test_failed_migration_rolls_back_ddl_and_keeps_version(tmp_path):
    db = tmp_path / "db" / "board.sqlite3"
    scripts = tmp_path / "versions"
    scripts.mkdir()
    shutil.copy2(Path(__file__).resolve().parents[2] / "migrations/versions/v001_init.py", scripts)
    assert migrate(db, migrations_dir=scripts) == 1
    (scripts / "v002_broken.py").write_text(
        "version = 2\n"
        "def up(conn):\n"
        "    conn.execute('CREATE TABLE partial_write (id INTEGER)')\n"
        "    raise RuntimeError('test failure')\n",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="test failure"):
        migrate(db, migrations_dir=scripts)
    with engine.connection(db, readonly=True) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='partial_write'").fetchone()
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 1
    backup, = (tmp_path / "backups").glob("pre-migrate-*.sqlite3")
    assert verify_database(backup)["schema_version"] == 1


def test_catalogue_rejects_ambiguous_versions_before_database_open(tmp_path):
    scripts = tmp_path / "versions"
    scripts.mkdir()
    db = tmp_path / "db" / "board.sqlite3"
    assert discover(scripts) == [] and latest_version(scripts) == 0
    source = "version = 1\ndef up(conn):\n    pass\n"
    (scripts / "v001_a.py").write_text(source, encoding="utf-8")
    (scripts / "v001_b.py").write_text(source, encoding="utf-8")
    with pytest.raises(MigrationError, match="迁移版本号重复"):
        migrate(db, migrations_dir=scripts)
    assert not db.exists()

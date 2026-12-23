from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from app.errors import AppError
from app.modules.migration import service as mig_service
from app.modules.migration.from_backup import (
    LIVE_MESSAGE,
    read_backup_snapshot,
    validate_backup_file,
)
from app.modules.migration.import_apply import current_with_replace_tombstones, load_current_state, plan_import
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork
from tests.migration.v1_synth import build_v1_sqlite, sample_v1_json

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = Path("/home/chialitung/.local/share/tm-board2-dev/venv/bin/python")
LIVE_DIR = Path("/home/chialitung/.local/state/tm-board")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _cli_env() -> dict:
    from app.platform.sandbox import clean_env

    env = clean_env()
    env["PYTHONPATH"] = str(ROOT)
    return env


def test_live_paths_rejected_with_exact_message(tmp_path):
    for candidate in (
        LIVE_DIR / "board.sqlite3",
        LIVE_DIR / "board.test.sqlite3",
        LIVE_DIR / "backups" / "anything.sqlite3",
    ):
        with pytest.raises(AppError) as ei:
            validate_backup_file(candidate)
        assert ei.value.message == LIVE_MESSAGE
        assert ei.value.http_status == 403

    src = build_v1_sqlite(tmp_path / "ok.sqlite3")
    link = tmp_path / "link.sqlite3"
    link.symlink_to(src)
    with pytest.raises(AppError):
        validate_backup_file(link)

    bad = tmp_path / "bad.sqlite3"
    bad.write_bytes(b"not a sqlite header at all")
    with pytest.raises(AppError) as ei:
        validate_backup_file(bad)
    assert ei.value.http_status == 400

    with pytest.raises(AppError):
        validate_backup_file(tmp_path / "missing.sqlite3")


def test_read_backup_snapshot_fields_and_relations(tmp_path):
    src = build_v1_sqlite(tmp_path / "b.sqlite3")
    sha_before = _sha(src)
    snap = read_backup_snapshot(src)
    assert _sha(src) == sha_before
    assert snap["project"]["name"] == "合成迁移项目"
    assert len(snap["modules"]) == 2 and len(snap["stages"]) == 3
    t1 = next(t for t in snap["tasks"] if t["id"] == 1)
    assert t1["title"] == "工作项甲" and t1["stageId"] == 1 and t1["owner"] == "张三"
    # `note: ""` blank field round-trips as empty string, not None.
    m1 = next(m for m in snap["modules"] if m["id"] == 1)
    assert m1["note"] == "" and m1["code"] == "MA"
    assert len(t1["progress"]) == 2
    t2 = next(t for t in snap["tasks"] if t["id"] == 2)
    assert t2["sourceProgress"]["record"] == "risk:1"
    a1 = next(a for a in snap["agenda"] if a["id"] == 1)
    assert a1["taskIds"] == [1] and a1["riskIds"] == [1] and a1["type"] == "decide"
    assert len(snap["recordLinks"]) == 4
    assert len(snap["requirementPool"]["items"]) == 2
    assert snap["_sequences"]["task"] == 50


def test_offline_cli_dry_run_execute_and_json_export_roundtrip(tmp_path):
    src = build_v1_sqlite(tmp_path / "offline-v1.sqlite3")
    src_sha = _sha(src)
    target = tmp_path / "target.sqlite3"
    report_path = tmp_path / "report.json"

    # Default (no --dry-run flag needed) is dry-run.
    p1 = subprocess.run(
        [str(VENV_PY), "-m", "app", "--db", str(target), "migrate-from-backup", "--from-backup", str(src)],
        cwd=ROOT, env=_cli_env(), capture_output=True, text=True, timeout=60,
    )
    assert p1.returncode == 0, p1.stderr + p1.stdout[-2000:]
    dry = json.loads(p1.stdout)
    assert dry["dry_run"] is True and dry["ok"] is True
    assert not target.exists(), "dry-run 不应创建目标库"
    assert _sha(src) == src_sha

    p2 = subprocess.run(
        [
            str(VENV_PY), "-m", "app", "--db", str(target), "migrate-from-backup",
            "--file", str(src), "--execute", "--report", str(report_path),
        ],
        cwd=ROOT, env=_cli_env(), capture_output=True, text=True, timeout=60,
    )
    assert p2.returncode == 0, p2.stderr + p2.stdout[-2000:]
    rep = json.loads(report_path.read_text(encoding="utf-8"))
    assert rep["ok"] is True and rep["dry_run"] is False and rep["target_written"] is True
    assert rep["source_unchanged"] is True and _sha(src) == src_sha
    assert not list(tmp_path.glob("*.importing-*")), ".importing 临时文件未清理"
    ver = rep["verification"]
    assert ver["foreign_key_errors"] == 0
    assert ver["integrity_check"] == "ok" and ver["orphan_links"] == 0
    assert ver["counts_match"] and ver["canonical_digest_match"] and ver["id_alloc_ok"]
    assert ver["id_alloc_next_id"]["record"] >= 50, "sequences 高水位未体现在 id_alloc"

    id_map = rep["id_map"]
    assert id_map["task:1"] == 1 and id_map["task:2"] == 2
    new_risk1 = id_map["risk:1"]
    new_agenda1 = id_map["agenda:1"]
    assert new_risk1 != 1 and new_agenda1 not in (1, new_risk1)

    conn = engine.connect(target, readonly=True)
    try:
        # Link risk:1 -> task:1 must point to remapped risk id (never task 1).
        link_rows = conn.execute(
            "SELECT src_kind, src_id, dst_kind, dst_id FROM record_links WHERE type='related'"
        ).fetchall()
        assert ( "risk", new_risk1, "task", 1 ) in [tuple(r) for r in link_rows]
        # Agenda 1 linked to task 1 and new risk 1.
        ag_new = id_map["agenda:1"]
        ag_tasks = {r[0] for r in conn.execute("SELECT task_id FROM agenda_task_links WHERE agenda_id = ?", (ag_new,))}
        ag_risks = {r[0] for r in conn.execute("SELECT risk_id FROM agenda_risk_links WHERE agenda_id = ?", (ag_new,))}
        assert ag_tasks == {1} and ag_risks == {new_risk1}
        # sourceProgress on task 2 pointed to old risk:1 -> rewritten to new risk id.
        sp_row = conn.execute("SELECT source_progress FROM records WHERE id = 2").fetchone()[0]
        sp = json.loads(sp_row)
        assert sp["record"] == f"risk:{new_risk1}" and sp["progressId"] == "rp1"
        # Missing-date progress body preserved verbatim, date kept non-fabricated.
        pbody = conn.execute(
            "SELECT body, entry_date FROM progress_entries WHERE record_id = 1 AND id = 'p-nodate'"
        ).fetchone()
        assert pbody[0] == "缺日期历史进展正文" and pbody[1] == ""
    finally:
        conn.close()
    # High-water mark: newly allocated record ID cannot be a retired/small remapped collision.
    with UnitOfWork(target) as uow:
        alloc = uow.alloc_id("task")
        assert alloc >= 50

    # Missing-date progress reported as data_issue (not silently dropped).
    assert any(i["field"].endswith("date") for i in rep["data_issues"])

    # 2.0 export-json CLI -> migrate --from-json round-trip.
    exported = tmp_path / "exported-v2.json"
    pe = subprocess.run(
        [str(VENV_PY), "-m", "app", "--db", str(target), "export-json", str(exported)],
        cwd=ROOT, env=_cli_env(), capture_output=True, text=True, timeout=30,
    )
    assert pe.returncode == 0, pe.stderr
    target2 = tmp_path / "target-from-json.sqlite3"
    pm = subprocess.run(
        [str(VENV_PY), "-m", "app", "--db", str(target2), "migrate-from-backup", "--from-json", str(exported), "--execute"],
        cwd=ROOT, env=_cli_env(), capture_output=True, text=True, timeout=60,
    )
    assert pm.returncode == 0, pm.stderr + pm.stdout[-1500:]
    r2 = json.loads(pm.stdout)
    assert r2["ok"] and r2["source"]["kind"] == "json_v2"
    assert r2["applied"]["tasks"] == rep["applied"]["tasks"]


def test_from_json_camelcase_migration(tmp_path):
    jp = tmp_path / "v1.json"
    jp.write_text(json.dumps(sample_v1_json(), ensure_ascii=False), encoding="utf-8")
    target = tmp_path / "t.sqlite3"
    rep = mig_service.migrate_from_backup(from_json=jp, target=target, execute=True)
    assert rep["ok"] and rep["source"]["kind"] == "json_v1"
    assert rep["applied"]["tasks"] == 2 and rep["applied"]["risks"] == 2 and rep["applied"]["agendas"] == 2
    assert rep["applied"]["requirements"] == 2 and rep["applied"]["links"] == 4


def test_existing_target_untouched_on_dry_run_and_on_failure(tmp_path, monkeypatch):
    src = build_v1_sqlite(tmp_path / "src.sqlite3")
    bad_board = sample_v1_json()
    bad_board["tasks"].append({
        "id": 99, "stageId": 1, "title": "坏状态任务", "detail": "x", "owner": "y",
        "dueDate": "2026-12-20", "status": "bogus_status", "orderNo": 99,
    })
    bad_src = tmp_path / "bad-row.sqlite3"
    build_v1_sqlite(bad_src, bad_board)

    target = tmp_path / "existing.sqlite3"
    from app.platform.db.migrate import migrate

    migrate(target)
    with UnitOfWorkHelper(target) as conn:
        conn.execute("INSERT INTO modules (id, name) VALUES (77, '既有模块')")
    sha_before = _sha(target)

    # Dry-run with a hard-excluded incompatible row: 0 target writes, precise issue reported.
    dry = mig_service.migrate_from_backup(from_backup=bad_src, target=target, execute=False)
    assert dry["ok"] is True and dry["target_written"] is False
    assert _sha(target) == sha_before
    hit = [i for i in dry["data_issues"] if i["kind"] == "task" and i["old_id"] == 99]
    assert hit and hit[0]["field"] == "status" and hit[0]["reason"]
    assert hit[0]["action"] == "excluded"

    # Fatal verification failure during --execute: .importing cleaned, existing target SHA unchanged.
    monkeypatch.setattr(mig_service, "verify_migrated_target", lambda *a, **k: {"ok": False, "forced": True})
    fail_rep = mig_service.migrate_from_backup(from_backup=src, target=target, execute=True)
    assert fail_rep["ok"] is False and fail_rep["target_written"] is False
    assert fail_rep["existing_target_unchanged"] is True
    assert _sha(target) == sha_before
    assert not list(tmp_path.glob("*.importing*"))

    monkeypatch.undo()
    # Hard target path error (e.g. target is a symlink) also leaves target untouched.
    sym_target = tmp_path / "sym.sqlite3"
    sym_target.symlink_to(target)
    with pytest.raises(AppError):
        mig_service.migrate_from_backup(from_backup=src, target=sym_target, execute=True)


def test_tombstones_never_reused_by_planner(tmp_path):
    from app.platform.db.migrate import migrate

    db = tmp_path / "db.sqlite3"
    migrate(db)
    c = engine.connect(db)
    try:
        c.execute("INSERT INTO tombstones (kind, entity_id, deleted_at, label) VALUES ('record', 1, '2026-01-01', 'old'), ('record', 3, '2026-01-01', 'old3'), ('module', 1, '2026-01-01', 'm1')")
    finally:
        c.close()
    with engine.connection(db, readonly=True) as conn:
        current = load_current_state(conn)
    snap = to_snap(sample_v1_json())
    plan = plan_import(snap, current, "fresh")
    mapped_ids = {v for k, v in plan["rec_id_map"].items()}
    assert 1 not in mapped_ids and 3 not in mapped_ids
    assert plan["module_map"][1] != 1

    # Replace-mode tombstone augmentation marks all current IDs retired.
    aug = current_with_replace_tombstones(current)
    assert ("record", 1) in aug["tombstones"]


def to_snap(obj):
    from app.modules.migration.from_backup import to_v2_snapshot

    return to_v2_snapshot(obj, "v1")


class UnitOfWorkHelper:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.conn = engine.connect(self.path)
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self.conn.execute("ROLLBACK")
        else:
            self.conn.execute("COMMIT")
        self.conn.close()

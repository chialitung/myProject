"""Small private SQLite report ledger. Versions and approved artifacts are immutable."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from app import layout

from .domain import canonical
from .render import TEMPLATE_VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS report_context(
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
    purpose TEXT NOT NULL, scope TEXT NOT NULL, focus TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report_mail_defaults(
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
    recipients TEXT NOT NULL, cc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report_snapshots(
    snapshot_id TEXT PRIMARY KEY, project_revision INTEGER NOT NULL,
    week_start TEXT NOT NULL, captured_at_utc TEXT NOT NULL, schema_version INTEGER NOT NULL,
    facts_sha256 TEXT NOT NULL, facts_json TEXT NOT NULL, source_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS report_snapshot_week ON report_snapshots(week_start, captured_at_utc);
CREATE TABLE IF NOT EXISTS report_runs(
    report_id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES report_snapshots,
    fingerprint TEXT NOT NULL UNIQUE, provider TEXT NOT NULL,
    selected_json TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
    created_utc TEXT NOT NULL, audit_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS report_receipts(
    request_key TEXT PRIMARY KEY, request_sha TEXT NOT NULL, report_id TEXT NOT NULL REFERENCES report_runs
);
CREATE TABLE IF NOT EXISTS report_versions(
    report_id TEXT NOT NULL REFERENCES report_runs, version INTEGER NOT NULL,
    content_sha TEXT NOT NULL, narrative_json TEXT NOT NULL, template_version TEXT NOT NULL,
    edited_at TEXT NOT NULL, approved_at TEXT, artifact BLOB, artifact_sha TEXT, filename TEXT,
    PRIMARY KEY(report_id,version)
);
"""


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def fail(reason, status=409):
    raise HTTPException(status_code=status, detail=reason)


class Ledger:
    def __init__(self, filename, read_board=None, project_checksum=None, on_change=None):
        self.path = Path(filename)
        self.read_board = read_board
        self.project_checksum = project_checksum
        self.on_change = on_change
        # Standalone report tests can start a new ledger. Once bound, never
        # recreate a missing file or continue on a different mounted database.
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=False)
        self.identity = self.path.stat()
        self.ready = False

    @contextmanager
    def db(self, write=False):
        con = None
        try:
            if not os.path.samestat(self.identity, self.path.stat()):
                fail("周报数据库已更换，请核实后重启。", 503)
            uri = self.path.resolve(strict=True).as_uri() + "?mode=rw"
            con = sqlite3.connect(uri, uri=True, timeout=5)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            if not self.ready:
                con.executescript(SCHEMA)
                self.ready = True
            if write:
                con.execute("BEGIN IMMEDIATE")
            else:
                con.execute("BEGIN")
            yield con
            con.commit()
        except (sqlite3.OperationalError, OSError):
            fail("周报数据库暂不可用，稍后重试", 503)
        finally:
            if con is not None:
                con.close()

    def stale(self, con, revision, source=None):
        if source and source.get("kind") == "project_json":
            try:
                return self.project_checksum is None or self.project_checksum() != source.get("sha256")
            except HTTPException:
                return True
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'").fetchone():
            row = con.execute("SELECT board_revision FROM projects WHERE id=1").fetchone()
            if row is None:
                fail("找不到项目", 503)
            return row[0] != revision
        return self.read_board is not None and self.read_board()["revision"] != revision

    def require_current(self, con, revision, allow_stale, source=None):
        if not allow_stale and self.stale(con, revision, source):
            label = "项目原 JSON" if source and source.get("kind") == "project_json" else "看板"
            fail(label + "已更新或不可读取，请重新读取数据或明确沿用旧快照。")

    def _changed(self):
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001 - index bookkeeping never blocks reports
                pass

    def snapshot(self, facts, data):
        sid, captured = uuid4().hex, now()
        encoded, source = canonical(facts), canonical(data)
        checksum = sha(encoded)
        with self.db(True) as con:
            con.execute(
                "INSERT INTO report_snapshots VALUES (?,?,?,?,?,?,?,?)",
                (
                    sid,
                    facts["project_revision"],
                    facts["week_start"],
                    captured,
                    facts["schema_version"],
                    checksum,
                    encoded,
                    source,
                ),
            )
        self._changed()
        return sid, captured, checksum

    def get_snapshot(self, sid):
        with self.db() as con:
            row = con.execute(
                "SELECT facts_json, captured_at_utc, facts_sha256 FROM report_snapshots WHERE snapshot_id=?",
                (sid,),
            ).fetchone()
        if not row:
            fail("找不到快照", 404)
        if sha(row["facts_json"]) != row["facts_sha256"]:
            fail("周报快照校验失败，请重新读取看板。")
        return json.loads(row["facts_json"]), row["captured_at_utc"], row["facts_sha256"]

    def reserve(self, sid, selected, provider, key, request_sha, run_sha, revision, allow_stale, source=None):
        with self.db(True) as con:
            found = con.execute(
                "SELECT request_sha,report_id FROM report_receipts WHERE request_key=?", (key,)
            ).fetchone()
            if found:
                if found["request_sha"] != request_sha:
                    fail("此请求键已用于其他载荷")
                return found["report_id"], False
            self.require_current(con, revision, allow_stale, source)
            dup = con.execute(
                "SELECT report_id FROM report_runs WHERE fingerprint=?", (run_sha,)
            ).fetchone()
            rid = dup[0] if dup else uuid4().hex
            if not dup:
                con.execute(
                    """INSERT INTO report_runs
                    (report_id,snapshot_id,fingerprint,provider,selected_json,status,version,created_utc)
                    VALUES(?,?,?,?,?,'generating',0,?)""",
                    (rid, sid, run_sha, provider, canonical(selected), now()),
                )
            con.execute("INSERT INTO report_receipts VALUES(?,?,?)", (key, request_sha, rid))
        return rid, not dup

    def failed(self, rid, audit):
        # Release the content fingerprint for a new request, preserving receipt idempotency.
        with self.db(True) as con:
            con.execute(
                """UPDATE report_runs SET status='failed', audit_json=?, fingerprint=?
                   WHERE report_id=? AND status='generating' AND version=0""",
                (canonical(audit), "failed:" + rid, rid),
            )

    def recover_stale(self):
        # Startup has no in-memory generation workers; release stale generating rows.
        # Do not create report tables in a database that never used reports.
        try:
            check = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
            try:
                exists = check.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_runs'"
                ).fetchone()
            finally:
                check.close()
        except sqlite3.Error:
            return 0
        if not exists:
            return 0
        with self.db(True) as con:
            cursor = con.execute(
                """UPDATE report_runs SET status='failed', audit_json=?,
                   fingerprint='failed:'||report_id
                   WHERE status='generating' AND version=0""",
                (canonical({"provider": "failed", "error": "生成中断，请重新生成。"}),),
            )
            return int(cursor.rowcount or 0)

    def new_version(self, rid, version, narrative, audit=None, *, selected=None):
        with self.db(True) as con:
            current = self.row(con, rid)
            if version == 0 and current["status"] != "generating":
                return  # A late worker must not overwrite a recovered or edited draft.
            if current["version"] != version:
                fail("草稿已变化，请重新打开", 412)
            if selected is not None:
                if version != 0:
                    raise ValueError("Cannot change sources on an existing draft")
                con.execute("UPDATE report_runs SET selected_json=? WHERE report_id=?", (canonical(selected), rid))
            v = version + 1
            encoded = canonical(narrative)
            con.execute(
                """INSERT INTO report_versions
                          (report_id,version,content_sha,narrative_json,template_version,edited_at)
                          VALUES(?,?,?,?,?,?)""",
                (rid, v, sha(encoded), encoded, TEMPLATE_VERSION, now()),
            )
            con.execute(
                "UPDATE report_runs SET version=?, status='draft', audit_json=? WHERE report_id=?",
                (v, canonical(audit) if audit is not None else current["audit_json"], rid),
            )
        self._changed()

    @staticmethod
    def row(con, rid):
        row = con.execute(
            """SELECT r.*,s.captured_at_utc,s.project_revision,s.week_start,s.facts_json,s.facts_sha256,
                                v.narrative_json,v.approved_at,v.content_sha,v.template_version,
                                v.artifact_sha,v.filename
                             FROM report_runs r JOIN report_snapshots s USING(snapshot_id)
                             LEFT JOIN report_versions v USING(report_id,version)
                             WHERE r.report_id=?""",
            (rid,),
        ).fetchone()
        if not row:
            fail("查无此周报", 404)
        if sha(row["facts_json"]) != row["facts_sha256"] or (
            row["version"]
            and (not row["narrative_json"] or sha(row["narrative_json"]) != row["content_sha"])
        ):
            fail("周报内容校验失败，请核实恢复副本。")
        return dict(row)

    def load(self, rid):
        with self.db() as con:
            return self.row(con, rid)

    def history(self):
        with self.db() as con:
            return [
                dict(row)
                for row in con.execute("""
                    SELECT report_id,snapshot_id,project_revision,week_start,created_utc,status,version,
                           json_extract(facts_json, '$.source.kind') AS source_kind,
                           json_extract(facts_json, '$.source.label') AS source_label,
                           json_extract(facts_json, '$.source.filename') AS source_filename,
                           json_extract(facts_json, '$.marker_date') AS marker_date,
                           json_extract(facts_json, '$.report_date') AS report_date,
                           json_extract(facts_json, '$.timezone') AS timezone
                    FROM report_runs JOIN report_snapshots USING(snapshot_id)
                    ORDER BY created_utc DESC, report_id DESC LIMIT 50""")
            ]

    def approve(self, rid, version, content, allow_stale=False):
        with self.db(True) as con:
            row = self.row(con, rid)
            if row["version"] != version:
                fail("草稿已变化，请重新打开", 412)
            if row["status"] in ("approved", "exported"):
                return
            self.require_current(con, row["project_revision"], allow_stale, json.loads(row["facts_json"]).get("source"))
            if row["status"] != "draft":
                fail("仅可批准草稿")
            con.execute(
                "UPDATE report_versions SET approved_at=?,artifact=?,artifact_sha=? WHERE report_id=? AND version=?",
                (now(), content, sha(content), rid, version),
            )
            con.execute("UPDATE report_runs SET status='approved' WHERE report_id=?", (rid,))

    @staticmethod
    def artifact(con, rid, version):
        row = con.execute(
            """SELECT artifact,artifact_sha FROM report_versions
               WHERE report_id=? AND version=? AND approved_at IS NOT NULL""",
            (rid, version),
        ).fetchone()
        if row is None or not row["artifact"]:
            fail("请先批准此版本")
        if sha(row["artifact"]) != row["artifact_sha"]:
            fail("批准版本校验失败，请检查恢复副本")
        return row["artifact"]

    def export(self, rid, version, publisher):
        # Serialize the version check and the no-overwrite publication with edits.
        # A crash between link and commit is safe: identical bytes are reused.
        with self.db(True) as con:
            row = self.row(con, rid)
            if row["version"] != version:
                fail("待导出版本已变化，请重新打开", 412)
            if row["status"] not in ("approved", "exported"):
                fail("请先批准此版本")
            raw = self.artifact(con, rid, version)
            name = row["filename"] if publisher.path is None and row["filename"] else publisher.publish(
                row["week_start"], version, raw
            )
            con.execute("UPDATE report_runs SET status='exported' WHERE report_id=?", (rid,))
            con.execute(
                "UPDATE report_versions SET filename=? WHERE report_id=? AND version=?",
                (name, rid, version),
            )
        return raw, name


class Publisher:
    """Optional server export, opt-in fixed directory only. No overwrite even across processes."""

    def __init__(self, default_path=None, *, history_dir=None, browser_only=False):
        configured = os.environ.get("TM_BOARD_REPORT_DIR", "").strip()
        self.path = None if browser_only else Path(configured) if configured else default_path
        self.history_dir = history_dir if self.path == default_path else None
        self.device = self._device()

    def _device(self):
        p = self.path
        if not p or not p.is_absolute():
            return None
        try:
            if not layout.local_directory(p):
                return None
            if p.is_relative_to(layout.ROOT) and p != layout.ROOT / ".archive" / "reports":
                return None
            if p.parts[1:2] == ("media",) and (len(p.parts) < 4 or not Path(*p.parts[:4]).is_mount()):
                return None
            st = p.stat()
            return (st.st_dev, st.st_ino)
        except OSError:
            return None

    def _historical_versions(self, week):
        """Reserve the old filenames' slots without reading the original reports."""
        if not self.history_dir:
            return set()
        if not layout.local_directory(self.history_dir):
            fail("原周报目录已变化，请核实后重启。", 503)
        pattern = re.compile(rf".+_周报_{week}(?:_v([0-9]{{1,4}}))?\.html", re.IGNORECASE)
        return {
            int(match[1] or 1)
            for file in self.history_dir.iterdir()
            if (match := pattern.fullmatch(file.name))
        }

    def publish(self, week, version, data):
        try:
            monday = date.fromisoformat(week)
            if monday.isoformat() != week or monday.weekday():
                raise ValueError
        except (TypeError, ValueError):
            fail("周报日期无效，请检查已批准版本。")
        name = f"项目周报_{week}"
        if self.path is None:
            return name + ("" if version == 1 else f"_v{version:02d}") + ".html"
        if not self.device or self._device() != self.device:
            fail("输出目录不可用或挂载已变化。请检查配置后重启，已批稿保留。", 503)
        tmp = None
        try:
            reserved = self._historical_versions(week)
            with tempfile.NamedTemporaryFile(dir=self.path, prefix=".report-", delete=False) as f:
                tmp = Path(f.name)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            for i in range(1, 1001):
                if i in reserved:
                    continue
                target = self.path / (name + ("" if i == 1 else f"_v{i:02d}") + ".html")
                try:
                    os.link(tmp, target)
                    return target.name
                except FileExistsError:
                    if (
                        layout.regular_file(target)
                        and target.stat().st_size == len(data)
                        and target.read_bytes() == data
                    ):
                        return target.name
            fail("同一周已存在过多文件")
        except OSError:
            fail("无法无覆盖发布到已配置目录；请检查写权限及文件系统，批准稿仍可重试。", 503)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

"""Single-project SQLite store. No contact with the original board or its browser state."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from weakref import finalize
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.db.mapper import extract, persist, task_text
from app.domain.checks import BoardError, digest, dump, json_equal
from app.domain.commands import apply
from app.legacy import counts, empty, normalize
from app.platform_fs import PROTECTED_TREE, WINDOWS, reject_windows_links, require_private

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
MIGRATION_LOCK = threading.Lock()


def default_path():
    if WINDOWS:
        state = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return Path(os.environ.get("TM_BOARD_DB") or state / "tm-board" / "board.sqlite3")


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _connect(path, *, readonly=False, shared=False):
    target = path.as_uri() + "?mode=ro" if readonly else str(path)
    c = sqlite3.connect(
        target, timeout=3, uri=readonly, isolation_level=None, check_same_thread=not shared
    )
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=3000")
    if c.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        c.close()
        raise RuntimeError("SQLite 外键校验不可用")
    return c


def _secure_path(path, *, create=True):
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() not in (".sqlite", ".sqlite3", ".db"):
        raise ValueError("请选择私有目录中的 .sqlite3/.sqlite/.db 文件")
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("数据库路径不能使用符号链接")
    reject_windows_links(path)
    # Do not opt the application into the project drive, mounted source tree or a shared directory.
    path = path.resolve()
    if path.is_relative_to(PROTECTED_TREE):
        raise ValueError("数据库不得放在原项目目录，建议使用用户私有状态目录")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    elif not path.is_file():
        raise ValueError("未找到已有数据库")
    require_private(path.parent, directory=True)
    if create and not path.exists():
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    require_private(path, directory=False)
    return path


def migrated(c):
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='alembic_version' AND type='table'").fetchone():
        v = c.execute("SELECT version_num FROM alembic_version").fetchone()
        if v and v[0] in ("0001_board", "0002_requirements"):
            return True
        if v:
            raise ValueError("不支持的数据库版本，请先备份并检查升级路径")
    if c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
    ).fetchone():
        raise ValueError("拒绝在未知数据库上初始化；请指定全新库文件")
    return False


def initialize(path, zone, *, create=True):
    engine = create_engine(
        "sqlite://",
        creator=lambda: _connect(path, readonly=not create),
        poolclass=NullPool,
        hide_parameters=True,
    )
    with MIGRATION_LOCK, engine.connect() as sa:
        sa.exec_driver_sql("BEGIN IMMEDIATE" if create else "BEGIN")
        raw = sa.connection.driver_connection
        existing = migrated(raw)
        upgrade = (
            existing
            and raw.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0001_board"
        )
        if upgrade and create:
            backup_database(path)
        if not existing or (upgrade and create):
            if not create:
                raise ValueError("未找到已初始化的项目数据库")
            cfg = Config()
            cfg.set_main_option("script_location", str(MIGRATIONS))
            cfg.attributes["connection"] = sa
            command.upgrade(cfg, "head")
            if not existing:
                persist(raw, empty(), 0, zone or "UTC", now())
        if existing:
            current = raw.execute("SELECT timezone FROM projects WHERE id=1").fetchone()
            if not current:
                raise ValueError("数据库缺少项目记录，请使用已验证的备份。")
            ZoneInfo(current[0])
            if zone and current[0] != zone:
                raise ValueError("已存项目时区与启动参数不同，禁止未确认切换；请使用原时区")
        sa.commit()


def restore_check(path):
    """Prove the backup can be restored into a fresh in-memory database."""
    path = Path(path).absolute()
    with closing(_connect(path, readonly=True)) as src, closing(sqlite3.connect(":memory:")) as clone:
        clone.row_factory = sqlite3.Row
        src.backup(clone)
        if (
            not migrated(clone)
            or clone.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or clone.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("数据库恢复校验失败")
        try:
            d, rev, zone = extract(clone)
            ZoneInfo(zone)
            valid, _ = normalize(d)
            if not json_equal(valid, d) or type(rev) is not int or rev < 0:
                raise ValueError("数据库项目快照不一致")
        except (BoardError, KeyError, IndexError, TypeError, ValueError, sqlite3.Error) as exc:
            raise ValueError("数据库项目内容或时区校验失败") from exc
        return dict(
            revision=rev,
            counts=counts(d),
            sha256=digest(d),
            timezone=zone,
            integrity_check="ok",
            foreign_key_check="ok",
        )


def _encode(state):
    return json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _snapshot(c, d, rev, zone):
    tz = ZoneInfo(zone)
    today = datetime.now(tz).date()
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), tz)
    return dict(
        data=d,
        revision=rev,
        timezone=zone,
        business_date=today.isoformat(),
        next_ids=dict(c.execute("SELECT kind,next_id FROM sequences").fetchall()),
        next_boundary_utc=tomorrow.astimezone(UTC).isoformat(),
        capabilities={"storage": "sqlite", "project_id": 1, "bound_file": False},
    )


def _board_key(state):
    # Stable across transport details, JSON object ordering and mail/report/audit writes.
    # Business date is checked separately: midnight must redraw, not invalidate a draft.
    return digest([state["timezone"], state["next_ids"], state["data"]])


class Store:
    def __init__(self, path=None, timezone=None, *, create=True):
        zone = timezone or os.environ.get("TM_BOARD_TIMEZONE")
        if zone:
            ZoneInfo(zone)
        self.path = _secure_path(path or default_path(), create=create)
        initialize(self.path, zone, create=create)
        self.testing = False
        self._cache = self._reader = None
        self._reader_lock = threading.Lock()

    @contextmanager
    def transaction(self, write=False):
        with closing(_connect(self.path, readonly=not write)) as c:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield c
                c.commit()
            except Exception:
                c.rollback()
                raise

    @contextmanager
    def _view(self):
        """Reuse SQLite's parsed schema, not an open transaction or mutable board."""
        with self._reader_lock:
            info = self.path.stat()
            identity = os.getpid(), info.st_dev, info.st_ino
            if not self._reader or self._reader[0] != identity:
                if self._reader:
                    self._reader[2]()
                c = _connect(self.path, readonly=True, shared=True)
                self._reader = identity, c, finalize(self, c.close), object()
            with self._reader[1] as c:
                c.execute("BEGIN")
                yield c

    def _version(self, c):
        rev, zone = c.execute("SELECT board_revision,timezone FROM projects WHERE id=1").fetchone()
        stamp = self._stamp(rev, zone)
        if self._reader and c is self._reader[1]:
            # data_version is meaningful only within this same long-lived connection.
            # Also detects same-revision external SQL edits and uncheckpointed WAL commits.
            return (*stamp, self._reader[3], c.execute("PRAGMA data_version").fetchone()[0])
        return stamp

    def _stamp(self, rev, zone):
        # Include the file identity in case a verified backup replaces the DB while offline.
        info = self.path.stat()
        return rev, zone, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns

    def _read(self, c, version):
        cached = self._cache
        if cached and cached[0] == version:
            return json.loads(cached[2])["data"]
        return extract(c)[0]

    def board_bytes(self, token, if_none_match=None, board_key=None, business_date=None):
        with self._view() as c:
            version = self._version(c)
            rev, zone = version[:2]
            same_revision = if_none_match == f'"board-{rev}"'
            if same_revision and board_key is None and business_date is None:
                return rev, None  # Backwards-compatible revision-only API.
            state = _snapshot(c, None, rev, zone)
            key = (token, state["business_date"])
            cached = self._cache
            if not cached or cached[:2] != (version, key):
                state.update(data=self._read(c, version), csrf_token=token)
                state["board_key"] = _board_key(state)
                cached = self._cache = version, key, _encode(state), state["board_key"]
            if same_revision and board_key == cached[3] and business_date == key[1]:
                return rev, None
            return rev, cached[2]

    def reply_bytes(self, state, token):
        """Only prime the cache from a committed response; never publish a speculative write."""
        board_key = _board_key(state)
        payload = _encode({**state, "csrf_token": token, "board_key": board_key})
        try:
            version = self._stamp(state["revision"], state["timezone"])
        except OSError:
            return payload
        self._cache = version, None, payload, board_key
        return payload

    def read(self):
        with self._view() as c:
            version = self._version(c)
            snap = _snapshot(c, self._read(c, version), *version[:2])
            cached = self._cache
            if not cached or cached[0] != version:
                self._cache = version, None, _encode(snap), None
            return snap

    def export(self):
        return {**self.read()["data"], "exportedAt": now()}

    def backup(self, target=None):
        return backup_database(self.path, target)

    def mutate(self, body, revision, key, *, board_key=None):
        return self._change(
            revision,
            key,
            digest({"op": "mutate", "rev": revision, "body": body}),
            body=body,
            board_key=board_key,
        )

    def import_board(
        self, obj, revision, source_hash, *, replace=False, key=None, exported_at=None, board_key=None
    ):
        fingerprint = digest(
            {
                "op": "import",
                "rev": revision,
                "source": source_hash,
                "data": digest(obj),
                "replace": replace,
            }
        )
        return self._change(
            revision,
            key or str(uuid.uuid4()),
            fingerprint,
            importing=(obj, source_hash, replace, exported_at),
            board_key=board_key,
        )

    def _change(self, expected, key, request_hash, *, body=None, importing=None, board_key=None, review=None):
        with self.transaction(write=True) as c:
            prior = c.execute(
                "SELECT * FROM idempotency_keys WHERE project_id=1 AND request_key=?", (key,)
            ).fetchone()
            version = self._version(c)
            rev, zone = version[:2]
            if prior:
                if request_hash != prior["request_digest"]:
                    raise BoardError("key_conflict", "幂等键已用于其他请求", 409, revision=rev)
                return dict(
                    _snapshot(c, extract(c)[0], rev, zone),
                    replayed=True,
                    id_map=json.loads(prior["id_map"]),
                    committed_revision=prior["committed_revision"],
                )
            if expected != rev:
                raise BoardError(
                    "revision_conflict", "看板已更新，请保留草稿并重新核对。", 412, revision=rev
                )
            if board_key is None:
                old = self._read(c, version)
            else:
                # BEGIN IMMEDIATE holds off other writers. Check even a same-revision SQL
                # edit against the original draft, after allowing idempotent replays.
                with self._view() as reader:
                    version = self._version(reader)
                    old = self._read(reader, version)
                    cached = self._cache
                    current = cached[3] if cached and cached[0] == version else None
                    if not current:
                        current = _board_key(_snapshot(c, old, rev, zone))
                    if board_key != current:
                        raise BoardError(
                            "snapshot_conflict", "看板内容已变化，请保留草稿并核对。", 412, revision=rev
                        )
            ts = now()
            if importing:
                data, sha, replace, exported = importing
                if rev and json_equal(old, data):
                    c.execute(
                        "INSERT INTO idempotency_keys VALUES(1,?,?,?,?,?)",
                        (key, request_hash, rev, "{}", ts),
                    )
                    return dict(
                        _snapshot(c, old, rev, zone), replayed=True, id_map={}, committed_revision=rev
                    )
                if rev and not replace:
                    raise BoardError(
                        "replace_confirmation", "当前项目非空，请先核对预览并确认替换。", 409
                    )
                if rev:
                    self.backup()
                aliases = {}
                changes = counts(data)
                c.execute(
                    "INSERT INTO import_runs VALUES(1,?,?,?,?,?,?)",
                    (rev + 1, sha, digest(data), exported, "tm-v1", dump(changes)),
                )
                action = "import"
            else:
                if review is not None:
                    body = review.commands(c, old)
                if self.testing:
                    from app.environments import prefix_commands
                    from copy import deepcopy
                    body = deepcopy(body)
                    prefix_commands(body)
                next_ids = dict(c.execute("SELECT kind,next_id FROM sequences").fetchall())
                cached = self._cache
                bound = len(cached[2]) if cached and cached[0] == version else None
                data, aliases, changes = apply(
                    old,
                    body,
                    next_ids,
                    byte_bound=bound,
                    business_date=datetime.fromisoformat(ts)
                    .astimezone(ZoneInfo(zone))
                    .date()
                    .isoformat(),
                )
                action = "mutation"
            new_rev = rev + 1
            if review is not None:
                aliases["review"] = review.receipt(aliases, new_rev)
            if (
                changes.get("text_patch")
                and not c.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'").fetchone()
            ):
                valid = task_text(c, body["ops"][0], new_rev, ts, changes["task"]["written"])
            else:
                persist(c, data, new_rev, zone, ts, old=old, changes=None if importing else changes)
                written, saved_rev, saved_zone = extract(c)
                valid = saved_rev == new_rev and saved_zone == zone and json_equal(written, data)
            if not valid or c.execute("PRAGMA foreign_key_check").fetchone():
                raise BoardError("roundtrip_failed", "写入后校验失败，已回滚。", 409)
            try:
                from app.reminders import observe_change
            except ImportError:
                if c.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='notification_policies'"
                ).fetchone():
                    raise BoardError(
                        "mail_unavailable", "邮件组件未就绪，禁止修改已配置邮件的看板。", 503
                    )
            else:
                observe_change(c, old, data, project_id=1, imported=bool(importing))
            c.execute(
                "INSERT INTO audit_events VALUES(1,?,?,?,?,?)",
                (new_rev, ts, "local", action, dump(changes)),
            )
            c.execute(
                "INSERT INTO idempotency_keys VALUES(1,?,?,?,?,?)",
                (key, request_hash, new_rev, dump(aliases), ts),
            )
            result = dict(
                _snapshot(c, data, new_rev, zone),
                id_map=aliases,
                replayed=False,
                committed_revision=new_rev,
            )
            notification = (old, data, None if importing else changes, "import" if importing else "mutation", bool(importing))
        if notification is not None:
            old_board, new_board, change_map, action, was_import = notification
            try:
                from app import knowledge_index

                knowledge_index.after_commit(
                    self,
                    old_board,
                    new_board,
                    change_map,
                    action=action,
                    imported=was_import,
                    revision=new_rev,
                )
            except Exception:  # noqa: BLE001 - index bookkeeping never fails business writes
                logging.getLogger(__name__).warning("知识索引变更登记失败，将在下次核对时补齐")
        return result


def backup_database(path, target=None):
    if target is None:
        target = (
            path.parent
            / "backups"
            / ("board-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".sqlite3")
        )
    target = Path(target).absolute()
    if target.exists() or target.is_symlink():
        raise FileExistsError("目标已存在，备份不会覆盖历史文件")
    if (
        target.suffix not in (".sqlite3", ".sqlite", ".db")
        or target.parent.is_symlink()
        or target.resolve().is_relative_to(PROTECTED_TREE)
    ):
        raise ValueError("请在私有数据目录中指定新的 .sqlite3 备份")
    reject_windows_links(target)
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    require_private(target.parent, directory=True)
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    require_private(target, directory=False)
    with closing(_connect(path, readonly=True)) as src, closing(_connect(target)) as dest:
        src.backup(dest)
    return dict(path=str(target), **restore_check(target))

"""Write UnitOfWork: BEGIN IMMEDIATE, single revision bump, audit and outbox."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.platform.db import engine

RECORD_KINDS = ("task", "risk", "agenda")


def _json(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class UnitOfWork:
    def __init__(
        self,
        db: str | Path | sqlite3.Connection | Callable[[], sqlite3.Connection] | None = None,
        *,
        db_path: str | Path | None = None,
        actor: str = "user",
        source: str = "ui",
    ) -> None:
        db = db if db is not None else db_path
        if db is None:
            raise ValueError("UnitOfWork 需要数据库路径或连接")
        self._db = db
        self._conn: sqlite3.Connection | None = (
            db if isinstance(db, sqlite3.Connection) else None
        )
        self._owns_conn = False
        self.actor = actor
        self.source = source
        self.revision = 0
        self._dirty = False
        self._audits: list[tuple] = []
        self._outbox: list[tuple[str, str]] = []
        self._idempotency: list[tuple[str, str, Any]] = []
        self._start_changes = 0
        self._entered = False
        self._finished = False

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("UnitOfWork 尚未进入上下文")
        return self._conn

    def __enter__(self) -> UnitOfWork:
        if self._entered:
            raise RuntimeError("UnitOfWork 不能重复进入")
        self._entered = True
        if self._conn is None:
            if callable(self._db):
                self._conn = self._db()
            else:
                self._conn = engine.connect(self._db)
            self._owns_conn = True
        self.conn.execute("BEGIN IMMEDIATE")
        self.revision = engine.current_revision(self.conn)
        self._start_changes = self.conn.total_changes
        return self

    def touch(self) -> None:
        self._dirty = True

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
        if head in ("INSERT", "UPDATE", "DELETE", "REPLACE"):
            self._dirty = True
        return self.conn.execute(sql, params)

    def alloc_id(self, kind: str) -> int:
        pool = "record" if kind in RECORD_KINDS else kind
        self.conn.execute("INSERT OR IGNORE INTO id_alloc (kind, next_id) VALUES (?, 1)", (pool,))
        row = self.conn.execute(
            "UPDATE id_alloc SET next_id = next_id + 1 WHERE kind = ? RETURNING next_id - 1",
            (pool,),
        ).fetchone()
        uid = int(row[0])
        if pool != kind:
            self.conn.execute(
                "INSERT INTO id_alloc (kind, next_id) VALUES (?, ?) "
                "ON CONFLICT(kind) DO UPDATE SET next_id = MAX(next_id, excluded.next_id)",
                (kind, uid + 1),
            )
        self._dirty = True
        return uid

    def ensure_id_available(self, kind: str, entity_id: int) -> None:
        kinds = (kind, "record") if kind in RECORD_KINDS else (kind,)
        marks = ",".join("?" for _ in kinds)
        row = self.conn.execute(
            f"SELECT 1 FROM tombstones WHERE entity_id = ? AND kind IN ({marks}) LIMIT 1",
            (entity_id, *kinds),
        ).fetchone()
        if row:
            raise AppError(
                "retired_id",
                "不能复用已删除的 ID",
                409,
                {"kind": kind, "id": entity_id},
            )

    def add_tombstone(
        self, kind: str, entity_id: int, label: str = "", *, deleted_at: str | None = None
    ) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO tombstones (kind, entity_id, deleted_at, label) VALUES (?, ?, ?, ?)",
            (kind, entity_id, deleted_at or datetime.now(UTC).isoformat(), label),
        )
        self._dirty = True

    def add_audit(
        self,
        command_type: str,
        entity_kind: str,
        entity_id: str | int,
        before: Any = None,
        after: Any = None,
    ) -> None:
        self._audits.append(
            (command_type, entity_kind, str(entity_id), _json(before), _json(after))
        )
        self._dirty = True

    write_audit = add_audit

    def add_outbox(self, topic: str, payload: dict | str) -> None:
        body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, sort_keys=True)
        self._outbox.append((topic, body))
        self._dirty = True

    emit = add_outbox

    def save_idempotency(self, key: str, request_hash: str, response: Any) -> None:
        self._idempotency.append((key, request_hash, response))
        self._dirty = True

    def commit(self) -> int:
        if self._finished:
            return self.revision
        try:
            dirty = (
                self._dirty
                or self.conn.total_changes != self._start_changes
                or bool(self._audits)
                or bool(self._outbox)
                or bool(self._idempotency)
            )
            if dirty:
                now = datetime.now(UTC).isoformat()
                row = self.conn.execute(
                    "UPDATE workspace_meta SET revision = revision + 1, updated_at = ? "
                    "WHERE id = 1 RETURNING revision",
                    (now,),
                ).fetchone()
                new_rev = int(row[0])
                for command_type, entity_kind, entity_id, before_json, after_json in self._audits:
                    self.conn.execute(
                        "INSERT INTO audit_log "
                        "(workspace_revision, actor, source, command_type, entity_kind, entity_id, "
                        "before_json, after_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            new_rev, self.actor, self.source, command_type, entity_kind,
                            entity_id, before_json, after_json, now,
                        ),
                    )
                for topic, payload_json in self._outbox:
                    try:
                        decoded = json.loads(payload_json)
                    except ValueError:
                        decoded = None
                    if isinstance(decoded, dict) and "revision" not in decoded:
                        payload_json = json.dumps(
                            {**decoded, "revision": new_rev}, ensure_ascii=False, sort_keys=True
                        )
                    self.conn.execute(
                        "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES (?, ?, ?)",
                        (topic, payload_json, now),
                    )
                for key, request_hash, response in self._idempotency:
                    if isinstance(response, dict):
                        response["revision"] = new_rev
                        body = response
                    else:
                        body = {"data": response, "revision": new_rev}
                    store_idempotency_row(self.conn, key, request_hash, body, new_rev, now)
                self.revision = new_rev
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            self._finished = True
            self._close_if_owned()
            raise
        self._finished = True
        self._close_if_owned()
        return self.revision

    def rollback(self) -> None:
        if self._finished:
            return
        if self._conn is not None and self.conn.in_transaction:
            self.conn.execute("ROLLBACK")
        self._finished = True
        self._close_if_owned()

    def _close_if_owned(self) -> None:
        if self._owns_conn and self._conn is not None:
            self._conn.close()

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self.rollback()
            return False
        self.commit()
        return False


def store_idempotency_row(
    conn: sqlite3.Connection,
    key: str,
    request_hash: str,
    body: Any,
    new_rev: int,
    now: str,
) -> None:
    raw = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO idempotency_keys (key, request_hash, response_json, workspace_revision, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (key, request_hash, raw, new_rev, now),
    )


def uow_factory(db_path: str | Path) -> Callable[..., UnitOfWork]:
    def make(*, actor: str = "user", source: str = "ui") -> UnitOfWork:
        return UnitOfWork(db_path, actor=actor, source=source)

    return make

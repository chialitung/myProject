"""Idempotency-Key persistence and replay semantics (SQLite backed)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Header

from app.domain_common import field_error
from app.errors import AppError
from app.platform.db import engine

MAX_KEY_LEN = 128


def hash_request_body(body: bytes | str | dict | list) -> str:
    if isinstance(body, bytes):
        raw = body
    elif isinstance(body, str):
        raw = body.encode("utf-8")
    else:
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def validate_key(key: str | None, *, required: bool = True) -> str | None:
    if key is None:
        if required:
            raise field_error("Idempotency-Key", "缺少 Idempotency-Key")
        return None
    if not (1 <= len(key) <= MAX_KEY_LEN):
        raise field_error("Idempotency-Key", "Idempotency-Key 长度须为 1–128 字符")
    return key


def lookup(
    conn: sqlite3.Connection, key: str, request_hash: str
) -> tuple[Any, int] | None:
    row = conn.execute(
        "SELECT request_hash, response_json, workspace_revision FROM idempotency_keys WHERE key = ?",
        (key,),
    ).fetchone()
    if row is None:
        return None
    if row[0] != request_hash:
        raise AppError(
            "idempotency_key_reused",
            "同一 Idempotency-Key 不能用于不同请求体",
            409,
            {"key": key},
        )
    return json.loads(row[1]), int(row[2])


def store(
    conn: sqlite3.Connection,
    key: str,
    request_hash: str,
    response: Any,
    workspace_revision: int,
) -> None:
    body = response if isinstance(response, str) else json.dumps(
        response, ensure_ascii=False, sort_keys=True
    )
    try:
        conn.execute(
            "INSERT INTO idempotency_keys "
            "(key, request_hash, response_json, workspace_revision, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (key, request_hash, body, workspace_revision, datetime.now(UTC).isoformat()),
        )
    except sqlite3.IntegrityError:
        existing = lookup(conn, key, request_hash)
        if existing is None:
            raise


class IdempotencyStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def lookup(self, key: str, request_hash: str) -> tuple[Any, int] | None:
        validate_key(key)
        with engine.connection(self.db_path) as conn:
            return lookup(conn, key, request_hash)

    def get_or_replay(
        self, key: str, request_hash: str
    ) -> tuple[Any, int] | None:
        return self.lookup(key, request_hash)

    def save(
        self, key: str, request_hash: str, response: Any, workspace_revision: int
    ) -> tuple[Any, int]:
        validate_key(key)
        conn = engine.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = lookup(conn, key, request_hash)
            if existing is not None:
                conn.execute("COMMIT")
                return existing
            store(conn, key, request_hash, response, workspace_revision)
            conn.execute("COMMIT")
            return response, workspace_revision
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


async def idempotency_key_dependency(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str:
    value = validate_key(idempotency_key, required=True)
    assert value is not None
    return value


require_idempotency_key = idempotency_key_dependency

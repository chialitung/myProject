"""Public read-only query API for records (shared across modules)."""

from __future__ import annotations

import sqlite3

from app.modules.records.infrastructure.query import query_records as _query_records
from app.modules.records.infrastructure.query import record_stats as _record_stats
from app.modules.records.infrastructure.repository import (
    get_record_detail as _get_record_detail,
)


def get_record_detail(conn: sqlite3.Connection, kind: str, record_id: int) -> dict | None:
    return _get_record_detail(conn, kind, record_id)


def query_records(conn: sqlite3.Connection, params: dict) -> dict:
    return _query_records(conn, params)


def record_stats(conn: sqlite3.Connection) -> dict:
    return _record_stats(conn)

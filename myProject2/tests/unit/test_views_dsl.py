from __future__ import annotations

import sqlite3

import pytest

from app.errors import AppError
from app.modules.views.infrastructure.filter_dsl import (
    build_records_query,
    compile_filter,
    compile_sort,
    decode_cursor,
    encode_cursor,
)


def make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE modules (id INTEGER PRIMARY KEY, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE stages (id INTEGER PRIMARY KEY, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE records (
            id INTEGER PRIMARY KEY, kind TEXT, status TEXT, module_id INTEGER, stage_id INTEGER,
            owner TEXT, due_date TEXT, plan_start TEXT, need_info INTEGER DEFAULT 0, title TEXT,
            updated_at TEXT, order_no INTEGER DEFAULT 0
        );
        """
    )
    return conn


def seed_500(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO modules VALUES (1, 0), (2, 1)")
    conn.execute("INSERT INTO stages VALUES (10, 0), (20, 1)")
    rows = []
    for i in range(1, 501):
        rows.append(
            (
                i,
                ("task", "risk", "agenda")[i % 3],
                ("todo", "doing", "done")[i % 3],
                1 if i % 2 else 2,
                10 if i % 2 else 20,
                f"owner-{i % 7}",
                f"2026-12-{1 + (i % 28):02d}",
                f"2026-11-{1 + (i % 28):02d}",
                i % 2,
                f"标题{i:04d} 特殊%字符",
                f"2026-12-{(i % 28) + 1:02d}T00:00:00",
                i % 9,
            )
        )
    conn.executemany("INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()


@pytest.mark.parametrize(
    "bad_filter",
    [
        [{"field": "1=1 OR title", "op": "eq", "value": "x"}],
        [{"field": "title; DROP TABLE records--", "op": "eq", "value": "x"}],
        [{"field": "status", "op": "eq OR 1=1", "value": "todo"}],
        [{"field": "status", "op": "union_select", "value": "todo"}],
        [{"field": "status", "op": "in", "value": "todo"}],
    ],
)
def test_filter_injection_fields_and_ops_rejected(bad_filter):
    with pytest.raises(AppError) as ei:
        compile_filter(bad_filter)
    assert ei.value.http_status == 422


def test_malicious_values_are_bound_parameters_only():
    conn = make_conn()
    seed_500(conn)
    evil1 = "x' OR 1=1 --"
    evil2 = "%_'; DELETE FROM records; --"
    sql, params, _ = build_records_query(
        filter_spec=[{"field": "owner", "op": "eq", "value": evil1}, {"field": "status", "op": "contains", "value": evil2}]
    )
    assert evil1 not in sql and evil2 not in sql
    assert conn.execute(sql, params).fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 500


def test_sort_whitelist_and_cursor_tamper():
    for bad in ("title; DROP TABLE records", "id", "", "*"):
        with pytest.raises(AppError):
            compile_sort(bad)
    with pytest.raises(AppError):
        compile_sort("title", "asc; DROP TABLE x")
    import base64
    bad_json = base64.urlsafe_b64encode(b'{"last_sort_value":"x","last_id":"str"}').decode()
    for bad_cursor in ("!!!notb64", "aGVsbG8=", bad_json):
        with pytest.raises(AppError):
            decode_cursor(bad_cursor)


def test_all_operators_compile_and_execute():
    conn = make_conn()
    seed_500(conn)
    cases = [
        ([{"field": "kind", "op": "eq", "value": "task"}], "kind"),
        ([{"field": "status", "op": "ne", "value": "todo"}], None),
        ([{"field": "module_id", "op": "in", "value": [1]}], None),
        ([{"field": "module_id", "op": "not_in", "value": [1]}], None),
        ([{"field": "owner", "op": "contains", "value": "owner-3"}], None),
        ([{"field": "due_date", "op": "gte", "value": "2026-12-15"}], None),
        ([{"field": "due_date", "op": "lte", "value": "2026-12-15"}], None),
        ([{"field": "owner", "op": "is_empty"}], None),
        ([{"field": "owner", "op": "not_empty"}], None),
        ([{"field": "archived", "op": "eq", "value": 1}], None),
    ]
    for spec, col in cases:
        sql, params, _ = build_records_query(filter_spec=spec, limit=200)
        rows = conn.execute(sql, params).fetchall()
        assert len(rows) <= 201  # fetches limit + 1 to signal has_more
        if col == "kind":
            assert all(r[1] == "task" for r in rows)
    cond_sql, cond_params = compile_filter({"field": "archived", "op": "eq", "value": 1})
    cnt = conn.execute(
        "SELECT COUNT(*) FROM records r LEFT JOIN stages s ON s.id = r.stage_id "
        "LEFT JOIN modules m ON m.id = r.module_id WHERE " + cond_sql,
        cond_params,
    ).fetchone()[0]
    assert cnt == 250
    empty_in_sql, params, _ = build_records_query(filter_spec={"field": "kind", "op": "in", "value": []})
    assert conn.execute(empty_in_sql, params).fetchall() == []


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_keyset_cursor_traverses_500_rows_with_ties_without_loss_or_dup(direction):
    conn = make_conn()
    seed_500(conn)
    # Force many order_no ties? order_no not in minimal table: use due_date ties (28 distinct values).
    seen: list[int] = []
    cursor = None
    pages = 0
    while True:
        sql, params, _ = build_records_query(
            filter_spec=[{"field": "kind", "op": "in", "value": ["task", "risk", "agenda"]}],
            sort="due_date",
            direction=direction,
            cursor=cursor,
            limit=37,
        )
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            break
        ids = [r[0] for r in rows]
        assert len(ids) == len(set(ids))
        seen.extend(ids)
        pages += 1
        if len(rows) < 37:
            break
        # last row due_date is index 6 in SELECT r.* for minimal records schema
        cursor = encode_cursor(rows[-1][6], rows[-1][0])
        assert pages < 50
    assert len(seen) == 500
    assert len(set(seen)) == 500
    assert set(seen) == set(range(1, 501))

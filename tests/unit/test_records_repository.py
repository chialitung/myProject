from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.errors import AppError
from app.modules.records.application.handlers import (
    create_record,
    delete_records,
    update_record,
)
from app.modules.records.infrastructure.repository import get_record_detail
from app.modules.records.queries import query_records, record_stats
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def workspace_db(db_path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '研发模块'), (2, '测试模块')")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name) VALUES "
            "(11, 1, 'dev', '开发'), (12, 1, 'st', '系统测试'), (21, 2, 'dev', '二组开发')"
        )
    finally:
        conn.close()
    return db_path


def task_payload(**over):
    d = {
        "title": "开发风险排查任务",
        "detail": "详细排查说明",
        "owner": "张三",
        "due_date": "2027-01-15",
        "stage_id": 11,
        "module_id": 1,
    }
    d.update(over)
    return d


def test_aggregate_roundtrip_fields_and_mapping(workspace_db):
    with UnitOfWork(workspace_db) as uow:
        t = create_record(
            uow,
            "task",
            task_payload(
                source_progress={"record": "task:99", "quote": "来源"},
                progress=[
                    {"id": "p2", "date": "2026-12-20", "body": "第二条", "created_seq": 2},
                    {"id": "p1", "date": "2026-12-19", "body": "第一条"},
                ],
            ),
        )
        r = create_record(uow, "risk", {"title": "延期风险", "desc": "风险描述原文", "task_id": t["id"]})
        a = create_record(
            uow, "agenda",
            {"title": "周会汇报", "agenda_type": "report", "task_ids": [t["id"]], "risk_ids": [r["id"]]},
        )

    assert uow.revision == 1  # three creates in one UoW bump workspace revision once
    assert t["created_at"] and isinstance(t["need_info"], int)
    assert t["source_progress"] == {"record": "task:99", "quote": "来源"}
    assert r["desc"] == "风险描述原文"
    assert r["task_id"] == t["id"]
    assert r["stage_id"] == 11 and r["module_id"] == 1

    conn = engine.connect(workspace_db)
    try:
        raw_desc = conn.execute("SELECT description FROM risk_details WHERE record_id = ?", (r["id"],)).fetchone()[0]
        assert raw_desc == "风险描述原文"
        raw_extra = conn.execute("SELECT extra_json FROM records WHERE id = ?", (r["id"],)).fetchone()[0]
        assert json.loads(raw_extra)["task_id"] == t["id"]

        t_detail = get_record_detail(conn, "task", t["id"])
        assert t_detail["progress"] == [
            {"id": "p2", "date": "2026-12-20", "body": "第二条", "created_seq": 2},
            {"id": "p1", "date": "2026-12-19", "body": "第一条"},
        ]
        assert t_detail["module_name"] == "研发模块" and t_detail["stage_name"] == "开发"
        assert a["task_ids"] == [t["id"]] and a["risk_ids"] == [r["id"]]
        assert a["agenda_type"] == "report" and isinstance(a["completion_task_pending"], int)

        # source_progress plain text that is not JSON returns original string.
        conn.execute("UPDATE records SET source_progress = ? WHERE id = ?", ("原始非JSON文本", t["id"]))
        assert get_record_detail(conn, "task", t["id"])["source_progress"] == "原始非JSON文本"
        assert get_record_detail(conn, "task", 999999) is None
        assert get_record_detail(conn, "unknown", t["id"]) is None

        # Raw SQL string in DB never leaks as dict column; plain string preserved.
        raw_sp = conn.execute("SELECT source_progress FROM records WHERE id = ?", (t["id"],)).fetchone()[0]
        assert raw_sp == "原始非JSON文本"
    finally:
        conn.close()


def test_risk_description_alias_input_and_output(workspace_db):
    with UnitOfWork(workspace_db) as uow:
        r = create_record(uow, "risk", {"title": "风险X", "description": "用description传入"})
        assert r["desc"] == "用description传入"
        r2 = update_record(uow, "risk", r["id"], {"description": "改成新描述"})["item"]
        assert r2["desc"] == "改成新描述"
        assert "description" not in r2


def test_fts_sync_on_create_update_delete(workspace_db):
    with UnitOfWork(workspace_db) as uow:
        t = create_record(uow, "task", task_payload(title="模块开发风险排查", detail="核心链路稳定性"))
    conn = engine.connect(workspace_db, readonly=True)
    try:
        assert len(query_records(conn, {"q": "开发风险"})["items"]) == 1
        assert len(query_records(conn, {"q": "风险"})["items"]) == 1
        assert len(query_records(conn, {"q": "稳定性"})["items"]) == 1
        assert len(query_records(conn, {"q": "完全不存在词"})["items"]) == 0
    finally:
        conn.close()

    with UnitOfWork(workspace_db) as uow:
        update_record(uow, "task", t["id"], {"title": "模块验收确认", "detail": "已全部签署"})
    conn = engine.connect(workspace_db, readonly=True)
    try:
        assert len(query_records(conn, {"q": "开发风险"})["items"]) == 0
        assert len(query_records(conn, {"q": "验收确认"})["items"]) == 1
        assert len(query_records(conn, {"q": "稳定性"})["items"]) == 0
        assert len(query_records(conn, {"q": '异常"引号 OR 1=1'})["items"]) == 0
    finally:
        conn.close()

    with UnitOfWork(workspace_db) as uow:
        delete_records(uow, [("task", t["id"])])
    conn = engine.connect(workspace_db, readonly=True)
    try:
        assert query_records(conn, {"q": "验收确认"})["items"] == []
        assert int(conn.execute("SELECT COUNT(*) FROM record_fts").fetchone()[0]) == 0
    finally:
        conn.close()


def _seed_bulk(conn, n=500):
    now = datetime.now(UTC).isoformat()
    rows = []
    fts_rows = []
    for i in range(1, n + 1):
        kind = ("task", "risk", "agenda")[i % 3]
        status = {"task": "todo", "risk": "open", "agenda": "open"}[kind] if i % 4 else {
            "task": "done", "risk": "resolved", "agenda": "done"
        }[kind]
        due = None if i % 5 == 0 else f"2027-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}"
        rows.append((i, kind, f"合成标题{(i * 7) % 53:02d}号", status, (i % 4) * 10, due, now[:10]))
        fts_rows.append((i, f"合成标题{(i * 7) % 53:02d}号", "正文", "张三" if i % 2 else "李四", kind))
    conn.executemany(
        "INSERT INTO records (id, kind, title, status, order_no, due_date, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[6]) for r in rows],
    )
    conn.executemany(
        "INSERT INTO record_fts (rowid, title, body, owner, kind) VALUES (?, ?, ?, ?, ?)", fts_rows
    )


def test_keyset_pagination_500_no_dup_no_miss_all_sorts(workspace_db):
    conn = engine.connect(workspace_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _seed_bulk(conn, 500)
        conn.execute("COMMIT")

        for sort in ("order_no", "due_date", "title", "status", "created_at"):
            for order in ("asc", "desc"):
                seen: list[int] = []
                cursor = None
                pages = 0
                while True:
                    res = query_records(conn, {
                        "sort": sort, "order": order, "limit": 37, "cursor": cursor,
                    })
                    ids = [it["id"] for it in res["items"]]
                    assert len(ids) <= 37
                    seen.extend(ids)
                    pages += 1
                    assert pages <= 20
                    if not res["page"]["has_more"]:
                        assert res["page"]["next_cursor"] is None
                        break
                    cursor = res["page"]["next_cursor"]
                    assert cursor is not None
                assert len(seen) == 500, (sort, order, len(seen))
                assert set(seen) == set(range(1, 501)), (sort, order)
    finally:
        conn.close()


def test_filters_facets_limit_clamp_and_sql_injection_safety(workspace_db):
    conn = engine.connect(workspace_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _seed_bulk(conn, 230)
        conn.execute("COMMIT")

        res = query_records(conn, {"limit": 999, "include_facets": 1})
        assert len(res["items"]) == 200
        assert res["page"]["has_more"] is True
        assert res["facets"]["kind"]["task"] + res["facets"]["kind"]["risk"] + res["facets"]["kind"]["agenda"] == 230

        filtered = query_records(conn, {"kind": "task", "owner": "张三", "include_facets": 1})
        assert all(it["kind"] == "task" and it["owner"] == "张三" for it in filtered["items"])
        assert sum(filtered["facets"]["kind"].values()) == filtered["facets"]["kind"].get("task", 0)

        bad = query_records(conn, {
            "sort": "order_no; DROP TABLE records;--",
            "order": "asc; DELETE FROM records",
            "kind": "task') OR 1=1 --",
        })
        assert bad["items"] == []
        # Whitelist sort fell back to order_no and table is intact.
        assert int(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]) == 230
        assert int(conn.execute("SELECT COUNT(*) FROM record_fts").fetchone()[0]) == 230
    finally:
        conn.close()


def test_bad_cursor_raises_400(workspace_db):
    conn = engine.connect(workspace_db, readonly=True)
    try:
        with pytest.raises(AppError) as ei:
            query_records(conn, {"cursor": "%%%"})
        assert ei.value.http_status == 400
    finally:
        conn.close()


def test_record_stats(workspace_db):
    conn = engine.connect(workspace_db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = datetime.now(UTC).isoformat()
        conn.executemany(
            "INSERT INTO records (id, kind, title, status, due_date, updated_at) VALUES (?, ?, 't', ?, ?, ?)",
            [
                (1, "task", "doing", "2000-01-01", now),
                (2, "task", "done", "2000-01-01", now),
                (3, "risk", "open", "2000-01-01", now),
                (4, "agenda", "done", "2000-01-01", now),
            ],
        )
        conn.execute("COMMIT")
        stats = record_stats(conn)
        assert stats["total"] == 4
        assert stats["by_kind"] == {"task": 2, "risk": 1, "agenda": 1}
        assert stats["by_status"]["doing"] == 1
        assert stats["doing_count"] == 1
        assert stats["overdue_count"] == 2  # task 1 (not done) and risk 3 (open); done ones excluded
    finally:
        conn.close()


def test_agenda_type_filter_supports_subtypes_pagination_and_facets(workspace_db):
    with UnitOfWork(workspace_db) as uow:
        create_record(uow, "task", task_payload(title="普通工作任务"))
        create_record(uow, "risk", {"title": "普通风险", "desc": "风险描述"})
        create_record(uow, "agenda", {"title": "周报汇报", "agenda_type": "report"})
        create_record(uow, "agenda", {"title": "跨组沟通", "agenda_type": "communicate"})
        create_record(uow, "agenda", {"title": "方案决策", "agenda_type": "decide"})

    conn = engine.connect(workspace_db)
    try:
        report_only = query_records(conn, {"kind": "agenda", "agenda_type": "report"})
        assert [it["title"] for it in report_only["items"]] == ["周报汇报"]

        multi = query_records(conn, {
            "kind": "agenda",
            "agenda_type": "report,communicate",
            "include_facets": 1,
            "group_by": "status",
        })
        assert {it["title"] for it in multi["items"]} == {"周报汇报", "跨组沟通"}
        assert multi["facets"]["kind"] == {"agenda": 2}
        assert sum(g["count"] for g in multi["groups"]) == 2

        page1 = query_records(conn, {"kind": "agenda", "agenda_type": "report,communicate", "limit": 1})
        assert len(page1["items"]) == 1 and page1["page"]["has_more"] is True
        page2 = query_records(conn, {
            "kind": "agenda",
            "agenda_type": "report,communicate",
            "limit": 1,
            "cursor": page1["page"]["next_cursor"],
        })
        assert len(page2["items"]) == 1
        assert page2["items"][0]["id"] != page1["items"][0]["id"]

        bad = query_records(conn, {"kind": "agenda", "agenda_type": "report'); DROP TABLE records;--"})
        assert bad["items"] == []
    finally:
        conn.close()

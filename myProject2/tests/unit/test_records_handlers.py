from __future__ import annotations

import pytest

from app.errors import AppError
from app.modules.records.application.handlers import (
    create_link,
    create_record,
    delete_link,
    delete_records,
    reorder_records,
    update_record,
)
from app.modules.records.queries import get_record_detail, query_records
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def ws_db(db_path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '模块一'), (2, '模块二')")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name) VALUES "
            "(11, 1, 'dev', '开发'), (12, 1, 'st', '测试'), (21, 2, 'dev', '二组开发')"
        )
    finally:
        conn.close()
    return db_path


def tdata(**over):
    d = {
        "title": "任务A", "detail": "详情", "owner": "张三",
        "due_date": "2027-03-01", "stage_id": 11, "module_id": 1,
    }
    d.update(over)
    return d


def test_task_rules_need_info_and_revision_once(ws_db):
    with pytest.raises(AppError) as e1:
        with UnitOfWork(ws_db) as uow:
            create_record(uow, "task", tdata(stage_id=None))
    assert e1.value.http_status == 422 and e1.value.field == "stage_id"
    # Failed create rolled back; revision unchanged.

    with engine.connection(ws_db, readonly=True) as ro:
        rev_after_fail = engine.current_revision(ro)
    assert rev_after_fail == 0

    with UnitOfWork(ws_db) as uow:
        t = create_record(uow, "task", tdata(need_info=1, owner="", due_date=None, detail="信息待补"))
        assert t["need_info"] == 1 and t["owner"] == ""
        # Filling owner + due_date clears need_info automatically.
        out = update_record(uow, "task", t["id"], {"owner": "李四", "due_date": "2027-03-05"})
        assert out["item"]["need_info"] == 0
        assert set(out["changed_fields"]) == {"owner", "due_date", "need_info"}
        # Clearing previously non-empty owner fails even with need_info? need_info now 0 -> 422.
        with pytest.raises(AppError) as e2:
            update_record(uow, "task", t["id"], {"owner": ""})
        assert e2.value.http_status == 422

        # Multiple creates inside one UoW only bump revision once at commit.
        create_record(uow, "task", tdata(title="任务B"))
    assert uow.revision == rev_after_fail + 1


def test_task_done_and_unfinished_dependencies(ws_db):
    with UnitOfWork(ws_db) as uow:
        a = create_record(uow, "task", tdata(title="前置任务"))
        b = create_record(uow, "task", tdata(title="后续任务"))
        create_link(uow, {"from": f"task:{b['id']}", "to": f"task:{a['id']}", "type": "depends"})

        with pytest.raises(AppError) as e1:
            update_record(uow, "task", b["id"], {"status": "done"})
        assert e1.value.message == "完成时须填写完成日期和结果" and e1.value.http_status == 422

        with pytest.raises(AppError) as e2:
            update_record(
                uow, "task", b["id"],
                {"status": "done", "actual_date": "2027-03-01", "result": "完成"},
            )
        assert e2.value.code == "unfinished_dependencies" and e2.value.http_status == 409
        assert f"task:{a['id']}" in e2.value.details["pending"]

        done = update_record(
            uow, "task", b["id"],
            {"status": "done", "actual_date": "2027-03-01", "result": "完成"},
            acknowledgements=[{"type": "dependencies", "id": b["id"]}],
        )["item"]
        assert done["status"] == "done"

        # Reverse edge (b depended on by another) does not block other task completion.
        c = create_record(uow, "task", tdata(title="无关任务"))
        ok = update_record(
            uow, "task", c["id"],
            {"status": "done", "actual_date": "2027-03-01", "result": "ok"},
        )["item"]
        assert ok["status"] == "done"


def test_links_rules_progress_ownership_and_delete(ws_db):
    with UnitOfWork(ws_db) as uow:
        a = create_record(uow, "task", tdata(progress=[{"id": "pa1", "date": "2027-01-01", "body": "进展1"}]))
        b = create_record(uow, "task", tdata(title="任务B"))
        with pytest.raises(AppError):
            create_link(uow, {"from": f"task:{a['id']}", "to": f"task:{a['id']}", "type": "related"})
        with pytest.raises(AppError):
            create_link(uow, {"from": f"task:{a['id']}", "to": f"task:{b['id']}", "type": "bogus"})
        with pytest.raises(AppError):
            create_link(uow, {"from": f"task:{a['id']}", "to": "task:999999", "type": "related"})
        with pytest.raises(AppError):
            create_link(
                uow,
                {"from": f"task:{a['id']}", "to": f"task:{b['id']}", "type": "progress", "progress_id": "nope"},
            )
        lk = create_link(
            uow,
            {"from": f"task:{a['id']}", "to": f"task:{b['id']}", "type": "progress", "progress_id": "pa1"},
        )
        assert lk["from"] == f"task:{a['id']}" and lk["progress_id"] == "pa1" and lk["id"] > 0
        with pytest.raises(AppError) as dup:
            create_link(
                uow,
                {"from": f"task:{a['id']}", "to": f"task:{b['id']}", "type": "progress", "progress_id": "pa1"},
            )
        assert dup.value.http_status == 422

        assert delete_link(uow, {"from": f"task:{a['id']}", "to": f"task:{b['id']}", "type": "progress", "progress_id": "pa1"}) is None
        detail_a = get_record_detail(uow.conn, "task", a["id"])
        assert detail_a["links"] == []


def test_progress_add_update_and_agenda_closure(ws_db):
    with UnitOfWork(ws_db) as uow:
        t = create_record(
            uow, "task",
            tdata(owner="张三", due_date="2027-03-01", status="done", actual_date="2027-03-01", result="交付完毕",
                  progress=[{"id": "p1", "date": "2027-02-01", "body": "旧条目"}]),
        )
        assert t["status"] == "done"

        # progress_add without date -> 422
        with pytest.raises(AppError):
            update_record(uow, "task", t["id"], {}, progress_add=[{"id": "p2", "body": "缺日期"}])
        # progress_add + progress_update valid; unchanged legacy kept.
        res = update_record(
            uow, "task", t["id"], {},
            progress_add=[{"id": "p2", "date": "2027-02-05", "body": "新进展"}],
            progress_update=[{"id": "p1", "body": "修改旧条目正文"}],
        )
        progs = {p["id"]: p for p in res["item"]["progress"]}
        assert progs["p1"]["body"] == "修改旧条目正文" and progs["p1"]["date"] == "2027-02-01"
        assert progs["p2"]["date"] == "2027-02-05"
        assert "progress" in res["changed_fields"]

        ag = create_record(
            uow, "agenda",
            {"title": "补录事项", "agenda_type": "communicate", "status": "done", "completion_task_id": t["id"]},
        )
        assert ag["completion_task_id"] == t["id"]
        assert ag["completion_task_pending"] == 0
        assert t["id"] in ag["task_ids"]

        # Reopening task (actual_date != due_date breaks complete_work) auto-unlinks completion ref.
        reopened = update_record(uow, "task", t["id"], {"status": "doing", "actual_date": "2027-03-02"})["item"]
        assert reopened["status"] == "doing"
        ag_after = get_record_detail(uow.conn, "agenda", ag["id"])
        assert ag_after["completion_task_id"] is None
        assert ag_after["completion_task_pending"] == 1

        # Fresh open agenda transitioning to done without ref requires done_date + conclusion.
        ag2 = create_record(uow, "agenda", {"title": "普通事项", "agenda_type": "report"})
        with pytest.raises(AppError) as e:
            update_record(uow, "agenda", ag2["id"], {"status": "done"})
        assert e.value.message == "已完成事项须填写完成日期与结论"
        done_ag = update_record(
            uow, "agenda", ag2["id"], {"status": "done", "done_date": "2027-03-03", "conclusion": "已沟通结论"},
        )["item"]
        assert done_ag["status"] == "done" and done_ag["completion_task_pending"] == 1


def test_delete_cascades_links_fts_tombstones_and_reorder(ws_db):
    with UnitOfWork(ws_db) as uow:
        t1 = create_record(uow, "task", tdata(title="待删任务", order_no=0))
        t2 = create_record(uow, "task", tdata(title="保留任务", order_no=1))
        t3 = create_record(uow, "task", tdata(title="第三任务", order_no=2))
        rk = create_record(uow, "risk", {"title": "关联风险", "desc": "描述"})
        ag = create_record(
            uow, "agenda", {"title": "关联事项", "agenda_type": "decide", "task_ids": [t1["id"], t2["id"]], "risk_ids": [rk["id"]]}
        )
        create_link(uow, {"from": f"task:{t2['id']}", "to": f"task:{t1['id']}", "type": "depends"})
        create_link(uow, {"from": f"agenda:{ag['id']}", "to": f"task:{t1['id']}", "type": "related"})

        out = delete_records(uow, [("task", t1["id"]), ("risk", rk["id"])])
        assert out == {"deleted": [{"kind": "task", "id": t1["id"]}, {"kind": "risk", "id": rk["id"]}]}

        assert uow.conn.execute("SELECT COUNT(*) FROM record_links").fetchone()[0] == 0
        assert uow.conn.execute("SELECT COUNT(*) FROM agenda_task_links WHERE task_id = ?", (t1["id"],)).fetchone()[0] == 0
        assert uow.conn.execute("SELECT COUNT(*) FROM agenda_risk_links WHERE risk_id = ?", (rk["id"],)).fetchone()[0] == 0
        assert uow.conn.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0] == 2
        ag_detail = get_record_detail(uow.conn, "agenda", ag["id"])
        assert ag_detail["task_ids"] == [t2["id"]] and ag_detail["risk_ids"] == []
        assert query_records(uow.conn, {"q": "待删任务"})["items"] == []

        with pytest.raises(AppError) as retired:
            uow.ensure_id_available("task", t1["id"])
        assert retired.value.code == "retired_id"

        reorder_records(uow, "task", [t3["id"], t2["id"]])
    conn = engine.connect(ws_db, readonly=True)
    try:
        assert get_record_detail(conn, "task", t3["id"])["order_no"] == 0
        assert get_record_detail(conn, "task", t2["id"])["order_no"] == 1
        with UnitOfWork(ws_db) as uow:
            with pytest.raises(AppError):
                reorder_records(uow, "task", [t2["id"], t2["id"]])
    finally:
        conn.close()


def test_single_field_title_patch_write_budget_and_trace(ws_db):
    with UnitOfWork(ws_db) as uow:
        t1 = create_record(
            uow, "task",
            tdata(progress=[{"id": "p1", "date": "2027-01-01", "body": "进展内容"}, {"id": "p2", "date": "2027-01-02", "body": "另一条"}]),
        )
        t2 = create_record(uow, "task", tdata(title="不受影响任务", detail="别的详情"))
        rk = create_record(uow, "risk", {"title": "无关风险", "desc": "风险正文"})

    conn = engine.connect(ws_db, readonly=True)
    other_before = {
        r[0]: r[1] for r in conn.execute("SELECT id, updated_at FROM records WHERE id != ?", (t1["id"],))
    }
    conn.close()

    uow = UnitOfWork(ws_db)
    uow.__enter__()
    stmts: list[str] = []
    uow.conn.set_trace_callback(stmts.append)
    try:
        res = update_record(uow, "task", t1["id"], {"title": "只改标题的一次PATCH"})
        audit_before = int(uow.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
        outbox_before = int(uow.conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0])
        uow.__exit__(None, None, None)
    except BaseException as exc:
        uow.__exit__(type(exc), exc, exc.__traceback__)
        raise

    assert res["changed_fields"] == ["title"]
    all_writes = [
        s for s in stmts
        if s.lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ", "REPLACE "))
    ]
    assert len(all_writes) <= 12, all_writes
    assert sum(1 for s in all_writes if s.lstrip().upper().startswith("UPDATE RECORDS")) == 1
    assert not [s for s in all_writes if "task_details" in s or "progress_entries" in s]
    assert audit_before == 3 and outbox_before == 3

    conn = engine.connect(ws_db, readonly=True)
    try:
        others_after = {
            r[0]: r[1] for r in conn.execute("SELECT id, updated_at FROM records WHERE id != ?", (t1["id"],))
        }
        assert others_after == other_before
        assert get_record_detail(conn, "task", t2["id"])["title"] == "不受影响任务"
        assert get_record_detail(conn, "risk", rk["id"])["desc"] == "风险正文"
        assert int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]) == audit_before + 1
        assert int(conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()[0]) == outbox_before + 1
    finally:
        conn.close()

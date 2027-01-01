from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from app.domain_common import clean_title
from app.errors import AppError
from app.modules.records.domain import (
    LINK_TYPES,
    complete_work,
    confirm_deletion_for_targets,
    on_task_reopened,
    validate_agenda,
    validate_link,
    validate_links,
    validate_progress_entries,
    validate_progress_id,
    validate_record,
    validate_risk,
    validate_task,
)


def base_ctx():
    return {
        "modules": {1: {"id": 1, "name": "M1"}, 2: {"id": 2, "name": "M2"}},
        "stages": {
            11: {"id": 11, "module_id": 1, "name": "开发"},
            12: {"id": 12, "module_id": 2, "name": "测试"},
        },
        "tasks": {
            5: {"id": 5, "kind": "task", "title": "前置", "status": "doing", "stage_id": 11, "module_id": 1},
            6: {
                "id": 6, "kind": "task", "title": "补录工作", "status": "done",
                "owner": "张三", "result": "已交付", "actual_date": "2026-03-01",
                "due_date": "2026-03-01", "stage_id": 11, "module_id": 1,
                "progress": [{"id": "p1", "date": "2026-03-01", "body": "完成"}],
            },
        },
        "risks": {8: {"id": 8, "kind": "risk", "status": "open", "title": "R"}},
        "agendas": {},
        "links": [],
    }


def expect_422(fn, msg_part: str | None = None, field: str | None = None):
    with pytest.raises(AppError) as ei:
        fn()
    err = ei.value
    assert err.http_status == 422, (err.code, err.message)
    assert err.code == "validation_error"
    assert err.details["field"]
    if msg_part:
        assert msg_part in err.message, err.message
    if field:
        assert err.details["field"] == field, err.details
    return err


def valid_task_data(**over):
    d = dict(kind="task", title="任务A", status="todo", detail="详情", owner="李四", due_date="2026-04-01",
             stage_id=11, module_id=1)
    d.update(over)
    return d


def test_task_create_rules_and_need_info_clear():
    ctx = base_ctx()
    t = validate_task(valid_task_data(), ctx=ctx, business_date="2026-03-01")
    assert t["created_at"] == "2026-03-01" and t["need_info"] == 0

    expect_422(lambda: validate_task(valid_task_data(stage_id=None), ctx=ctx), field="stage_id")
    expect_422(lambda: validate_task(valid_task_data(stage_id=12, module_id=1), ctx=ctx), field="module_id")
    expect_422(lambda: validate_task(valid_task_data(detail=""), ctx=ctx), field="detail")
    expect_422(lambda: validate_task(valid_task_data(owner=""), ctx=ctx), field="owner")
    expect_422(lambda: validate_task(valid_task_data(due_date=None), ctx=ctx), field="due_date")

    # need_info or source_progress allows owner/due_date blank, but never detail.
    t_info = validate_task(valid_task_data(need_info=1, owner="", due_date=None), ctx=ctx)
    assert t_info["need_info"] == 1
    t_src = validate_task(valid_task_data(source_progress={"record": "task:6"}, owner="", due_date=None), ctx=ctx)
    assert t_src["owner"] == ""
    expect_422(lambda: validate_task(valid_task_data(need_info=1, detail=""), ctx=ctx), field="detail")

    # Filling both owner and due_date auto-clears need_info to 0.
    t_filled = validate_task({"owner": "王五", "due_date": "2026-04-02"}, prev=t_info, ctx=ctx)
    assert t_filled["need_info"] == 0

    # Clearing previously non-empty owner/due_date on update fails.
    expect_422(lambda: validate_task({"detail": " "}, prev=t, ctx=ctx), field="detail")
    expect_422(lambda: validate_task({"owner": ""}, prev=t, ctx=ctx), field="owner")

    # created_at immutable once set.
    expect_422(lambda: validate_task({"created_at": "2026-03-05"}, prev=t, ctx=ctx), "不可篡改", "created_at")

    # Bad IDs: bool, 0, > 2**53-1.
    for bad in (True, 0, -1, 2**53):
        expect_422(lambda b=bad: validate_task(valid_task_data(stage_id=b), ctx=ctx))


def test_task_done_closure_exact_message_and_created_at_format():
    ctx = base_ctx()
    doing = validate_task(valid_task_data(), ctx=ctx)
    err = expect_422(lambda: validate_task({"status": "done"}, prev=doing, ctx=ctx), "完成时须填写完成日期和结果")
    assert err.message == "完成时须填写完成日期和结果"
    done = validate_task({"status": "done", "actual_date": "2026-04-01", "result": "完成"}, prev=doing, ctx=ctx)
    assert done["status"] == "done"
    # Changing completion field of an already-done task revalidates closure.
    expect_422(lambda: validate_task({"result": "  "}, prev=done, ctx=ctx), "完成时须填写完成日期和结果")
    t2 = validate_task(valid_task_data(created_at="2026-03-01 10:20:30"), ctx=ctx)
    assert t2["created_at"] == "2026-03-01 10:20:30"
    expect_422(lambda: validate_task(valid_task_data(created_at="2026/03/01"), ctx=ctx))


def test_unfinished_dependencies_direction_and_ack():
    ctx = base_ctx()
    task = validate_task(valid_task_data(id=9, status="doing"), ctx=ctx)
    # src=9 depends on dst=5 (which is doing -> unfinished). Also accept from/to format.
    ctx["links"] = [{"type": "depends", "src_kind": "task", "src_id": 9, "dst_kind": "task", "dst_id": 5}]
    err = None
    with pytest.raises(AppError) as ei:
        validate_task({"status": "done", "actual_date": "2026-04-01", "result": "done"}, prev=task, ctx=ctx)
    err = ei.value
    assert err.code == "unfinished_dependencies" and err.http_status == 409
    assert "task:5" in err.details["pending"]

    ok = validate_task(
        {"status": "done", "actual_date": "2026-04-01", "result": "done"}, prev=task, ctx=ctx,
        acknowledgements=[{"type": "dependencies", "id": 9}],
    )
    assert ok["status"] == "done"

    # Once prerequisite 5 reaches done, closure needs no confirmation.
    ctx2 = base_ctx()
    ctx2["tasks"][5]["status"] = "resolved"
    ctx2["links"] = [{"type": "depends", "from": "task:9", "to": "task:5"}]
    ok2 = validate_task({"status": "done", "actual_date": "2026-04-01", "result": "done"}, prev=task, ctx=ctx2)
    assert ok2["status"] == "done"

    # Reverse direction (9 is depended on by 5) does NOT block 9 from finishing.
    ctx3 = base_ctx()
    ctx3["links"] = [{"type": "depends", "from": "task:5", "to": "task:9"}]
    assert validate_task({"status": "done", "actual_date": "2026-04-01", "result": "done"}, prev=task, ctx=ctx3)["status"] == "done"


def test_risk_rules():
    ctx = base_ctx()
    r = validate_risk({"title": "风险1", "desc": "描述", "task_id": 6}, ctx=ctx)
    assert r["stage_id"] == 11  # inherited from task 6
    expect_422(lambda: validate_risk({"title": "风险1", "desc": "d", "task_id": 999}, ctx=ctx), field="task_id")
    expect_422(lambda: validate_risk({"title": "风险1", "desc": "d", "task_id": 6, "stage_id": 12}, ctx=ctx), "风险工作项与阶段不匹配", "task_id")
    expect_422(lambda: validate_risk({"title": "风险1", "desc": "d", "stage_id": 12, "module_id": 1}, ctx=ctx), field="module_id")
    expect_422(lambda: validate_risk({"title": "", "desc": "d"}, ctx=ctx), "请填写风险标题")
    expect_422(lambda: validate_risk({"title": "x", "desc": " "}, ctx=ctx), "请填写风险描述")
    r2 = validate_risk({"title": "x", "description": "描述2", "status": "resolved"}, ctx=ctx)
    assert r2["desc"] == "描述2" and r2["status"] == "resolved"


def test_complete_work_and_agenda_closure():
    ctx = base_ctx()
    t_done = ctx["tasks"][6]
    assert complete_work(t_done)
    assert not complete_work({**t_done, "actual_date": "2026-03-02"})
    assert not complete_work({**t_done, "result": " "})
    assert not complete_work({**t_done, "owner": ""})
    assert not complete_work({**t_done, "status": "doing"})

    # First set of completion_task_id requires agenda status done + complete_work task.
    a = validate_agenda(
        {"title": "汇报", "agenda_type": "report", "status": "done", "completion_task_id": 6, "task_ids": [6]},
        ctx=ctx,
    )
    assert 6 in a["task_ids"] and a["task_ids"].count(6) == 1 and a["completion_task_pending"] is False

    expect_422(
        lambda: validate_agenda(
            {"title": "汇报", "agenda_type": "report", "status": "open", "completion_task_id": 6}, ctx=ctx
        ),
        "补录工作须完成",
    )
    expect_422(
        lambda: validate_agenda(
            {"title": "汇报", "agenda_type": "report", "status": "done", "completion_task_id": 5}, ctx=ctx
        ),
        "补录工作须完成",
    )

    # Done without ref requires done_date + conclusion and sets pending=True.
    err = expect_422(lambda: validate_agenda({"title": "决策", "agenda_type": "decide", "status": "done"}, ctx=ctx), "已完成事项须填写完成日期与结论")
    assert err.message == "已完成事项须填写完成日期与结论"
    a2 = validate_agenda(
        {"title": "决策", "agenda_type": "decide", "status": "done", "done_date": "2026-03-02", "conclusion": "通过"}, ctx=ctx
    )
    assert a2["completion_task_pending"] is True and a2["completion_task_id"] is None

    # Leaving done clears ref and pending.
    reopened = validate_agenda({"status": "open"}, prev=a, ctx=ctx)
    assert reopened["completion_task_id"] is None and reopened["completion_task_pending"] is False

    # Reopening linked task auto-unlinks completion_task_id on agenda.
    task_after = {**t_done, "status": "doing"}
    ctx_open = {**ctx, "tasks": {**ctx["tasks"], 6: task_after}}
    a_unlinked = validate_agenda({}, prev=a, ctx=ctx_open)
    assert a_unlinked["completion_task_id"] is None and a_unlinked["completion_task_pending"] is True

    helper_res = on_task_reopened(a, t_done, task_after)
    assert helper_res["completion_task_id"] is None and helper_res["completion_task_pending"] is True

    # task_ids / risk_ids type & uniqueness & existence.
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "communicate", "task_ids": [999]}, ctx=ctx), field="task_ids")
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "communicate", "task_ids": [6, 6]}, ctx=ctx), field="task_ids")
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "communicate", "task_ids": ["6"]}, ctx=ctx), field="task_ids")
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "communicate", "risk_ids": [999]}, ctx=ctx), field="risk_ids")
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "bad"}, ctx=ctx), field="agenda_type")


def test_progress_entries_rules():
    prev = [{"id": "old1", "body": "历史条目"}]
    kept = validate_progress_entries(prev, prev=prev)
    assert kept == prev  # unchanged historical entry without date allowed

    expect_422(lambda: validate_progress_entries([{"id": "new1", "body": "b"}], prev=prev))
    expect_422(lambda: validate_progress_entries([{"id": "old1", "body": "改了正文"}], prev=prev), field="progress[0].date")
    ok = validate_progress_entries([{"id": "old1", "body": "改了正文", "date": "2026-03-03"}], prev=prev)
    assert ok[0]["date"] == "2026-03-03"
    expect_422(lambda: validate_progress_entries([{"id": "a", "body": "x", "date": "2026-01-01"}, {"id": "a", "body": "y", "date": "2026-01-01"}]), field="progress[1].id")
    expect_422(lambda: validate_progress_entries([{"id": "", "body": "x", "date": "2026-01-01"}]))
    expect_422(lambda: validate_progress_entries([{"id": "x" * 161, "body": "x", "date": "2026-01-01"}]))
    expect_422(lambda: validate_progress_entries([{"id": "a", "body": " ", "date": "2026-01-01"}]), field="progress[0].body")


def test_record_links_rules():
    ctx = base_ctx()
    ctx["tasks"][5]["progress"] = [{"id": "pr5", "date": "2026-01-01", "body": "进展"}]
    for t in LINK_TYPES:
        l = validate_link({"src_kind": "task", "src_id": 6, "dst_kind": "task", "dst_id": 5, "type": t}, ctx=ctx)
        assert l["progress_key"] == "" and l["from"] == "task:6"

    expect_422(lambda: validate_link({"from": "task:5", "to": "task:5", "type": "related"}, ctx=ctx), "自关联")
    expect_422(lambda: validate_link({"from": "task:5", "to": "task:6", "type": "unknown"}, ctx=ctx), field="type")
    expect_422(lambda: validate_link({"from": "task:5", "to": "task:999", "type": "related"}, ctx=ctx), field="dst_id")
    expect_422(lambda: validate_link({"from": "task:5", "to": "task:6", "type": "progress", "progress_id": 123}, ctx=ctx), field="progress_id")

    # progress_id must belong to src record 5 (pr5 belongs to 5; p1 belongs to 6).
    okp = validate_link({"src_kind": "task", "src_id": 5, "dst_kind": "task", "dst_id": 6, "type": "progress", "progress_id": "pr5"}, ctx=ctx)
    assert okp["progress_key"] == "pr5"
    expect_422(lambda: validate_link({"src_kind": "task", "src_id": 5, "dst_kind": "task", "dst_id": 6, "type": "progress", "progress_id": "p1"}, ctx=ctx), field="progress_id")
    validate_progress_id("pr5", ctx["tasks"][5]["progress"])
    with pytest.raises(AppError):
        validate_progress_id("nope", ctx["tasks"][5]["progress"])

    existing = [okp]
    expect_422(lambda: validate_link({"src_kind": "task", "src_id": 5, "dst_kind": "task", "dst_id": 6, "type": "progress", "progress_id": "pr5"}, ctx=ctx, existing_links=existing), "不可重复")
    # Different progress_id or null progress_key are distinct, batch duplicates rejected.
    validate_link({"src_kind": "task", "src_id": 5, "dst_kind": "task", "dst_id": 6, "type": "progress", "progress_id": None}, ctx=ctx, existing_links=existing)
    with pytest.raises(AppError):
        validate_links([okp, dict(okp)], ctx=ctx, existing_links=[])


def test_deletion_confirmation_helper():
    items = [{"kind": "module", "id": 1, "row": {"name": "甲"}}]
    assert confirm_deletion_for_targets(items, [{"type": "module", "id": 1, "name": "甲"}])
    with pytest.raises(AppError) as ei:
        confirm_deletion_for_targets(items, [])
    assert ei.value.http_status == 409 and ei.value.code == "confirm_deletion"


def test_task_rejects_formatting_only_title():
    expect_422(lambda: validate_task(valid_task_data(title="~"), ctx=base_ctx()), field="title")


@given(
    title=st.text(min_size=1, max_size=20).filter(clean_title),
    owner=st.text(min_size=1, max_size=10).filter(str.strip),
    due=st.dates().map(lambda d: d.isoformat()),
    result=st.text(min_size=1, max_size=15).filter(str.strip),
    switch_done=st.booleans(),
)
@settings(max_examples=60, deadline=None)
def test_hypothesis_task_done_fields_closed_after_any_valid_op(title, owner, due, result, switch_done):
    ctx = base_ctx()
    t = validate_task(valid_task_data(title=title, owner=owner, due_date=due), ctx=ctx)
    patch = {"status": "done", "actual_date": due, "result": result} if switch_done else {"detail": "新详情"}
    out = validate_task(patch, prev=t, ctx=ctx)
    if out["status"] == "done" and t["status"] != "done":
        assert out["actual_date"] and out["result"].strip()


@given(
    ops=st.lists(
        st.sampled_from([
            "complete_task", "reopen_task", "set_ref", "clear_ref", "agenda_done_manual",
            "agenda_open", "link_other_task",
        ]),
        min_size=1, max_size=30,
    )
)
@settings(max_examples=60, deadline=None)
def test_hypothesis_agenda_completion_invariants_hold(ops):
    ctx = base_ctx()
    task_states = {
        6: dict(ctx["tasks"][6]),
        5: {**ctx["tasks"][5], "actual_date": "2026-03-01", "due_date": "2026-03-01", "result": "ok"},
    }
    cur_tasks = dict(task_states)
    agenda = {"id": 20, "kind": "agenda", "title": "事项", "agenda_type": "communicate", "status": "open",
              "task_ids": [], "risk_ids": [], "completion_task_id": None, "completion_task_pending": False}

    for op in ops:
        ctx_now = {**ctx, "tasks": cur_tasks}
        candidate = dict(agenda)
        if op == "complete_task":
            cur_tasks[6] = {**cur_tasks[6], "status": "done", "owner": "甲", "result": "r", "actual_date": cur_tasks[6]["due_date"]}
            if agenda.get("completion_task_id") is None:
                candidate.update(completion_task_id=6, status="done")
        elif op == "reopen_task":
            cur_tasks[6] = {**cur_tasks[6], "status": "doing", "result": ""}
        elif op == "set_ref" and 6 in cur_tasks and complete_work(cur_tasks[6]):
            candidate.update(completion_task_id=6, status="done")
        elif op == "clear_ref":
            candidate.update(completion_task_id=None, status="done", done_date="2026-03-01", conclusion="确认完成")
        elif op == "agenda_done_manual":
            candidate.update(status="done", completion_task_id=None, done_date="2026-03-02", conclusion="人工确认")
        elif op == "agenda_open":
            candidate.update(status="open")
        elif op == "link_other_task":
            candidate.update(task_ids=[5])

        try:
            nxt = validate_agenda(candidate, prev=agenda, ctx=ctx_now)
        except AppError as err:
            assert err.http_status in (422,)
            continue
        agenda = nxt
        if agenda["status"] != "done":
            assert agenda["completion_task_id"] is None
            assert not agenda["completion_task_pending"]
        if agenda["status"] == "done" and agenda.get("completion_task_id") is not None:
            ref = agenda["completion_task_id"]
            assert ref in agenda["task_ids"]
            assert len(agenda["task_ids"]) == len(set(agenda["task_ids"]))
            assert agenda["completion_task_pending"] is False
            assert complete_work(cur_tasks[ref])


def test_risk_and_agenda_doing_status_is_valid_without_completing():
    ctx = base_ctx()
    risk = validate_risk(
        {"title": "进行中风险", "desc": "影响范围", "status": "doing", "due": "2026-04-05"},
        ctx=ctx,
    )
    assert risk["status"] == "doing"
    moved_back = validate_risk({"status": "open"}, prev=risk, ctx=ctx)
    assert moved_back["status"] == "open"
    expect_422(lambda: validate_risk({"title": "x", "desc": "d", "status": "todo"}, ctx=ctx), field="status")
    expect_422(lambda: validate_risk({"title": "x", "desc": "d", "status": "done"}, ctx=ctx), field="status")

    agenda = validate_agenda(
        {"title": "推进中事项", "agenda_type": "communicate", "status": "doing"},
        ctx=ctx,
    )
    assert agenda["status"] == "doing"
    assert agenda["completion_task_id"] is None and agenda["completion_task_pending"] is False
    moved_back_agenda = validate_agenda({"status": "open"}, prev=agenda, ctx=ctx)
    assert moved_back_agenda["status"] == "open"
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "report", "status": "todo"}, ctx=ctx), field="status")
    expect_422(lambda: validate_agenda({"title": "x", "agenda_type": "report", "status": "resolved"}, ctx=ctx), field="status")


def test_doing_extension_keeps_completion_validation_intact():
    ctx = base_ctx()
    expect_422(
        lambda: validate_agenda({"title": "事项", "agenda_type": "decide", "status": "done"}, ctx=ctx),
        "已完成事项须填写完成日期与结论",
    )
    prev_task = validate_task(
        {"title": "任务", "detail": "详情", "owner": "甲", "due_date": "2026-04-01", "stage_id": 11, "status": "todo"},
        ctx=ctx,
    )
    expect_422(lambda: validate_task({"status": "done"}, prev=prev_task, ctx=ctx), "完成时须填写完成日期和结果")

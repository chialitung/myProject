from __future__ import annotations

import sqlite3

import pytest

from app.errors import AppError
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.modules.ai.pipeline.copilot import (
    apply_action_plan,
    clear_plan_cache,
    dry_run_plan,
    generate_action_plan,
    run_copilot_chat,
    undo_action_apply,
)
from app.modules.ai.tools import TOOL_ARG_MODELS, execute_tool
from app.modules.records.application.handlers import create_record
from app.platform.config import paths_for_db
from app.platform.db import engine


@pytest.fixture
def rich_db(db_path):
    ctx = __import__("app.bootstrap.context", fromlist=["AppContext"]).AppContext(db_path)
    with ctx.uow() as uow:
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (1, '支付模块', 1)")
        uow.execute("INSERT INTO modules (id, name, order_no) VALUES (2, '库存模块', 2)")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name, order_no, plan_start, plan_end) VALUES (1, 1, 1, 'dev', '开发实施', 1, '2026-12-01', '2026-12-20')")
    from app.modules.requirements.application.service import save_requirement

    with ctx.uow() as uow:
        save_requirement(uow, {
            "id": "Q18", "title": "支付对账优化需求", "requester": "王产品",
            "proposed_at": "2026-12-01", "description": "优化对账流程体验", "module_id": 1,
            "status": "review", "version": "", "reason": "",
        }, [], True)
    ids = []
    for i in range(60):
        with ctx.uow() as uow:
            d = create_record(uow, "task", {
                "title": f"支付联调任务{i}", "stage_id": 1, "module_id": 1,
                "owner": "张三", "due_date": "2026-12-15", "detail": f"详情{i}",
            })
            ids.append(d["id"])
    clear_plan_cache()
    yield ctx, ids
    ctx.close_services()


def test_seven_tools_and_limit_clamp(rich_db):
    ctx, ids = rich_db
    with engine.connection(ctx.db_path, readonly=True) as conn:
        assert len(TOOL_ARG_MODELS) == 7
        s = execute_tool(conn, "search_records", {"query": "支付联调", "limit": 500})
        assert len(s["items"]) <= 50 and s["truncated"] is True
        d = execute_tool(conn, "get_record_detail", {"ref": f"task:{ids[0]}"})
        assert d["item"]["title"].startswith("支付联调任务")
        nb = execute_tool(conn, "get_neighbors", {"ref": f"task:{ids[0]}", "depth": 1})
        assert "items" in nb
        rk = execute_tool(conn, "summarize_risks", {})
        assert "items" in rk
        gw = execute_tool(conn, "get_gantt_window", {"start": "2026-12-01", "end": "2026-12-31"})
        assert gw["count"] >= 1
        rq = execute_tool(conn, "search_requirements", {"query": "对账"})
        assert rq["count"] == 1 and rq["items"][0]["id"] == "Q18"
        wf = execute_tool(conn, "get_weekly_facts", {"report_date": "2026-12-20"})
        assert "modules" in wf
        bad = execute_tool(conn, "search_records", {"unknown_arg": 1, "limit": -5})
        assert "error" in bad


def test_copilot_chat_tool_loop_ref_filter_and_order(rich_db):
    ctx, ids = rich_db
    good_ref = f"task:{ids[0]}"
    fp = FakeProvider([
        {"tool_calls": [{"tool": "search_records", "args": {"query": "支付联调", "limit": 5}}]},
        {"final": f"查到任务 [ref:{good_ref}]，另有编造 [ref:task:999999] 与 [ref:evil:1]。"},
    ])
    gw = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)
    evs = list(run_copilot_chat(ctx.db_path, gw, "支付联调进展如何"))
    order = [e["event"] for e in evs]
    first_tool = order.index("tool")
    first_delta = order.index("delta")
    first_refs = order.index("refs")
    done_idx = order.index("done")
    assert first_tool < first_delta < first_refs < done_idx

    done = next(e["data"] for e in evs if e["event"] == "done")
    assert f"[ref:{good_ref}]" in done["text"]
    assert "999999" not in done["text"] and "evil:1" not in done["text"]
    assert "task:999999" in done["hallucinated_refs"] and "evil:1" in done["hallucinated_refs"]
    assert good_ref in done["refs"]

    # Cap tool loop at 5 rounds
    fp_loop = FakeProvider(by_purpose={"copilot_chat": [{"tool_calls": [{"tool": "search_records", "args": {"limit": 1}}]}]})
    gw_loop = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp_loop)
    loop_evs = list(run_copilot_chat(ctx.db_path, gw_loop, "循环测试", max_rounds=5))
    done_loop = next(e["data"] for e in loop_evs if e["event"] == "done")
    assert done_loop["tool_rounds"] <= 5 and done_loop["ok"] is True
    assert "已基于前" in done_loop["text"]


def _full_db_snapshot(db_path):
    conn = sqlite3.connect(str(db_path))
    out = {}
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    for t in tables:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})").fetchall()]
        rows = conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
        out[t] = (cols, rows)
    out["_workspace_meta"] = conn.execute("SELECT * FROM workspace_meta").fetchall()
    out["_id_alloc"] = conn.execute("SELECT * FROM id_alloc ORDER BY kind").fetchall()
    conn.close()
    return out


def test_action_plan_dry_run_zero_db_side_effects_and_polish_forcing(rich_db):
    ctx, ids = rich_db
    items = [
        {"plan_item_id": "P1", "description": "改标题", "action_kind": "polish_only", "command": {"op": "update", "type": "task", "id": ids[0], "data": {"title": "支付联调任务0（优化）"}}},
        {"plan_item_id": "P2", "description": "改标题带数字", "action_kind": "polish_only", "command": {"op": "update", "type": "task", "id": ids[1], "data": {"title": "支付联调任务1改预算99万元"}}},
        {"plan_item_id": "P3", "description": "新建风险", "action_kind": "content_edit", "command": {"op": "create", "type": "risk", "data": {"title": "新风险计划项", "desc": "风险描述内容"}}},
        {"plan_item_id": "P4", "description": "改负责人", "action_kind": "content_edit", "command": {"op": "update", "type": "task", "id": ids[2], "data": {"owner": "赵六"}}},
        {"plan_item_id": "P5", "description": "删除模块需确认冲突", "action_kind": "relation_change", "command": {"op": "delete", "type": "module", "id": 1}},
    ]
    before = _full_db_snapshot(ctx.db_path)
    dry = dry_run_plan(ctx.db_path, items)
    after = _full_db_snapshot(ctx.db_path)
    assert before == after  # row counts, revision, id_alloc, table contents all identical
    assert [d["precheck_status"] for d in dry] == ["ready", "ready", "ready", "ready", "conflict"]
    assert dry[1]["action_kind"] == "business_change" and dry[1]["forced_change_kind"] is True
    assert dry[0]["action_kind"] == "polish_only"
    assert dry[0]["diff"][0]["before"] != dry[0]["diff"][0]["after"]

    # Full generate_action_plan path also leaves business tables + revision + id_alloc untouched
    fp = FakeProvider([{"summary": "批量修改", "items": items}])
    gw = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)
    snap_b = _full_db_snapshot(ctx.db_path)
    plan = generate_action_plan(ctx, "修改支付任务", gateway=gw)
    snap_a = _full_db_snapshot(ctx.db_path)
    for t in snap_b:
        if t.startswith("ai_") or t == "outbox_events":
            continue
        assert snap_b[t] == snap_a[t], t
    assert len(plan["items"]) == 5
    assert plan["items"][4]["precheck_status"] == "conflict"
    assert plan["items"][1]["action_kind"] == "business_change"


def test_apply_selected_subset_audit_idempotency_and_undo(rich_db):
    ctx, ids = rich_db
    items = [
        {"plan_item_id": "P1", "description": "改负责人A", "action_kind": "content_edit", "command": {"op": "update", "type": "task", "id": ids[0], "data": {"owner": "孙七"}}},
        {"plan_item_id": "P2", "description": "改负责人B", "action_kind": "content_edit", "command": {"op": "update", "type": "task", "id": ids[1], "data": {"owner": "周八"}}},
    ]
    fp = FakeProvider([{"summary": "改两人负责人", "items": items}])
    gw = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=fp)
    plan = generate_action_plan(ctx, "改两人负责人", gateway=gw)
    rev0 = _full_db_snapshot(ctx.db_path)["_workspace_meta"][0][1]

    applied = apply_action_plan(ctx, plan["plan_id"], ["P2"], if_match=rev0, idempotency_key="apply-subset-1")
    assert applied["data"]["applied_count"] == 1
    assert applied["data"]["results"][0]["plan_item_id"] == "P2"
    with engine.connection(ctx.db_path, readonly=True) as conn:
        o1 = conn.execute("SELECT owner FROM records WHERE id = ?", (ids[0],)).fetchone()[0]
        o2 = conn.execute("SELECT owner FROM records WHERE id = ?", (ids[1],)).fetchone()[0]
        audit_rows = conn.execute("SELECT id, source FROM audit_log WHERE workspace_revision = ?", (applied["revision"],)).fetchall()
    assert o1 == "张三" and o2 == "周八"
    assert audit_rows and all(r[1] == "ai_copilot" for r in audit_rows)
    assert applied["data"]["results"][0]["audit_ids"]

    # Idempotent replay does not apply twice
    replay = apply_action_plan(ctx, plan["plan_id"], ["P2"], if_match=applied["revision"], idempotency_key="apply-subset-1")
    assert replay["_replayed"] is True

    # Wrong If-Match -> 412 AppError
    with pytest.raises(AppError) as exc:
        apply_action_plan(ctx, plan["plan_id"], ["P1"], if_match=rev0, idempotency_key="apply-other-1")
    assert exc.value.http_status == 412

    # Undo restores owner to 张三 for applied item and appends new audits
    audits_before = _full_db_snapshot(ctx.db_path)["audit_log"][1]
    old_ids = {r[0] for r in audits_before}
    undone = undo_action_apply(ctx, apply_batch_id=applied["data"]["apply_batch_id"])
    assert undone["undone_count"] == 1
    with engine.connection(ctx.db_path, readonly=True) as conn:
        o2_after = conn.execute("SELECT owner FROM records WHERE id = ?", (ids[1],)).fetchone()[0]
    audits_after = _full_db_snapshot(ctx.db_path)["audit_log"][1]
    assert o2_after == "张三"
    new_ids = {r[0] for r in audits_after}
    assert len(audits_after) > len(audits_before) and new_ids.issuperset(old_ids)

"""Unit tests for v09 weekly domain logic, chart layout and CSP-safe HTML rendering."""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import date

import pytest

from app.modules.reports.application.facts import build_facts
from app.modules.reports.application.render import CSP_HEADER, WEEKLY_SCRIPT, render_report_html
from app.modules.reports.domain.facts import compute_scope_hash
from app.modules.reports.domain.weekly import (
    STAGE_COLORS,
    STAGES,
    build_weekly,
    chart,
    choose,
    week_start,
)


def _view() -> dict:
    modules = [{"id": 1, "name": "支付模块", "order_no": 1}, {"id": 2, "name": "订单模块", "order_no": 2}]
    stages = [
        {"id": 11, "module_id": 1, "seq": 1, "stage_key": "dev", "name": "开发", "status": "done",
         "plan_start": "2026-12-01", "plan_end": "2026-12-15", "actual_end": "2026-12-14", "is_estimated": 0},
        {"id": 12, "module_id": 1, "seq": 2, "stage_key": "st", "name": "测试", "status": "in_progress",
         "plan_start": "2026-12-16", "plan_end": "2026-12-25", "is_estimated": 1},
        {"id": 13, "module_id": 1, "seq": 3, "stage_key": "uat", "name": "验收", "status": "not_started",
         "plan_start": None, "plan_end": "2026-12-30", "is_estimated": 0},
    ]
    records = [
        {"id": 101, "kind": "task", "title": "上周完成任务", "status": "done", "module_id": 1, "stage_id": 11,
         "due_date": "2026-12-10", "actual_date": "2026-12-16", "result": "已上线", "order_no": 1},
        {"id": 102, "kind": "task", "title": "本周任务A", "status": "todo", "module_id": 1,
         "due_date": "2026-12-22", "plan_start": "2026-12-21", "order_no": 2},
        {"id": 103, "kind": "task", "title": "本周任务B", "status": "todo", "module_id": 1,
         "due_date": "2026-12-23", "plan_start": "2026-12-21", "order_no": 3},
        {"id": 104, "kind": "task", "title": "本周任务C", "status": "doing", "module_id": 1,
         "due_date": "2026-12-24", "plan_start": "2026-12-21", "order_no": 4},
        {"id": 105, "kind": "task", "title": "本周任务D", "status": "todo", "module_id": 1,
         "due_date": "2026-12-25", "plan_start": "2026-12-21", "order_no": 5},
        {"id": 106, "kind": "task", "title": "上周逾期任务", "status": "doing", "module_id": 2,
         "due_date": "2026-12-10", "progress": [{"date": "2026-12-20", "body": "已联调 80%", "created_seq": 1}], "order_no": 6},
        {"id": 107, "kind": "task", "title": "下周任务", "status": "todo", "module_id": 2,
         "due_date": "2026-12-29", "plan_start": "2026-12-28", "order_no": 7},
        {"id": 201, "kind": "risk", "title": "开放风险1", "status": "open", "module_id": 1,
         "due": "2026-12-23", "desc": "风险描述A", "action": "措施A", "owner": "张三"},
        {"id": 202, "kind": "risk", "title": "开放风险2", "status": "open", "module_id": 1,
         "due": "2026-12-30", "desc": "风险描述B", "action": "措施B", "owner": "李四"},
        {"id": 203, "kind": "risk", "title": "已解决风险", "status": "resolved", "module_id": 2,
         "resolved_at": "2026-12-18", "due": "2026-12-20", "desc": "已解决描述", "note": "已闭环结论", "owner": "王五"},
        {"id": 301, "kind": "agenda", "title": "待决策事项", "status": "open", "type": "decide",
         "due_date": "2026-12-24", "detail": "需拍板方案", "module_id": 2},
    ]
    links = [{"from": "task:102", "to": "task:106", "type": "depends"}]
    return {
        "project_name": "测试项目",
        "modules": modules,
        "stages": stages,
        "records": records,
        "links": links,
    }


def _built():
    return build_weekly(_view(), "2026-12-24", "2026-12-22")


def test_week_monday_grouping_and_marker():
    w = _built()
    assert w["week_start"] == "2026-12-21"
    assert week_start(date(2026, 12, 21)) == date(2026, 12, 21)
    assert week_start(date(2026, 12, 27)) == date(2026, 12, 21)
    assert w["weeks"] == [
        {"label": "上周", "start": "2026-12-14", "end": "2026-12-20"},
        {"label": "本周", "start": "2026-12-21", "end": "2026-12-27"},
        {"label": "下周", "start": "2026-12-28", "end": "2027-01-03"},
    ]
    assert w["marker_date"] == "2026-12-22"
    assert w["business_date"] == "2026-12-22"



def test_week_groups_use_actual_date_and_overdue_carry():
    # Small view with <=3 items per group so all expected candidates are selected.
    view = _view()
    view["records"] = [
        r for r in view["records"]
        if r["id"] in (101, 106, 107, 201, 203, 301)
    ]
    w = build_weekly(view, "2026-12-24", "2026-12-22")
    sel = {(c["kind"], c["id"]): c for c in w["selected"]}
    assert sel[("task", 101)]["group"] == 0  # actual_date 12-16 in last week
    assert sel[("task", 106)]["group"] == 1 and sel[("task", 106)]["overdue"] is True
    assert sel[("task", 107)]["group"] == 2
    assert sel[("agenda", 301)]["status"] == "decide" and sel[("agenda", 301)]["group"] == 1


def test_choose_limits_and_risk_mapping():
    # 5 tasks due this week -> at most 3 chosen for group 1; at most 1 open and 1 resolved risk.
    view = _view()
    view["records"] = [
        r for r in view["records"]
        if r["id"] in (102, 103, 104, 105, 107, 201, 202, 203)
    ]
    w = build_weekly(view, "2026-12-24", "2026-12-22")
    selected = w["selected"]
    for group in (0, 1, 2):
        work = [c for c in selected if c["group"] == group and c["kind"] != "risk"]
        assert len(work) <= 3
    resolved = [c for c in selected if c["group"] == "resolved"]
    opened = [c for c in selected if c["group"] == "open"]
    assert len(resolved) == 1 and len(opened) == 1
    assert opened[0]["id"] == 201
    assert resolved[0]["action"] == "已闭环结论" and resolved[0]["owner"] == "王五"
    with pytest.raises(ValueError):
        choose({"candidates": [{"ref": "T1"}]}, refs=["T1", "T1"])
    # Explicit dependency edge: task 107 depends on task 102 (non-done) -> 102 gets delivery_dependency.
    view2 = _view()
    view2["records"] = [
        {"id": 102, "kind": "task", "title": "前置任务", "status": "doing", "due_date": "2026-12-22"},
        {"id": 107, "kind": "task", "title": "后续任务", "status": "todo", "due_date": "2026-12-22"},
    ]
    view2["links"] = [{"from": "task:107", "to": "task:102", "type": "depends"}]
    w2 = build_weekly(view2, "2026-12-24", "2026-12-22")
    by_tid = {c["id"]: c for c in w2["selected"]}
    assert by_tid[102].get("delivery_dependency") is True


def test_gantt_bars_missing_and_fixed_colors():
    w = _built()
    row1 = w["modules"][0]
    assert len(row1["bars"]) == 14 and row1["missing"] == "UAT"
    ch = chart(w)
    r1 = ch["rows"][0]
    assert r1["bars"][0]["done"] is True and r1["bars"][1]["estimated"] is True
    assert all(b["color"] in {c for _, c in STAGES.values()} for r in ch["rows"] for b in r["bars"])
    assert ch["track"] == 1265 and 0 <= ch["marker"] <= 100
    assert all(0 <= b["left"] <= 100 and b["width"] >= 0 for r in ch["rows"] for b in r["bars"])


def test_render_csp_slots_escaping_and_fallback():
    w = _built()
    slots = [
        {"slot_key": "overview", "title": "总体概览", "narrative_md": "手改概览 <b>x</b>", "edited_by_user": 1},
        {"slot_key": "progress", "title": "模块进展", "narrative_md": "手改进展 <script>alert(1)</script>", "edited_by_user": 1},
        {"slot_key": "risks", "title": "风险与阻塞", "narrative_md": "RISKS_SLOT_TEXT"},
        {"slot_key": "next_plan", "title": "下周计划", "narrative_md": "NEXT_SLOT_TEXT"},
    ]
    html = render_report_html({"report_date": "2026-12-24", "revision": 2}, slots, {"weekly": w}).decode()
    assert html.count("<script>") == 1 and "<script src" not in html
    assert 'data-theme="cranberry"' in html
    assert "--theme-primary:#D31145" in html
    assert f'content="{CSP_HEADER}"' in html
    assert "script-src 'unsafe-inline'" not in html
    digest = base64.b64encode(hashlib.sha256(WEEKLY_SCRIPT.encode("utf-8")).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in CSP_HEADER
    assert "手改概览 &lt;b&gt;x&lt;/b&gt;" in html
    assert "手改进展 &lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "RISKS_SLOT_TEXT" not in html and "NEXT_SLOT_TEXT" not in html
    assert 'class="bar done"' in html and "estimated" in html and "UAT 待补排期" in html
    assert "<article class=\"risk open\">" in html and "风险描述A" in html and "措施A" in html and "张三" in html
    assert "处理结果" in html and "已闭环结论" in html

    long_text = "长句" + "排期点评内容" * 30
    multi_slots = [
        {**s, "narrative_md": "第一行摘要\n\n- 要点1\t要点2   要点3"} if s["slot_key"] == "overview"
        else {**s, "narrative_md": f"甘特点评首行\n- 模块A：排期\n  模块B：{long_text}"} if s["slot_key"] == "progress"
        else s
        for s in slots
    ]
    collapsed = render_report_html(
        {"report_date": "2026-12-24"}, multi_slots, {"weekly": w}
    ).decode()
    assert "第一行摘要 - 要点1 要点2 要点3" in collapsed
    expected_progress = "甘特点评首行 - 模块A：排期 模块B：" + long_text
    assert expected_progress in collapsed and long_text in collapsed

    fallback = render_report_html(
        {"report_date": "2026-12-24"},
        [{**s, "narrative_md": "  "} if s["slot_key"] in ("overview", "progress") else s for s in slots],
        {"weekly": w},
    ).decode()
    assert w["narrative"]["headline"] in fallback
    assert w["narrative"]["gantt_comment"] in fallback
    assert all(color in STAGE_COLORS or color == "#556578" for color in re.findall(r"--bar:(#[0-9A-Fa-f]{6})", html))


def test_build_facts_weekly_snapshot_and_scope_hash(db_path):
    from app.platform.db import engine

    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, project_id, name, order_no) VALUES (1, 1, 'M1', 1)")
        conn.execute(
            "INSERT INTO stages (id, module_id, seq, stage_key, name, status, plan_start, plan_end) "
            "VALUES (1, 1, 1, 'dev', '开发', 'in_progress', '2026-12-20', '2026-12-26')"
        )
        conn.execute(
            "INSERT INTO records (id, kind, title, status, due_date, owner) VALUES "
            "(1, 'task', '任务一', 'doing', '2026-12-24', '赵六')"
        )
        conn.execute("INSERT INTO task_details (record_id, detail) VALUES (1, '正在推进')")
        f1 = build_facts(conn, "2026-12-22", "2026-12-22")
        assert "weekly" in f1 and f1["weekly"]["week_start"] == "2026-12-21"
        h1 = compute_scope_hash(f1)
        f2 = build_facts(conn, "2026-12-22", "2026-12-22")
        assert compute_scope_hash(f2) == h1
        conn.execute("UPDATE task_details SET detail = '新进展' WHERE record_id = 1")
        conn.commit()
        assert compute_scope_hash(build_facts(conn, "2026-12-22", "2026-12-22")) != h1
    finally:
        conn.close()


def test_fast_selector_matches_bruteforce_and_json_roundtrip():
    import json
    import random

    from app.modules.reports.domain.weekly import _select_entry_group, _work_selection, priority

    rng = random.Random(42)
    statuses = ["todo", "doing", "done", "blocked", "not_started", "in_progress"]
    kinds = ["task", "stage", "agenda"]
    for trial in range(150):
        candidates = []
        for i in range(rng.randint(0, 120)):
            kind = rng.choice(kinds)
            state = rng.choice(statuses)
            dt_ord = rng.choice([0, 738800, 738801, 738810, 738820, 738850]) or 1
            dt = date.fromordinal(dt_ord)
            candidates.append({
                "ref": f"C{i:03d}", "kind": kind, "status": state,
                "title": ("里程碑评审" if rng.random() < 0.2 else f"常规事项{i}"),
                "date": dt.isoformat() if rng.random() > 0.1 else "",
                "group": rng.choice([0, 1, 2]), "overdue": rng.random() < 0.25,
                "review": "rev" if rng.random() < 0.1 else "",
                "milestone": True if rng.random() < 0.15 else False,
                "delivery_dependency": rng.random() < 0.1,
            })
        # Build flat entries via _full_dict_entry and compare against brute-force _work_selection.
        from app.modules.reports.domain.weekly import _full_dict_entry

        entries = [_full_dict_entry(c) for c in candidates]
        rec_by_ref = {c["ref"]: c for c in candidates}
        # Compare group-1 subset selection against brute-force reference:
        e1 = [e for e in entries if e[12] == 1]
        got1 = _select_entry_group(e1, rec_by_ref, {}, date(2026, 12, 22), date(2026, 12, 21), {})
        rec1 = sorted((c for c in candidates if c["group"] == 1), key=priority)
        want1 = _work_selection(rec1)
        assert [c["ref"] for c in got1] == [c["ref"] for c in want1]

    w = _built()
    run = {"report_date": "2026-12-24", "revision": 1}
    slots = [{"slot_key": k, "narrative_md": ""} for k in ("overview", "progress", "risks", "next_plan")]
    h1 = render_report_html(run, slots, {"weekly": w})
    roundtrip = json.loads(json.dumps({"weekly": w}, ensure_ascii=False))
    h2 = render_report_html(run, slots, roundtrip)
    assert h1 == h2

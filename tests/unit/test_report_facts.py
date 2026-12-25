"""Unit tests for report facts builder, perf target and grounded narrative."""

from __future__ import annotations

import json
import shutil
import statistics
import tempfile
import time
from pathlib import Path

import pytest

from app.modules.ai.errors import AiDisabledError
from app.modules.reports.application.facts import build_facts
from app.modules.reports.application.narrative import generate_narratives
from app.modules.reports.domain.facts import (
    SLOT_DEFINITIONS,
    build_slot_skeleton,
    compute_scope_hash,
    find_ungrounded_numbers,
)
from app.platform.db import engine
from app.platform.db.migrate import migrate


def test_facts_builder_metrics_and_scope_hash(db_path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, project_id, name, order_no) VALUES (1, 1, '订单模块', 1)")
        conn.execute("INSERT INTO modules (id, project_id, name, order_no) VALUES (2, 1, '库存模块', 2)")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name, status, progress) VALUES "
            "(1, 1, 'dev', '开发', 'done', 100), (2, 1, 'st', '测试', 'blocked', 50), "
            "(3, 2, 'product', '设计', 'in_progress', 40)"
        )
        conn.execute(
            "INSERT INTO records (id, kind, title, status, due_date) VALUES "
            "(1, 'task', '修复结算', 'doing', '2026-12-01'), "
            "(2, 'risk', '接口联调延期', 'open', '2026-12-30'), "
            "(3, 'task', '已完成项', 'done', '2026-12-01')"
        )
        f1 = build_facts(conn, "2026-12-22", "2026-12-22")
        m = {x["fact_id"]: x["value"] for x in f1["metrics"]}
        assert m["F-MODULE-COUNT"] == 2
        assert m["F-STAGE-COUNT"] == 3
        assert m["F-STAGE-DONE"] == 1
        assert m["F-STAGE-BLOCKED"] == 1
        assert m["F-TASK-TOTAL"] == 2
        assert m["F-TASK-DONE"] == 1
        assert m["F-RISK-OPEN"] == 1
        assert m["F-OVERDUE-COUNT"] == 1
        assert len(f1["modules"]) == 2

        for slot_key, _ in SLOT_DEFINITIONS:
            text = build_slot_skeleton(slot_key, f1)
            assert find_ungrounded_numbers(text, f1) == []

        h1 = compute_scope_hash(f1)
        f2 = build_facts(conn, "2026-12-22", "2026-12-22")
        assert compute_scope_hash(f2) == h1
        conn.execute("INSERT INTO modules (id, project_id, name, order_no) VALUES (3, 1, '新模块', 3)")
        assert compute_scope_hash(build_facts(conn, "2026-12-22", "2026-12-22")) != h1
    finally:
        conn.close()


def test_facts_perf_1500_modules_10500_stages_native():
    native_dir = Path(tempfile.mkdtemp(prefix="tm2-m4-native-", dir="/tmp"))
    try:
        db = native_dir / "db" / "board.sqlite3"
        migrate(db)
        conn = engine.connect(db)
        try:
            conn.execute("BEGIN")
            conn.executemany(
                "INSERT INTO modules (id, project_id, name, order_no) VALUES (?, 1, ?, ?)",
                [(i, f"业务模块{i}", i) for i in range(1, 1501)],
            )
            keys = ["product", "ui", "fs", "dev", "st", "uat", "deploy"]
            rows = []
            for i in range(1500):
                for k, sk in enumerate(keys):
                    sid = i * 7 + k + 1
                    status = "done" if k < 2 else ("blocked" if k == 3 and i % 50 == 0 else "in_progress")
                    rows.append((sid, i + 1, k + 1, sk, f"{sk}阶段{k}", status, min(100.0, 14.0 * k), "2026-12-01", "2026-12-28"))
            conn.executemany(
                "INSERT INTO stages (id, module_id, seq, stage_key, name, status, progress, plan_start, plan_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.execute("COMMIT")
            conn.commit()

            samples = []
            facts = None
            for _ in range(9):
                t0 = time.perf_counter()
                facts = build_facts(conn, "2026-12-22", "2026-12-22")
                samples.append(round((time.perf_counter() - t0) * 1000, 3))
            assert facts is not None
            assert len(facts["modules"]) == 1500
            assert facts["metrics"][1]["value"] == 10500
            median_ms = statistics.median(samples)
            report = {
                "case": "report_facts_build",
                "module_count": 1500,
                "stage_count": 10500,
                "filesystem": "native (/tmp)",
                "target_ms": 100,
                "samples_ms": samples,
                "min_ms": min(samples),
                "median_ms": median_ms,
                "max_ms": max(samples),
                "passed": median_ms <= 100.0,
            }
            out_path = Path(__file__).resolve().parents[2] / ".artifacts" / "perf" / "report_facts.json"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            assert median_ms <= 100.0, f"median {median_ms:.2f}ms exceeded 100ms target"
        finally:
            conn.close()
    finally:
        shutil.rmtree(native_dir, ignore_errors=True)


def _slots():
    return [
        {"slot_key": k, "title": t, "facts": {"metric": 5}, "fact_ids": ["F1"], "edited_by_user": 0}
        for k, t in SLOT_DEFINITIONS
    ]


def test_narrative_local_template_passed():
    facts = {"report_date": "2026-12-22", "business_date": "2026-12-22", "metrics": [], "modules": []}
    res = generate_narratives(facts, _slots(), None)
    assert res["quality_review"] == "passed"
    assert res["model"] == ""
    assert len(res["slots"]) == 4
    assert all("narrative_md" in s and s["narrative_md"] for s in res["slots"])


def test_narrative_slot_output_instructions():
    from app.modules.reports.application.narrative import (
        SLOT_OUTPUT_INSTRUCTIONS,
        SYSTEM_PROMPT,
    )

    seen: list[tuple[str, dict]] = []

    def llm(system, payload, schema):
        seen.append((system, payload))
        return {
            "slots": [
                {"slot_key": s["slot_key"], "narrative_md": f"{s['slot_key']} 一句总结"}
                for s in payload["slots"]
            ]
        }

    res = generate_narratives({"metrics": []}, _slots(), llm)
    assert res["quality_review"] == "passed"
    system, payload = seen[0]
    assert "output_instruction" in system and "不得新增或修改任何数字" in system
    by_key = {s["slot_key"]: s for s in payload["slots"]}
    assert set(by_key) == {"overview", "progress", "risks", "next_plan"}
    for s in payload["slots"]:
        assert s["output_instruction"] == SLOT_OUTPUT_INSTRUCTIONS[s["slot_key"]]
    ov = by_key["overview"]["output_instruction"]
    assert "一句中文周报摘要标题" in ov and "80个汉字" in ov and "不用Markdown/列表" in ov and "不罗列全部KPI" in ov
    pr = by_key["progress"]["output_instruction"]
    assert "一句甘特图下方排期点评" in pr and "80个汉字" in pr and "不逐模块罗列" in pr
    assert "原有" in by_key["risks"]["output_instruction"] and "原有" in by_key["next_plan"]["output_instruction"]


def test_narrative_ungrounded_retry_then_pass():
    facts = {"metrics": [{"fact_id": "F-CNT", "value": 5}]}
    calls = []

    def llm(system, payload, schema):
        calls.append((system, payload, schema))
        val = 999 if len(calls) == 1 else 5
        return {"slots": [{"slot_key": s["slot_key"], "narrative_md": f"本期完成 {val} 项任务"} for s in payload["slots"]]}

    res = generate_narratives(facts, _slots(), llm)
    assert len(calls) == 2
    assert res["quality_review"] == "passed"
    assert res["ungrounded_numbers"] == []
    assert all("5" in s["narrative_md"] for s in res["slots"])
    assert "correction_feedback" in calls[1][1]


def test_narrative_ungrounded_after_retry_falls_back_review_required():
    facts = {"metrics": [{"fact_id": "F-CNT", "value": 5}], "modules": []}
    calls = []

    def llm(system, payload, schema):
        calls.append(1)
        return {"slots": [{"slot_key": s["slot_key"], "narrative_md": "幻觉数字 98765 项"} for s in payload["slots"]]}

    res = generate_narratives(facts, _slots(), llm)
    assert len(calls) == 2, "must retry exactly once"
    assert res["quality_review"] == "review_required"
    assert "98765" in res["ungrounded_numbers"]
    for s in res["slots"]:
        assert find_ungrounded_numbers(s["narrative_md"], facts) == []


def test_narrative_never_overwrites_user_edited_slots():
    facts = {"metrics": [{"fact_id": "F-CNT", "value": 5}]}
    slots = [
        {"slot_key": "overview", "title": "总体概览", "edited_by_user": 1, "narrative_md": "用户手改的定稿句"},
        {"slot_key": "progress", "title": "模块进展", "edited_by_user": 0},
    ]

    def llm(system, payload, schema):
        assert all(s["slot_key"] != "overview" for s in payload["slots"])
        return {"slots": [{"slot_key": s["slot_key"], "narrative_md": "进展良好，共 5 项"} for s in payload["slots"]]}

    res = generate_narratives(facts, slots, llm)
    overview = next(s for s in res["slots"] if s["slot_key"] == "overview")
    assert overview["narrative_md"] == "用户手改的定稿句"
    assert overview["preserved_user_edit"] is True


def test_narrative_llm_exception_falls_back():
    def llm(*a):
        raise RuntimeError("boom")

    facts = {"metrics": []}
    res = generate_narratives(facts, _slots(), llm)
    assert res["quality_review"] == "review_required"
    assert len(res["slots"]) == 4


def test_narrative_ai_disabled_error_propagates_without_retry():
    calls = []

    def llm(*a):
        calls.append(1)
        raise AiDisabledError("未配置模型 API Key")

    facts = {"metrics": []}
    with pytest.raises(AiDisabledError, match="未配置模型 API Key") as exc_info:
        generate_narratives(facts, _slots(), llm)
    assert exc_info.value.code == "ai_not_configured"
    assert exc_info.value.status_code == 409
    assert len(calls) == 1


def test_narrative_ai_disabled_error_on_retry_propagates():
    calls = []

    def llm(*a):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient")
        raise AiDisabledError("AI 功能已在设置中被停用")

    facts = {"metrics": []}
    with pytest.raises(AiDisabledError, match="AI 功能已在设置中被停用"):
        generate_narratives(facts, _slots(), llm)
    assert len(calls) == 2

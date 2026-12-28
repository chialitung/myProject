import sqlite3

import pytest

from app.modules.ai.material_events import _candidate, event_action, target_for
from app.modules.ai.pipeline.material import prepare_candidate_for_apply
from app.modules.ai.prompts.material_events import enabled


def test_route_preserves_other_pipelines():
    text = "工作项 #98「压测」补充进展"
    assert enabled(text)
    for options in (dict(extraction_mode="high_recall"), dict(pipeline_version="layered"),
                    dict(prompt_version="v4"), dict(do_infer_risk=True)):
        assert not enabled(text, **options)
    assert not enabled(text * 500)
    assert not enabled("下周安排一次沟通")


@pytest.mark.parametrize("quote, status, expected", [
    ("接口改为进行中。不是 #99", "doing", ("status", "doing")),
    ("接口状态改成已完成。", "done", ("status", "done")),
    ("接口由开放改为已解决。", "resolved", ("status", "resolved")),
    ("接口已定位，不能标完成。", "", ("progress", "")),
    ("接口状态仍是进行中。", "doing", ("progress", "doing")),
])
def test_contradictory_progress(quote, status, expected):
    assert event_action("progress", status, quote, "接口") == expected


def test_targets_are_scoped_and_ambiguous_matches_require_review():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE records(id, title, kind, module_id)")
        conn.execute("INSERT INTO records VALUES(9,'接口','task',1),(90,'接口','task',2)")
        assert target_for(conn, "task", "", "接口", "接口改为进行中", None) is None
        assert target_for(conn, "task", "", "接口", "接口改为进行中", 1) == 9
        for quote in ("#90 接口", "不是 #9 接口", "#9「联调」但接口未开始"):
            assert target_for(conn, "task", "9", "接口", quote, 1) is None
        assert target_for(conn, "risk", "9", "接口", "#9 接口", 1) is None


def test_agenda_closure_keeps_conclusion_without_creation_defaults():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE records(id INTEGER, title, kind, module_id)")
        conn.execute("INSERT INTO records VALUES(8,'方案审定','agenda',4)")
        text = "事项 #8「方案审定」改为已完成，选方案乙。"
        item = dict(kind="agenda", title="方案审定", action="progress", status="done",
                    target="8", date="2026-12-18", body="选方案乙")
        cand = _candidate(conn, item, text, text, ["agenda"], {}, 4, None)
        _, data = prepare_candidate_for_apply(cand)
        assert data == dict(kind="agenda", target_id=8, status="done", done_date="2026-12-18",
                            conclusion="选方案乙")


def test_existing_requirement_endpoint_requires_exact_affirmative_evidence():
    from app.modules.ai.material_events import requirement_endpoint

    whitelist = {"requirement_ids": {"Q2", "Q3"}}
    for ref in ("Q2", "requirement:Q2"):
        assert requirement_endpoint(ref, "实现 Q2", whitelist) == "requirement:Q2"
        assert requirement_endpoint(ref, "实现 Q20", whitelist) is None
    assert requirement_endpoint("Q3", "实现 Q2，不关联 Q3", whitelist) is None
    assert requirement_endpoint("Q4", "实现 Q4", whitelist) is None

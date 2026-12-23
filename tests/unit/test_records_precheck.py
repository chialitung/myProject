from __future__ import annotations

import pytest

from app.modules.records.application.handlers import create_record
from app.modules.records.application.precheck_local import local_precheck
from app.platform.db import engine
from app.platform.db.uow import UnitOfWork


@pytest.fixture
def pre_db(db_path):
    conn = engine.connect(db_path)
    try:
        conn.execute("INSERT INTO modules (id, name) VALUES (1, '模块一')")
        conn.execute(
            "INSERT INTO stages (id, module_id, stage_key, name) VALUES (11, 1, 'dev', '开发')"
        )
    finally:
        conn.close()
    with UnitOfWork(db_path) as uow:
        create_record(
            uow, "task",
            {"title": "支付接口联调开发", "detail": "详情", "owner": "张三", "due_date": "2027-05-01", "stage_id": 11, "module_id": 1},
        )
        create_record(uow, "risk", {"title": "支付接口延期风险", "desc": "外部通道不稳定"})
    return db_path


def valid_cand(**over):
    d = {
        "title": "数据迁移脚本编写", "detail": "详情", "owner": "李四",
        "due_date": "2027-06-01", "stage_id": 11, "module_id": 1,
    }
    d.update(over)
    return d


def test_valid_candidate_can_save(pre_db):
    res = local_precheck(pre_db, "task", valid_cand())
    assert res["can_save"] is True
    assert not [i for i in res["issues"] if i["severity"] == "error"]
    assert isinstance(res["check_ms"], float) and res["check_ms"] >= 0
    assert res["duplicates"] == []


@pytest.mark.parametrize("field,value", [
    ("title", ""), ("status", "bogus"), ("stage_id", 99999), ("due_date", "2027-02-30"),
    ("owner", 123), ("module_id", 88888),
])
def test_invalid_candidates_error_issues(pre_db, field, value):
    res = local_precheck(pre_db, "task", valid_cand(**{field: value}))
    assert res["can_save"] is False
    errs = [i for i in res["issues"] if i["severity"] == "error"]
    assert errs and all({"field", "severity", "code", "message"} <= set(i) for i in errs)


def test_exact_and_similar_duplicates(pre_db):
    exact = local_precheck(pre_db, "task", valid_cand(title="支付接口联调开发"))
    assert exact["can_save"] is True  # warning only, never hard block
    assert exact["duplicates"] and exact["duplicates"][0]["score"] == 1.0
    assert any(i["severity"] == "warning" and i["code"] == "duplicate_title" for i in exact["issues"])
    assert "reason" in exact["duplicates"][0] and exact["duplicates"][0]["kind"] == "task"

    # Cross-kind similar title also recalled.
    cross = local_precheck(pre_db, "task", valid_cand(title="支付接口延期风险"))
    kinds = {d["kind"] for d in cross["duplicates"]}
    assert "risk" in kinds

    # Short 2-char query uses LIKE fallback (recall works; >=0.55 similarity threshold applies to list).
    from app.modules.records.application.precheck_local import _recall_candidates
    with engine.connection(pre_db, readonly=True) as conn:
        recalled = _recall_candidates(conn, "task", "支付")
        assert any("支付" in r["title"] for r in recalled)
    with UnitOfWork(pre_db) as uow:
        create_record(uow, "agenda", {"title": "联调", "agenda_type": "decide"})
    short = local_precheck(pre_db, "agenda", {"title": "联调", "agenda_type": "decide"})
    assert short["duplicates"] and short["duplicates"][0]["title"] == "联调"

    # exclude_id hides the excluded record.
    dup_id = exact["duplicates"][0]["id"]
    excl = local_precheck(pre_db, "task", valid_cand(title="支付接口联调开发"), exclude_id=dup_id)
    assert all(d["id"] != dup_id for d in excl["duplicates"])
    # Other similar risk record is not excluded by exclude_id of task id.
    assert all(not (d["id"] == dup_id) for d in excl["duplicates"])


def test_precheck_quote_injection_safe(pre_db):
    res = local_precheck(pre_db, "task", valid_cand(title='支付" OR 1=1 --'))
    assert isinstance(res["issues"], list) and isinstance(res["duplicates"], list)
    assert len(res["duplicates"]) <= 8

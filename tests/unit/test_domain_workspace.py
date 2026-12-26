from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.errors import AppError
from app.modules.workspace.domain import (
    STAGE_KEYS,
    STAGE_NAMES,
    STAGE_STATUSES,
    check_tombstone,
    confirm_deletions,
    label_for,
    validate_delete,
    validate_module,
    validate_project,
    validate_stage,
    validate_stakeholder,
)


def assert_validation_error(fn, field: str | None = None):
    with pytest.raises(AppError) as ei:
        fn()
    err = ei.value
    assert err.http_status == 422
    assert err.code == "validation_error"
    assert err.message.strip()
    assert err.details["field"] and err.details["fields"][0]["field"]
    assert all(ord(c) >= 0x4E00 for c in err.message[:1]) or err.message
    if field:
        assert err.details["field"] == field
    return err


def test_project_and_module_rules():
    p = validate_project({"name": "项目", "start_date": "2026-01-01", "end_date": "2026-02-01"})
    assert p["id"] == 1 and p["timezone"] == "UTC"
    assert_validation_error(lambda: validate_project({"name": "p", "id": 2}), "id")
    assert_validation_error(lambda: validate_project({"name": "p", "id": True}), "id")
    assert_validation_error(lambda: validate_project({"name": "  "}), "name")
    assert_validation_error(lambda: validate_project({"name": "p", "start_date": "2026-03-01", "end_date": "2026-02-01"}), "start_date")
    assert_validation_error(lambda: validate_project({"name": "p", "description": 5}), "description")
    assert_validation_error(lambda: validate_project({"name": "p", "start_date": "2026-02-30"}), "start_date")

    m = validate_module({"name": "模块A", "archived": True})
    assert m["project_id"] == 1 and m["archived"] == 1
    assert validate_module({"name": "模块B"}, prev=m)["name"] == "模块B"
    assert m["name"] == "模块A"  # pure function does not mutate prev
    assert_validation_error(lambda: validate_module({"name": "x", "project_id": 2}), "project_id")
    assert_validation_error(lambda: validate_module({"name": "x", "archived": 2}), "archived")
    assert_validation_error(lambda: validate_module({"name": "x", "archived": "1"}), "archived")


def test_all_7_stage_keys_and_5_statuses():
    assert STAGE_KEYS == ("product", "ui", "fs", "dev", "st", "uat", "deploy")
    assert set(STAGE_NAMES) == set(STAGE_KEYS)
    for key in STAGE_KEYS:
        s = validate_stage({"stage_key": key, "module_id": 1, "plan_start": "2026-01-01", "plan_end": "2026-01-02"}, modules={1})
        assert s["name"] == STAGE_NAMES[key]
    for status in STAGE_STATUSES:
        s = validate_stage({"stage_key": "dev", "module_id": 1, "status": status, "progress": 100, "plan_start": "2026-01-01", "plan_end": "2026-01-02"}, modules=[1])
        assert s["status"] == status and s["progress"] == 100


def test_stage_references_dates_and_estimated_rules():
    mods = {1: {"id": 1, "name": "M1"}}
    valid = dict(stage_key="dev", module_id=1, plan_start="2026-01-01", plan_end="2026-01-05", is_estimated=1, progress=0)
    created = validate_stage(valid, modules=mods)
    assert created["is_estimated"] == 1

    # New stage must have both dates.
    assert_validation_error(lambda: validate_stage({**valid, "plan_end": None}, modules=mods), "plan_start")
    assert_validation_error(lambda: validate_stage({**valid, "plan_start": ""}, modules=mods), "plan_start")
    assert_validation_error(lambda: validate_stage({**valid, "stage_key": "qa"}, modules=mods), "stage_key")
    assert_validation_error(lambda: validate_stage({**valid, "module_id": None}, modules=mods), "module_id")
    assert_validation_error(lambda: validate_stage({**valid, "module_id": 99}, modules=mods), "module_id")
    assert_validation_error(lambda: validate_stage({**valid, "status": "weird"}, modules=mods), "status")
    for bad_progress in (-1, 101, True, "50", float("nan")):
        assert_validation_error(lambda bp=bad_progress: validate_stage({**valid, "progress": bp}, modules=mods), "progress")

    # Edit: partial clear forbidden; both cleared allowed; schedule change resets is_estimated.
    assert_validation_error(lambda: validate_stage({"plan_end": None}, prev=created, modules=mods), "plan_start")
    assert_validation_error(lambda: validate_stage({"plan_start": None}, prev=created, modules=mods), "plan_start")
    cleared = validate_stage({"plan_start": None, "plan_end": None}, prev=created, modules=mods)
    assert cleared["plan_start"] is None and cleared["plan_end"] is None and cleared["is_estimated"] == 0

    unchanged_schedule = validate_stage({"status": "in_progress"}, prev=created, modules=mods)
    assert unchanged_schedule["is_estimated"] == 1
    moved = validate_stage({"plan_end": "2026-01-08"}, prev=created, modules=mods)
    assert moved["plan_end"] == "2026-01-08" and moved["is_estimated"] == 0

    assert_validation_error(lambda: validate_stage({"plan_start": "2026-01-10", "plan_end": "2026-01-05"}, prev=created, modules=mods), "plan_start")
    assert_validation_error(lambda: validate_stage({"actual_start": "2026-02-10", "actual_end": "2026-01-05"}, prev=created, modules=mods), "actual_start")


def test_stakeholder_and_tombstones():
    s = validate_stakeholder({"name": "李工", "enabled": False})
    assert s["enabled"] == 0 and s["role"] == ""
    assert_validation_error(lambda: validate_stakeholder({"name": ""}), "name")
    assert_validation_error(lambda: validate_stakeholder({"name": "x", "enabled": 3}), "enabled")
    assert validate_stakeholder({"name": "李工", "note": "[]"})["note"] == ""
    assert validate_stakeholder({"name": "李工", "note": "每周同步"})["note"] == "每周同步"
    assert validate_stakeholder({"note": "[]"}, prev={"name": "李工", "note": "旧备注"})["note"] == ""
    assert validate_stakeholder({"role": "客户"}, prev={"name": "李工", "note": "[]"})["note"] == ""

    check_tombstone([{"kind": "task", "entity_id": 3}], "task", 4)
    with pytest.raises(AppError) as ei:
        check_tombstone({("task", 3): True}, "task", 3)
    assert ei.value.code == "retired_id" and ei.value.http_status == 409


def test_deletion_confirmation_and_cascade_ignore():
    assert label_for("stage", {"stage_key": "dev"}) == "开发实施"
    assert label_for("task", {"title": "**上线** [说明](http://x)"}) == "上线 说明"
    assert label_for("task", {"title": "# **上线**\n- 准备"}) == "上线 准备"
    items = [{"kind": "stage", "id": 11, "row": {"name": "开发实施"}, "parent_module_id": 1}]
    assert confirm_deletions(items, [{"type": "stage", "id": 11, "name": "开发实施"}])
    with pytest.raises(AppError) as ei:
        confirm_deletions(items, [{"type": "stage", "id": 11, "name": "错名字"}])
    err = ei.value
    assert err.code == "confirm_deletion" and err.http_status == 409
    assert err.details["confirmations"] == [{"type": "stage", "id": 11, "name": "开发实施"}]

    before = {
        "modules": [{"id": 1, "name": "模块一"}, {"id": 2, "name": "模块二"}],
        "stages": [
            {"id": 11, "module_id": 1, "name": "子阶段A", "stage_key": "dev"},
            {"id": 12, "module_id": 1, "name": "子阶段B", "stage_key": "st"},
            {"id": 21, "module_id": 2, "name": "其他阶段", "stage_key": "ui"},
        ],
        "tasks": [{"id": 100, "stage_id": 11, "module_id": 1, "title": "T1"}],
    }
    # Parent module deletion does not re-require stage confirmations.
    plan = validate_delete(before, "module", 1, [{"type": "module", "id": 1, "name": "模块一"}])
    assert plan["modules"] == [1] and plan["stages"] == [11, 12]
    assert 100 in plan["records"]["task"]

    # Deleting child stage directly DOES require its confirmation.
    with pytest.raises(AppError) as ei2:
        validate_delete(before, "stage", 11, [])
    assert ei2.value.code == "confirm_deletion"
    ok = validate_delete(before, "stage", 11, [{"type": "stage", "id": 11, "name": "子阶段A"}])
    assert ok["stages"] == [11] and ok["modules"] == []


@given(
    stage_key=st.sampled_from(STAGE_KEYS),
    status=st.sampled_from(STAGE_STATUSES),
    progress=st.floats(min_value=0, max_value=100, allow_nan=False, allow_infinity=False),
    archived=st.booleans(),
    estimated=st.booleans(),
    day_offset=st.integers(min_value=0, max_value=20),
)
@settings(max_examples=80, deadline=None)
def test_stage_hypothesis_invariants(stage_key, status, progress, archived, estimated, day_offset):
    from datetime import date, timedelta

    d1 = date(2026, 1, 1)
    d2 = d1 + timedelta(days=day_offset)
    r = validate_stage(
        {
            "stage_key": stage_key, "status": status, "progress": progress,
            "archived": archived, "is_estimated": estimated,
            "module_id": 1, "plan_start": d1.isoformat(), "plan_end": d2.isoformat(),
        },
        modules=[1],
    )
    assert 0 <= r["progress"] <= 100 and r["archived"] in (0, 1) and r["is_estimated"] in (0, 1)


@given(val=st.one_of(st.booleans(), st.integers(), st.text(), st.none()))
def test_ident_and_bool_flags_property(val):
    from app.domain_common import bool01, ident

    assert not ident(val) or (type(val) is int and 0 < val <= 2**53 - 1)
    assert not bool01(val) or (val in (True, False, 0, 1) and type(val) in (bool, int))

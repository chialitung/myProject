from __future__ import annotations

import pytest

from app.errors import AppError
from app.modules.requirements.domain import (
    FIELDS,
    STATUSES,
    TYPES,
    valid_id,
    validate_item,
    validate_pool,
)


def base_item(**overrides) -> dict:
    item = {
        "id": "REQ_01-a",
        "title": "支持批量导出",
        "requester": "张三",
        "proposed_at": "2026-12-01",
        "description": "用户需要一键导出全部数据",
        "status": "review",
        "version": "",
        "reason": "",
        "module_id": 1,
        "progress": [{"id": "initial", "date": "2026-12-01", "body": "用户需要一键导出全部数据"}],
    }
    item.update(overrides)
    return item


def test_constants_and_valid_id():
    assert FIELDS == {
        "id", "title", "requester", "proposed_at", "description",
        "status", "version", "reason", "module_id", "progress",
    }
    assert STATUSES == ("review", "scheduled", "deferred", "discarded")
    assert TYPES == ("contains", "depends", "evolves", "replaces", "duplicate")
    assert valid_id("A_b-1") and valid_id("x" * 64)
    for bad in ("", "x" * 65, "有中文", "a b", "a/b", None, 123, True):
        assert not valid_id(bad)


def test_validate_item_create_generates_initial_and_normalizes_date():
    item = base_item(proposed_at="2026-12-05T14:30:00+08:00")
    del item["progress"]
    r = validate_item(item, create=True, module_ids={1, 2})
    assert set(r.keys()) == FIELDS
    assert r["proposed_at"] == "2026-12-05"
    assert r["progress"] == [
        {"id": "initial", "date": "2026-12-05", "body": item["description"]}
    ]


def test_create_with_client_progress_rejected_422():
    with pytest.raises(AppError) as ei:
        validate_item(base_item(), create=True, module_ids={1})
    assert ei.value.http_status == 422
    assert ei.value.code == "validation_error"
    assert "初版由系统创建" in ei.value.message
    # Empty progress list is treated as omitted.
    item = base_item(progress=[])
    r = validate_item(item, create=True, module_ids={1})
    assert r["progress"][0]["id"] == "initial"


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", "   "),
        ("requester", ""),
        ("description", None),
        ("proposed_at", "2026-02-30"),
        ("proposed_at", "2026/01/01"),
        ("module_id", True),
        ("module_id", 0),
        ("module_id", 99),
        ("status", "open"),
        ("version", "v1"),  # review forbids version
        ("reason", "no"),  # review forbids reason
    ],
)
def test_field_validation_errors(field, value):
    with pytest.raises(AppError) as ei:
        validate_item(base_item(**{field: value}), create=False, module_ids={1})
    assert ei.value.http_status == 422


def test_status_mutex_and_bad_ids():
    sched = validate_item(base_item(status="scheduled", version="v2.1"), create=False, module_ids={1})
    assert sched["version"] == "v2.1"
    with pytest.raises(AppError):
        validate_item(base_item(status="scheduled", version="  "), create=False, module_ids={1})
    disc = validate_item(base_item(status="discarded", reason="重复建设"), create=False, module_ids={1})
    assert disc["reason"] == "重复建设"
    with pytest.raises(AppError):
        validate_item(base_item(status="discarded"), create=False, module_ids={1})
    for bad_id in ("", "bad id", "中", "a" * 65):
        with pytest.raises(AppError):
            validate_item(base_item(id=bad_id), create=False, module_ids={1})
    with pytest.raises(AppError):
        validate_item(base_item(bogus=1), create=False, module_ids={1})


@pytest.mark.parametrize(
    "progress",
    [
        [],
        [{"id": "first", "date": "2026-12-01", "body": "x"}],  # first must be initial
        [
            {"id": "initial", "date": "2026-12-01", "body": "a"},
            {"id": "initial", "date": "2026-12-02", "body": "b"},
        ],
        [
            {"id": "initial", "date": "2026-12-01", "body": "a"},
            {"id": "p2", "date": "2026-13-01", "body": "b"},
        ],
        [
            {"id": "initial", "date": "2026-12-01", "body": "a"},
            {"id": "p2", "date": "2026-12-02", "body": "   "},
        ],
        [
            {"id": "initial", "date": "2026-12-01", "body": "a"},
            {"id": "bad id!", "date": "2026-12-02", "body": "b"},
        ],
    ],
)
def test_progress_rules(progress):
    with pytest.raises(AppError):
        validate_item(base_item(progress=progress), create=False, module_ids={1})


def pool_of(*ids: str) -> list[dict]:
    return [base_item(id=i) for i in ids]


def test_pool_links_self_unknown_duplicate_and_cross_type_allowed():
    items = pool_of("A", "B")
    with pytest.raises(AppError):
        validate_pool(items, [{"from": "A", "to": "A", "type": "depends"}], {1})
    with pytest.raises(AppError):
        validate_pool(items, [{"from": "A", "to": "C", "type": "depends"}], {1})
    with pytest.raises(AppError):
        validate_pool(items, [{"from": "A", "to": "B", "type": "bogus"}], {1})
    with pytest.raises(AppError):
        validate_pool(
            items,
            [{"from": "A", "to": "B", "type": "depends"}, {"from": "A", "to": "B", "type": "depends"}],
            {1},
        )
    # Same pair under different types is allowed; cross-type 2-cycle is not a single-type cycle.
    r = validate_pool(
        items,
        [{"from": "A", "to": "B", "type": "contains"}, {"from": "B", "to": "A", "type": "depends"}],
        {1},
    )
    assert len(r["links"]) == 2
    with pytest.raises(AppError):
        validate_pool(pool_of("A", "A"), [], {1})


@pytest.mark.parametrize("rel_type", TYPES)
def test_every_relation_type_forbids_cycles(rel_type):
    with pytest.raises(AppError) as ei:
        validate_pool(
            pool_of("A", "B"),
            [{"from": "A", "to": "B", "type": rel_type}, {"from": "B", "to": "A", "type": rel_type}],
            {1},
        )
    assert ei.value.http_status == 422
    with pytest.raises(AppError):
        validate_pool(
            pool_of("A", "B", "C"),
            [
                {"from": "A", "to": "B", "type": rel_type},
                {"from": "B", "to": "C", "type": rel_type},
                {"from": "C", "to": "A", "type": rel_type},
            ],
            {1},
        )
    r = validate_pool(
        pool_of("A", "B", "C"),
        [
            {"from": "A", "to": "B", "type": rel_type},
            {"from": "B", "to": "C", "type": rel_type},
        ],
        {1},
    )
    assert len(r["links"]) == 2

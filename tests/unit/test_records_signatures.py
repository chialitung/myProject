from __future__ import annotations

import inspect

from app.modules.records import queries
from app.modules.records.application import handlers, precheck_local


def _params(fn):
    sig = inspect.signature(fn)
    return [
        (p.name, "required" if p.default is inspect.Parameter.empty else p.default)
        for p in sig.parameters.values()
    ]


def test_frozen_handler_signatures_exact():
    assert _params(handlers.create_record) == [
        ("uow", "required"), ("kind", "required"), ("data", "required"), ("acknowledgements", None),
    ]
    assert _params(handlers.update_record) == [
        ("uow", "required"), ("kind", "required"), ("record_id", "required"), ("changes", "required"),
        ("progress_add", None), ("progress_update", None), ("acknowledgements", None),
    ]
    assert _params(handlers.delete_records) == [
        ("uow", "required"), ("targets", "required"), ("acknowledgements", None),
    ]
    assert _params(handlers.create_link) == [("uow", "required"), ("data", "required")]
    assert _params(handlers.delete_link) == [("uow", "required"), ("data", "required")]
    assert _params(handlers.reorder_records) == [
        ("uow", "required"), ("kind", "required"), ("ids", "required"), ("parent_id", None),
    ]
    assert _params(precheck_local.local_precheck) == [
        ("db_path", "required"), ("kind", "required"), ("candidate", "required"), ("exclude_id", None),
    ]


def test_frozen_query_signatures_exact():
    assert _params(queries.get_record_detail) == [
        ("conn", "required"), ("kind", "required"), ("record_id", "required"),
    ]
    assert _params(queries.query_records) == [("conn", "required"), ("params", "required")]
    assert _params(queries.record_stats) == [("conn", "required")]

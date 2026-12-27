from types import SimpleNamespace

import pytest

from app.modules.ai.material_claims import annotate, restore_bound, verified_claims


def test_comparator_is_not_rounded():
    quote = "the gcb level higher than seven"
    assert restore_bound("GCB 7级以上", quote) == "gcb level higher than seven"
    assert restore_bound("GCB 8级以上", quote) == "GCB 8级以上"
    assert restore_bound("GCB 7级以上", "not " + quote) == "GCB 7级以上"


@pytest.mark.parametrize("a,b,q", [(True, 3, "下周"), (-1, 1, "甲"), (1, 3, "明天"), (1, 4, "下周")])
def test_invalid_span_cannot_remain_primary(a, b, q):
    card = dict(
        candidate_id="a", title="计划", layer="primary", evidences=[dict(start=a, end=b, quote=q)]
    )
    assert annotate("甲下周", [card], []) == {"a"}
    assert card["layer"] == "isolated"


def test_offsets_are_unicode_and_relative_time_not_guessed():
    text = "甲下周五开会"
    card = dict(title="下周五开会", evidences=[dict(start=1, end=6, quote=text[1:])])
    chunk = SimpleNamespace(index=2, start_offset=1, text=text[1:])
    a = verified_claims(text, card, [chunk])
    assert a == verified_claims(text, card, [chunk])
    assert a[0]["times"] == [dict(raw="下周五", start=1, end=4, kind="relative")]
    assert a[0]["locations"] == [dict(chunk=2, start=0, end=5)]

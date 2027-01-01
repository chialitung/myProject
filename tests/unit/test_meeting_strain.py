from app.modules.meetings import strain


def _rows(n=8, speaker=1):
    return [dict(id=i, speaker=speaker if i % 4 else 0, text=f"第{i}段正常发言内容。") for i in range(1, n + 1)]


def _result(items, rejected=0, parts=1, tier="normal"):
    return dict(items=items, rejected=rejected, parts=parts, tier=tier)


def _claim(category="议题", text="讨论方案", refs=(1,), speaker=0, kind="明确表达"):
    return dict(category=category, speaker=speaker, kind=kind, text=text, refs=list(refs), reason="")


def test_clean_normal_result_does_not_trigger():
    rows = _rows(6)
    items = [_claim("议题", "讨论方案", [1]), _claim("行动项", "说话人1周五前提交报告", [2])]
    rows[1]["text"] = "我周五前提交报告。"
    out = strain.compute_strain(_result(items), rows)
    assert out["triggered"] is False
    assert out["reasons"] == []


def test_rejected_threshold_triggers_and_reports_reason():
    out = strain.compute_strain(_result([_claim()], rejected=2), _rows(5))
    assert out["triggered"] is True
    assert any("2 条" in r and "校验" in r for r in out["reasons"])
    assert strain.compute_strain(_result([_claim()], rejected=1), _rows(5))["triggered"] is False


def test_time_fallback_or_changed_deadline_triggers():
    rows = [dict(id=1, speaker=1, text="我周四前交报告。")]
    # validate() fallback fingerprint: verbatim joined source text
    fb = _claim("行动项", "我周四前交报告。", [1])
    assert strain.compute_strain(_result([fb]), rows)["signals"]["time_fallbacks"] == 1
    assert strain.compute_strain(_result([fb]), rows)["triggered"] is True
    # Hallucinated or paraphrased time token absent from source turns
    changed = _claim("行动项", "说话人1周五前交报告", [1])
    out = strain.compute_strain(_result([changed]), rows)
    assert out["signals"]["time_fallbacks"] == 1
    assert out["triggered"] is True


def test_two_soft_signal_groups_trigger_but_one_does_not():
    rows = [dict(id=i, speaker=(i % 3) + 1, text="方案改成B，预算取消了吗，价格延期调整。" * 2) for i in range(1, 41)]
    revision_only = strain.compute_strain(_result([_claim("议题", "方案", [1])]), rows)
    assert revision_only["signals"]["revision_markers"] >= strain.MIN_REVISION_MARKERS
    assert revision_only["triggered"] is False

    # Add cross-batch stitching (refs spanning distinct 2100-char batches)
    long_rows = []
    for i in range(1, 41):
        text = ("方案改成B，预算取消了吗，价格延期调整。" * 3) if i in (1, 39) else ("普通说明文字。" * 40)
        long_rows.append(dict(id=i, speaker=(i % 3) + 1, text=text))
    stitched_items = [
        _claim("决议", f"综合前后结论{i}", [1 + i, 38 + i]) for i in range(3)
    ]
    out = strain.compute_strain(_result(stitched_items), long_rows)
    assert out["signals"]["cross_batch_items"] == 3
    assert len(out["reasons"]) >= 2
    assert out["triggered"] is True

    # Ensure one soft group alone stays below trigger threshold
    solo_rows = [dict(id=i, speaker=1, text="普通说明文字。" * 40) for i in range(1, 41)]
    solo_rows[0]["text"] = "方案改成B。"
    solo_rows[-1]["text"] = "推迟到下周。"
    solo_stitched = [_claim("决议", f"结论{i}", [1, 40]) for i in range(3)]
    solo = strain.compute_strain(_result(solo_stitched), solo_rows)
    assert solo["signals"]["cross_batch_items"] == 3
    assert solo["signals"]["revision_markers"] < strain.MIN_REVISION_MARKERS
    assert solo["triggered"] is False


def test_advanced_tier_and_missing_result_never_trigger():
    items = [_claim() for _ in range(5)]
    assert strain.compute_strain(_result(items, rejected=9, tier="advanced"), _rows(8))["triggered"] is False
    assert strain.compute_strain(None, _rows(8))["triggered"] is False

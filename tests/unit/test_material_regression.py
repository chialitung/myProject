from evals.material_regression import inspect_gold, scores


def test_pressure_does_not_change_strict():
    ev = dict(start=0, end=6, quote="第一项第二项")
    c = dict(kind="task", evidences=[ev])
    gold = [
        dict(
            kind="task",
            id=str(i),
            start=i,
            end=i + 3,
            evidence_quote=ev["quote"][i : i + 3],
            title="确认",
        )
        for i in (0, 3)
    ]
    result = scores([c], gold)
    assert result["strict"]["recall"] == 0.5
    assert result["grouped"]["recall"] == 1
    assert len(result["pressure"]) == 1
    assert scores([c], [])["strict"]["f1"] is None
    assert scores([], gold)["grouped"]["recall"] == 0
    assert inspect_gold(ev["quote"], gold)[0]["flags"]

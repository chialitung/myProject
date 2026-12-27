import pytest

from evals.material_semantics import assess, fingerprint, main_cards


def fixture():
    report = dict(
        document="meeting",
        gold_sha256="digest",
        candidates=[
            dict(
                candidate_id=n,
                evidence_quote="批准人和执行人不同",
                layer="reference" if n == "4" else "primary",
            )
            for n in ("1", "2", "3", "4")
        ],
    )
    cases = dict(a="批准", b="执行", c="频率", d="例外", e="范围")
    audit = dict(
        document="meeting",
        gold_sha256="digest",
        fingerprint=fingerprint(main_cards(report)),
        judgments={
            key: dict(verdict=state, cards=ids, criterion=cases[key], reason="复核")
            for key, state, ids in [
                ("a", "covered", ["1"]),
                ("b", "covered", ["1", "2"]),
                ("c", "partial", ["3"]),
                ("d", "missing", []),
                ("e", "misread", ["2"]),
            ]
        },
    )
    return report, cases, audit


def test_business_checks_allow_many_to_many_without_partial_credit():
    result = assess(*fixture())
    assert result["coverage"] == 0.4
    assert result["supporting_cards"] == 2
    assert result["confirmed_duplicates"] is None
    assert result["misread"] == result["partial"] == result["missing"] == 1


@pytest.mark.parametrize(
    "bad", ["empty", "reference", "duplicate", "unknown", "criterion", "tamper", "cycle"]
)
def test_semantic_adjudication_rejects_invalid_evidence_and_stale_results(bad):
    report, cases, audit = fixture()
    event = audit["judgments"]["a"]
    if bad == "empty":
        event["cards"] = []
    elif bad == "reference":
        event["cards"] = ["4"]
    elif bad == "duplicate":
        event["cards"] = ["1", "1"]
    elif bad == "unknown":
        event["verdict"] = "other"
    elif bad == "criterion":
        cases["a"] = "不同"
    elif bad == "tamper":
        report["candidates"][0]["title"] = "变更"
    elif bad == "cycle":
        audit["duplicates"] = {"1": "2", "2": "1"}
    with pytest.raises(ValueError):
        assess(report, cases, audit)


def test_similarity_suggests_pairs_without_merging_opposite_rules():
    from evals.material_semantics import duplicate_candidates

    cards = [
        {"title": "主管本人无需再次确认"},
        {"title": "非主管本人需要再次确认"},
        {"title": "清单导出"},
    ]
    assert duplicate_candidates(cards) == [(1, 2)]
    assert len(cards) == 3

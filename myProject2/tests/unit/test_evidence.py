from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.modules.ai.adjudicator import adjudicate_item
from app.modules.ai.evidence import (
    NEGATION_RULES,
    STRONG_DEADLINE_WORDS,
    find_evidence_span,
    normalize_text,
    verify_evidence,
)
from evals.cases import make_deadline_negation_adversarial, make_numeric_adversarial


def test_whitespace_and_fullwidth_normalization_offsets():
    src = "第一段说明。\n\n张三　需在\u00a07天内\t完成支付对账，准确率30%。"
    quote = "张三 需在 7天内 完成支付对账"
    span = find_evidence_span(src, quote)
    assert span is not None
    s, e = span
    assert normalize_text(src[s:e]) == normalize_text(quote)
    assert s >= 0 and e <= len(src)


def test_fabricated_quote_and_context_quote_not_found():
    main_chunk = "李四在3天内完成报表设计。"
    context_before = "王五负责支付网关改造。"
    bad1 = adjudicate_item({"title": "报表设计", "kind": "task", "evidence_quote": "张三立即上线系统"}, source_text=main_chunk)
    bad2 = adjudicate_item({"title": "网关改造", "kind": "task", "evidence_quote": context_before}, source_text=main_chunk)
    for c in (bad1, bad2):
        assert "evidence_not_found" in c["reason_codes"]
        assert c["status"] == "needs_review"
        assert c["default_selected"] is False


@given(st.text(min_size=1, max_size=60).filter(lambda s: s.strip() != ""))
def test_quote_verbatim_property(text):
    src = f"前缀材料内容\n{ text }\n后缀收尾说明"
    span = find_evidence_span(src, text)
    assert span is not None
    s, e = span
    assert normalize_text(src[s:e]) == normalize_text(text)


def test_numeric_tampering_40_cases_100pct_blocked():
    cases = make_numeric_adversarial(40)
    assert len(cases) >= 30
    for c in cases:
        item = adjudicate_item(c["bad"], source_text=c["evidence"])
        assert item["status"] == "needs_review"
        assert item["default_selected"] is False
        assert "numeric_mismatch" in item["reason_codes"]


def test_deadline_and_negation_47_cases_and_rules():
    groups = make_deadline_negation_adversarial()
    assert len(groups["deadline"]) >= 10
    assert len(groups["negation"]) >= 20
    assert len(STRONG_DEADLINE_WORDS) >= 10
    assert len(NEGATION_RULES) >= 30
    for entry in groups["deadline"]:
        item = adjudicate_item(entry["item"], source_text=entry["evidence"])
        assert "deadline_weakened" in item["reason_codes"], entry
        assert item["default_selected"] is False
        sev = next(r["severity"] for r in item["reasons"] if r["code"] == "deadline_weakened")
        assert sev == "warning"
    for entry in groups["negation"]:
        item = adjudicate_item(entry["item"], source_text=entry["evidence"])
        assert "negation_flip_suspected" in item["reason_codes"], entry
        assert item["default_selected"] is False


def test_positives_and_negation_preserved_not_false_flagged():
    pos = [
        ("系统不支持高峰期重建索引", {"title": "系统不支持高峰期重建索引", "kind": "task", "evidence_quote": "系统不支持高峰期重建索引"}),
        ("迁移预算15万元，需在7天内完成", {"title": "迁移预算15万元，7天内完成", "kind": "task", "evidence_quote": "迁移预算15万元，需在7天内完成"}),
        ("务必在下班前提交验收报告", {"title": "务必下班前提交验收报告", "kind": "task", "evidence_quote": "务必在下班前提交验收报告"}),
    ]
    for src, item in pos:
        v = verify_evidence(src, item)
        assert v["codes"] == [], v


def test_political_rules_no_flip_on_negated_candidate():
    for ev_p, _c_p, _rid in NEGATION_RULES[:10]:
        item = {"title": f"仍然{ev_p}上线", "kind": "task", "evidence_quote": f"仍然{ev_p}上线"}
        v = verify_evidence(item["evidence_quote"], item)
        assert "negation_flip_suspected" not in v["codes"]

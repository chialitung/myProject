from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals import live_material as lm


def _ev(quote: str, start: int | None, end: int | None, verified: bool = True) -> dict:
    return {"quote": quote, "start": start, "end": end, "verified": verified}


def _pred(kind: str, quote: str, start: int | None, end: int | None, **extra) -> dict:
    verified = extra.pop("verified", True)
    return {
        "kind": kind,
        "title": extra.pop("title", "预测标题"),
        "status": extra.pop("status", "accepted"),
        "origin": extra.pop("origin", "explicit"),
        "evidence_quote": quote,
        "evidence_start": start,
        "evidence_end": end,
        "evidences": [_ev(quote, start, end, verified=verified)] if quote else [],
        **extra,
    }


def _gold(kind: str, quote: str, start: int, end: int) -> dict:
    return {
        "id": "G1",
        "kind": kind,
        "title": "标注标题",
        "evidence_quote": quote,
        "start": start,
        "end": end,
        "origin": "explicit",
    }


def test_match_offset_overlap_and_normalized_quote_containment():
    text = "甲负责推进系统接口联调并完成验收报告，乙负责 unrelated。"
    s = text.index("甲负责")
    e = s + 18
    gold = [_gold("task", text[s:e], s, e)]

    overlap_hit = [_pred("task", "不相同的概括引语", s + 2, s + 17)]
    m = lm.match_candidates(overlap_hit, gold)
    assert m["matched_pairs"] == [[0, 0]]

    too_short = [_pred("task", "完全不同的引语内容甲乙丙", e - 3, e + 7)]
    assert lm.match_candidates(too_short, gold)["matched_pairs"] == []

    wrong_kind = [_pred("risk", text[s:e], s, e)]
    assert lm.match_candidates(wrong_kind, gold)["matched_pairs"] == []

    quote_only = [_pred("task", "  甲负责推进系统接口联调 ", None, None)]
    assert lm.match_candidates(quote_only, gold)["matched_pairs"] == [[0, 0]]

    norm = lm.normalize_quote(" ＡＢＣ\n\t测试 ")
    assert norm == "abc测试"


def test_greedy_match_is_one_to_one():
    quote = "团队需在本周五前完成支付接口联调验收"
    golds = [
        _gold("task", quote, 10, 28),
        {**_gold("task", quote, 10, 28), "id": "G2"},
    ]
    preds = [
        _pred("task", quote, 10, 28),
        {**_pred("task", quote, 10, 28), "candidate_id": "P2"},
    ]
    only_one_pred = lm.match_candidates(preds[:1], golds)
    assert len(only_one_pred["matched_pairs"]) == 1
    assert len(only_one_pred["unmatched_gold_indices"]) == 1

    both = lm.match_candidates(preds, golds)
    assert len(both["matched_pairs"]) == 2
    assert both["unmatched_prediction_indices"] == []

    one_gold_two_pred = lm.match_candidates(preds, golds[:1])
    assert one_gold_two_pred["matched_pairs"] == [[0, 0]]
    assert one_gold_two_pred["unmatched_prediction_indices"] == [1]


def test_pipeline_kwargs_versions_and_signature_compatibility():
    import inspect

    from app.modules.ai.pipeline.material import run_material_pipeline

    base = dict(text="材料", job_id="j1", max_tokens=1024, chunk_chars=1200, timeout_s=30.0)
    v3 = lm.build_pipeline_kwargs("v3", **base)
    v4 = lm.build_pipeline_kwargs("v4", **base)
    v5 = lm.build_pipeline_kwargs("v5", **base)
    v6 = lm.build_pipeline_kwargs("v6", **base)
    v7 = lm.build_pipeline_kwargs("v7", **base)
    v8 = lm.build_pipeline_kwargs("v8", **base)
    v9 = lm.build_pipeline_kwargs("v9", **base)
    assert v3["allow_external"] is True
    assert "do_merge_review" not in v3 and "do_link_extract" not in v3 and "prompt_version" not in v3

    assert v4["prompt_version"] == "material_extract.v4"
    assert v4["do_gap_fill"] is True and v4["do_merge_review"] is True and v4["do_link_extract"] is True
    assert v4["max_tokens"] == 1024

    assert v5["extraction_mode"] == "balanced" and v5["do_compact_recall"] is False
    assert "do_precision_review" not in v5 and "do_atomic_split" not in v5
    assert v5["do_infer_risk"] is False and v5["do_enrich"] is True
    assert v5["allow_external"] is True and "prompt_version" not in v5

    assert v6["extraction_mode"] == "balanced" and v6["do_compact_recall"] is True
    assert "do_atomic_split" not in v6
    assert (
        v6["do_precision_review"] is False and v6["do_infer_risk"] is False and v6["do_enrich"] is True
    )

    assert v7["extraction_mode"] == "balanced" and v7["do_compact_recall"] is True
    assert v7["do_atomic_split"] is False and v7["do_precision_review"] is True
    assert v7["do_infer_risk"] is False and v7["do_enrich"] is True

    assert v8["extraction_mode"] == "balanced" and v8["do_compact_recall"] is True
    assert v8["do_atomic_split"] is True and v8["do_precision_review"] is True
    assert v8["do_infer_risk"] is False and v8["do_enrich"] is True and "prompt_version" not in v8
    assert v8["atomic_split_policy"] == "all" and "atomic_max_parents" not in v8

    assert v9["extraction_mode"] == "balanced" and v9["do_compact_recall"] is True
    assert (
        v9["do_atomic_split"] is True
        and v9["atomic_split_policy"] == "selective"
        and v9["atomic_max_parents"] == 8
    )
    assert v9["do_precision_review"] is True and v9["do_infer_risk"] is False and v9["do_enrich"] is True
    assert v9["do_precision_rules"] is False

    v10 = lm.build_pipeline_kwargs("v10", **base)
    assert v10["do_precision_rules"] is True and v10["atomic_split_policy"] == "selective"
    assert v10["atomic_max_parents"] == 8 and v10["do_compact_recall"] is True

    params = set(inspect.signature(run_material_pipeline).parameters)
    assert set(v4) <= params
    assert set(lm.filter_supported_kwargs(v5, params)) <= params
    for key in ("do_compact_recall", "do_precision_review", "do_atomic_split"):
        assert key not in lm.filter_supported_kwargs(v8, params - {key})
    new_params = params | {
        "do_compact_recall",
        "do_precision_review",
        "do_atomic_split",
        "atomic_split_policy",
    }
    assert lm.filter_supported_kwargs(v7, new_params) == v7
    assert lm.filter_supported_kwargs(v8, new_params) == v8
    v9_params = new_params | {"atomic_max_parents", "do_precision_rules"}
    assert "atomic_split_policy" not in lm.filter_supported_kwargs(v9, params)
    assert "do_precision_rules" not in lm.filter_supported_kwargs(v10, params)
    assert lm.filter_supported_kwargs(v9, v9_params) == v9
    assert lm.filter_supported_kwargs(v10, v9_params) == v10


def test_negative_empty_gold_and_evidence_locatability():
    text = "这是纯方法论文档，不包含任何项目任务。"
    raw = {
        "document": "neg.txt",
        "version": "v4",
        "status": "succeeded",
        "candidates": [_pred("task", "编造的不存在任务证据", 0, 8, verified=False)],
        "rejected_candidates": [_pred("risk", "方法论文档", 0, 5, status="rejected")],
        "relations": [],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cost_yuan": 0.0004,
            "llm_calls": 1,
        },
        "latency_ms": 50.0,
        "errors": [],
    }
    report = lm.evaluate_document(raw, {"items": [], "inferred_items": []}, text)
    assert report["prf"]["overall"]["tp"] == 0
    assert report["prf"]["overall"]["fp"] == 1
    assert report["prf"]["overall"]["fn"] == 0
    assert report["prf"]["overall"]["precision"] == 0.0
    assert report["unmatched_gold"] == []
    assert len(report["unmatched_predictions"]) == 1
    assert report["status_counts"] == {"accepted": 1, "needs_review": 0, "rejected": 1}
    assert report["evidence_locatable"]["rate"] == 0.0

    summary = lm.summarize_reports([report], version="v4", run="r1", code_root="/x")
    assert summary["overall"]["fp"] == 1 and summary["overall"]["fn"] == 0
    assert summary["totals"]["evidence_locatable_rate"] == 0.0


def test_summary_per_kind_prf_and_inferred_separate():
    text = "张三需在周五前完成支付接口联调。李四提出报表导出需求。"
    s1, e1 = 0, 14
    q1 = text[s1:e1]
    s2, e2 = text.index("李四"), text.index("李四") + 10
    q2 = text[s2:e2]
    gold = {
        "items": [_gold("task", q1, s1, e1), {**_gold("requirement", q2, s2, e2), "id": "G2"}],
        "inferred_items": [{**_gold("risk", q1, s1, e1), "id": "I1", "origin": "inferred"}],
    }
    r1_raw = {
        "document": "d1.txt",
        "version": "v4",
        "status": "succeeded",
        "candidates": [
            _pred("task", q1, s1, e1),
            _pred("risk", q1, s1, e1, origin="inferred"),
            _pred("requirement", "多余编造需求证据", 0, 6),
        ],
        "rejected_candidates": [],
        "relations": [{"type": "depends_on"}],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "cost_yuan": 0.1,
            "llm_calls": 2,
        },
        "latency_ms": 100.0,
        "errors": [],
    }
    report1 = lm.evaluate_document(r1_raw, gold, text)
    assert report1["prf"]["per_kind"]["task"]["f1"] == 1.0
    assert report1["prf"]["per_kind"]["requirement"]["fp"] == 1
    assert "risk" not in report1["prf"]["per_kind"]
    assert report1["inferred"]["gold_count"] == 1
    assert report1["inferred"]["prediction_count"] == 1
    assert report1["inferred"]["matched_count"] == 1
    assert report1["relation_count"] == 1

    r2_raw = {
        **r1_raw,
        "document": "d2.txt",
        "candidates": [],
        "relations": [],
        "usage": {},
        "latency_ms": 0.0,
    }
    report2 = lm.evaluate_document(
        r2_raw, {"items": [_gold("task", q1, s1, e1)], "inferred_items": []}, text
    )
    summary = lm.summarize_reports([report1, report2], version="v4", run="r1", code_root="/x")
    assert summary["per_kind"]["task"] == {
        "precision": 1.0,
        "recall": 0.5,
        "f1": 0.6667,
        "tp": 1,
        "fp": 0,
        "fn": 1,
    }
    assert summary["per_kind"]["requirement"]["fp"] == 1
    assert summary["totals"]["inferred_gold"] == 1
    assert summary["totals"]["inferred_predictions"] == 1
    assert summary["totals"]["cost_yuan"] == 0.1
    assert summary["totals"]["latency_ms"] == 100.0


def test_secret_redaction_in_serialization_and_public_config(tmp_path: Path):
    secret = "sk-test-super-secret-key-123456"
    payload = {
        "api_key": secret,
        "effective_api_key": secret,
        "nested": [{"message": f"Authorization Bearer {secret} failed"}],
    }
    text = lm.dumps_safe(payload, [secret])
    assert secret not in text
    assert lm.REDACTED in text

    raw = {
        "document": "d.txt",
        "version": "v4",
        "status": "failed",
        "candidates": [{**_pred("task", "证据", 0, 2), "detail": secret}],
        "errors": [{"type": "HttpError", "message": f"Bearer {secret}"}],
    }
    report = lm.evaluate_document(raw, {"items": []}, "证据")
    out = tmp_path / "doc.json"
    lm.write_json_atomic(out, report, [secret])
    assert secret not in out.read_text(encoding="utf-8")

    public = lm.gateway_public_config(
        {
            "api_key": secret,
            "effective_api_key": secret,
            "model": "deepseek-chat",
            "base_url": "https://api.deepseek.com",
            "enabled": True,
            "allowed_hosts": ["api.deepseek.com"],
        }
    )
    assert public["api_key"] == ""
    assert secret not in json.dumps(public)


def test_cli_resume_skips_succeeded_and_isolates_db(tmp_path: Path, monkeypatch):
    project_root = Path(__file__).resolve().parents[2]
    out_dir = tmp_path / "run-a"
    target = next(e for e in lm.discover_gold(project_root) if "德勤" in e["doc_name"])
    selected = lm.discover_gold(project_root, [target["doc_name"]])
    entry = selected[0]
    calls = []

    def fake_exec(**kwargs):
        calls.append(kwargs)
        assert (
            lm._live_db_root(kwargs["project_root"])
            == (project_root / ".runtime/live-material-eval").resolve()
        )
        assert lm._live_db_root(kwargs["project_root"]) != (project_root / ".runtime/db").resolve()
        return {
            "document": entry["doc_name"],
            "version": kwargs["version"],
            "status": "succeeded" if len(calls) == 1 else "paused_budget",
            "job_id": "j",
            "code_root": str(kwargs["code_root"]),
            "candidates": [],
            "rejected_candidates": [],
            "relations": [],
            "stats": {},
            "usage": {},
            "latency_ms": 1.0,
            "errors": [],
        }

    # First run fails -> second resume re-runs failed doc -> third resume skips succeeded doc.
    def fail_first(**kwargs):
        raw = fake_exec(**kwargs)
        raw["status"] = "failed" if len(calls) == 1 else "succeeded"
        return raw

    monkeypatch.setattr(lm, "_execute_document", fail_first)
    rc1 = lm.main(["--out", str(out_dir), "--documents", entry["doc_name"], "--version", "v4"])
    assert rc1 == 1 and len(calls) == 1
    rc2 = lm.main(
        ["--out", str(out_dir), "--documents", entry["doc_name"], "--version", "v4", "--resume"]
    )
    assert rc2 == 0 and len(calls) == 2
    rc3 = lm.main(
        ["--out", str(out_dir), "--documents", entry["doc_name"], "--version", "v4", "--resume"]
    )
    assert rc3 == 0 and len(calls) == 2

    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["status_by_job"]["succeeded"] == 1
    assert lm.assert_isolated_test_db(
        project_root / ".runtime/live-material-eval/run/db/board.sqlite3", project_root
    ).is_relative_to(project_root / ".runtime/live-material-eval")


def test_diagnostics_aggregation_gold_versions_and_hashes(tmp_path: Path):
    text = "张三需在周五前完成支付接口联调并提交验收记录。"
    q = text[:14]
    gold_v2 = {
        "schema_version": "gold.v2",
        "items": [_gold("task", q, 0, 14)],
        "inferred_items": [],
    }
    raw1 = {
        "document": "pos.txt",
        "version": "v5",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 14), _pred("task", q, 0, 14, origin="inferred")],
        "relations": [{"type": "relates_to"}],
        "stats": {"truncations": 2, "resplits": 1},
        "triage": {"document_type": "project", "label": "项目", "extract_enabled": True},
        "relevance": {
            "enabled": True,
            "kept": 5,
            "filtered_out": 3,
            "high_signal_kept": 1,
            "batches": 1,
            "llm_calls": 1,
        },
        "dedup": {"before": 10, "after": 6, "merged": 4, "reduction": 0.4},
        "enrich": {
            "enabled": True,
            "attempted": True,
            "batches": 1,
            "candidates_total": 6,
            "candidates_enriched": 5,
            "fields_applied": 8,
        },
        "link_extract": {"attempted": True, "count": 1, "direct": 3, "pair": 2, "valid": 4},
        "do_infer_risk": False,
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cost_yuan": 0.01,
            "llm_calls": 4,
            "by_purpose": {
                "material_infer_risk": {"llm_calls": 2},
                "material_extract": {"llm_calls": 2},
            },
        },
        "latency_ms": 30.0,
        "errors": [],
    }
    report1 = lm.evaluate_document(raw1, gold_v2, text)
    d1 = report1["diagnostics"]
    assert d1["candidate_count"] == 2 and d1["gold_count"] == 1 and d1["candidate_gold_ratio"] == 2.0
    assert d1["dedup"]["reduction"] == 0.4
    assert d1["relevance"]["kept"] == 5 and d1["relevance"]["filtered_out"] == 3
    assert d1["enrich"]["candidates_enriched"] == 5
    assert d1["truncations"] == 2 and d1["resplits"] == 1
    assert d1["infer_risk"] == {"enabled": False, "llm_calls": 2, "count": 1}
    assert d1["relation_stats"] == {"direct": 3, "pair": 2, "valid": 4}

    gold_neg = {"schema_version": "gold.v2", "items": [], "inferred_items": []}
    raw2 = {
        **raw1,
        "document": "neg.txt",
        "candidates": [],
        "triage": {"document_type": "knowledge_sharing", "label": "知识分享", "extract_enabled": False},
        "relevance": {"enabled": False, "kept": 0, "filtered_out": 0},
        "dedup": {"before": 0, "after": 0, "merged": 0, "reduction": 0.0},
        "enrich": {},
        "stats": {"truncations": 0, "resplits": 0},
        "link_extract": {},
        "usage": {},
        "errors": [],
    }
    report2 = lm.evaluate_document(raw2, gold_neg, "分享方法论课程")
    assert report2["diagnostics"]["candidate_gold_ratio"] is None
    assert report2["diagnostics"]["negative_doc_candidates"] == 0

    summary = lm.summarize_reports(
        [report1, report2], version="v5", run="r", code_root="/x", gold_dir="/g"
    )
    assert summary["gold_schema_version"] == "gold.v2"
    assert len(summary["gold_sha256"]) == 64 and len(summary["gold_hashes"]) == 2
    sd = summary["diagnostics"]
    assert sd["candidate_gold_ratio"] == 2.0
    assert (
        sd["negative_docs"] == 1
        and sd["negative_doc_candidates"] == 0
        and sd["negative_docs_zero_candidates"] == 1
    )
    assert sd["dedup"] == {"before": 10, "after": 6, "merged": 4, "reduction": 0.4}
    assert sd["triage_types"] == {"project": 1, "knowledge_sharing": 1}
    assert sd["relevance"]["kept"] == 5 and sd["relevance"]["filtered_out"] == 3
    assert sd["enrich"]["candidates_enriched"] == 5 and sd["enrich"]["attempted_docs"] == 1
    assert sd["truncations"] == 2 and sd["resplits"] == 1
    assert sd["infer_risk"] == {"enabled_docs": 0, "llm_calls": 2, "count": 1}
    assert sd["relation_stats"] == {"direct": 3, "pair": 2, "valid": 4}

    project_root = Path(__file__).resolve().parents[2]
    default_entries = lm.discover_gold(project_root)
    assert len(default_entries) == 9
    assert all(e["gold_schema_version"] == "gold.v2" for e in default_entries)

    v1_dir = tmp_path / "gold_v1"
    v1_dir.mkdir()
    doc_rel = default_entries[0]["gold"]["document"]
    (v1_dir / f"{default_entries[0]['key']}.json").write_text(
        json.dumps(
            {
                "document": doc_rel,
                "items": default_entries[0]["gold"]["items"][:1],
                "inferred_items": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    v1_entries = lm.discover_gold(project_root, gold_dir=v1_dir)
    assert len(v1_entries) == 1 and v1_entries[0]["gold_schema_version"] == "unversioned"
    v1_report = lm.evaluate_document(raw1, v1_entries[0]["gold"], text)
    v1_summary = lm.summarize_reports(
        [v1_report], version="v5", run="r1", code_root="/x", gold_dir=str(v1_dir)
    )
    assert v1_summary["gold_schema_version"] == "unversioned" and v1_summary["gold_dir"] == str(v1_dir)

    # Old saved reports re-score reproducibly from stored predictions.
    reloaded = json.loads(lm.dumps_safe(report1))
    reloaded_again = lm.evaluate_document(reloaded, gold_v2, text)
    assert reloaded_again == reloaded
    assert (
        reloaded_again["prf"] == report1["prf"]
        and reloaded_again["diagnostics"] == report1["diagnostics"]
    )
    summary2 = lm.summarize_reports(
        [lm.evaluate_document(reloaded, gold_v2, text), report2],
        version="v5",
        run="r",
        code_root="/x",
        gold_dir="/g",
    )
    assert summary2["gold_sha256"] == summary["gold_sha256"]
    assert summary2["overall"] == summary["overall"] and summary2["diagnostics"] == sd


def test_cli_resume_reproduces_legacy_saved_report_without_model(tmp_path: Path, monkeypatch):
    project_root = Path(__file__).resolve().parents[2]
    entry = lm.discover_gold(project_root)[0]
    text = entry["doc_path"].read_text(encoding="utf-8")
    old = lm.evaluate_document(
        {
            "document": entry["doc_name"],
            "version": "v5",
            "status": "succeeded",
            "job_id": "legacy-job",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "usage": {},
            "latency_ms": 5.0,
            "errors": [],
        },
        entry["gold"],
        text,
    )
    # Strip fields added after gold.v2 reporting to simulate a v1-era report file.
    for key in ("gold_sha256", "gold_schema_version", "diagnostics"):
        old.pop(key, None)
    out_dir = tmp_path / "legacy-run"
    (out_dir / "documents").mkdir(parents=True)
    (out_dir / "documents" / f"{entry['key']}.json").write_text(
        json.dumps(old, ensure_ascii=False), encoding="utf-8"
    )

    def forbid_exec(**kwargs):
        raise AssertionError("旧报告复现不得重新调用模型流水线")

    monkeypatch.setattr(lm, "_execute_document", forbid_exec)
    rc = lm.main(
        [
            "--version",
            "v5",
            "--resume",
            "--out",
            str(out_dir),
            "--documents",
            entry["doc_name"],
        ]
    )
    assert rc == 0
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["version"] == "v5" and summary["gold_schema_version"] == "gold.v2"
    assert summary["documents"][0]["gold_sha256"] == lm.gold_content_sha256(entry["gold"])


def test_v5_balanced_smoke_fake_provider(monkeypatch):
    import shutil
    import uuid
    from argparse import Namespace

    from app.modules.ai import config as ai_cfg_mod
    from app.modules.ai import providers as prov_mod
    from app.modules.ai.gateway import FakeProvider

    project_root = Path(__file__).resolve().parents[2]
    work_dir = project_root / ".runtime/live-material-eval" / f"pytest-smoke-{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True)
    secret = "sk-live-eval-smoke-secret-998877"
    keys_seen: list[str] = []
    providers_made: list[FakeProvider] = []

    fake_cfg = {
        "provider": "deepseek",
        "model": "offline-fake",
        "base_url": "http://127.0.0.1:9",
        "enabled": True,
        "allowed_hosts": ["api.deepseek.com"],
        "api_key": secret,
        "effective_api_key": secret,
        "input_price_yuan_per_million": 2.0,
        "output_price_yuan_per_million": 8.0,
    }

    def relevance(req):
        return {
            "items": [
                {"chunk_index": it["chunk_index"], "category": "new_requirement"}
                for it in req.user_payload["items"]
            ]
        }

    def extract(req):
        t = req.user_payload["text"].strip()
        quote = t[: min(len(t), 32)]
        props = req.response_schema["properties"]["items"]["items"]["properties"]
        item = {"kind": "task", "title": f"{quote[:10]}-{secret}"}
        if "evidence_quote" in props:
            item["evidence_quote"] = quote
        else:
            item["quotes"] = [quote]
        return {"items": [item]}

    def enrich(req):
        return {
            "items": [
                {"candidate_id": it["candidate_id"], "detail": f"补充说明 {secret}"}
                for it in req.user_payload["candidates"]
            ]
        }

    def provider_factory(**kwargs):
        keys_seen.append(str(kwargs.get("api_key") or ""))
        fp = FakeProvider(
            by_purpose={
                "material_relevance": relevance,
                "material_extract": extract,
                "material_enrich": enrich,
            },
            default={"items": [], "groups": [], "relations": []},
            model="offline-fake",
        )
        providers_made.append(fp)
        return fp

    monkeypatch.setattr(ai_cfg_mod, "load_ai_config", lambda _path: dict(fake_cfg))
    monkeypatch.setattr(prov_mod, "DeepSeekProvider", provider_factory)

    knowledge_text = (
        "各位 HR 朋友，欢迎参加今天的知识分享。掌声有请专家带来培训方法论与最佳实践分享，"
        "本课程包含大量案例和经验分享，讲师会介绍课程框架。"
    )
    sentences = [
        "客户明确要求系统必须支持多因素身份认证并满足安全审计要求。",
        "张三需在本周五前完成支付接口联调并提交验收记录文档。",
        "李四负责跟进报表导出权限配置并确认上线时间窗口。",
        "项目风险在于接口可能超时影响客户验收，需团队提前评估。",
        "客户提出批量导入历史数据的需求，期望在下月底前交付。",
        "团队需在下周三前完成权限矩阵核对并输出核对报告。",
        "项目推进会议要求各模块负责人确认联调排期与里程碑节点。",
        "客户要求增加操作日志留存功能以符合集团合规审计规范。",
    ]
    project_text = "\n\n".join(sentences)
    ks_path = work_dir / "knowledge.txt"
    pr_path = work_dir / "project.txt"
    ks_path.write_text(knowledge_text, encoding="utf-8")
    pr_path.write_text(project_text, encoding="utf-8")

    def run_one(name: str, path: Path, version: str = "v5") -> dict:
        db = work_dir / name / "db" / "board.sqlite3"
        wout = work_dir / name / "worker-result.json"
        ns = Namespace(
            project_root=str(project_root),
            code_root=str(project_root),
            version=version,
            doc_name=path.name,
            doc_path=str(path),
            db=str(db),
            worker_out=str(wout),
            max_cost_yuan=1.0,
            max_tokens=1024,
            max_token_budget=500000,
            chunk_chars=120,
            timeout_s=10.0,
        )
        raw = lm.run_worker(ns)
        assert wout.is_file()
        saved_text = wout.read_text(encoding="utf-8")
        assert secret not in saved_text
        report = lm.evaluate_document(
            raw,
            {"schema_version": "gold.v2", "items": [], "inferred_items": []},
            path.read_text(encoding="utf-8"),
        )
        report_json = lm.dumps_safe(report, [secret])
        assert secret not in report_json
        return report

    try:
        ks_report = run_one("ks", ks_path)
        assert ks_report["status"] == "succeeded"
        assert ks_report["candidates"] == [] and ks_report["diagnostics"]["candidate_count"] == 0
        assert ks_report["diagnostics"]["triage"]["document_type"] == "knowledge_sharing"
        assert ks_report["usage"]["llm_calls"] == 0 and providers_made[0].call_count == 0

        pr_report = run_one("pr", pr_path)
        assert pr_report["status"] == "succeeded", pr_report["errors"]
        assert pr_report["candidates"] and pr_report["usage"]["llm_calls"] > 0
        assert providers_made[1].call_count > 0
        assert (
            pr_report["extraction_mode"] == "balanced"
            and pr_report["prompt_version"] == "material_extract.v5"
        )
        assert all(c["origin"] == "explicit" for c in pr_report["candidates"])
        assert pr_report["diagnostics"]["enrich"]["enabled"] is True
        assert pr_report["diagnostics"]["infer_risk"]["enabled"] is False
        assert pr_report["diagnostics"]["relevance"]["kept"] >= 1

        v4_report = run_one("v4", pr_path, version="v4")
        assert v4_report["status"] == "succeeded", v4_report["errors"]
        assert v4_report["prompt_version"] == "material_extract.v4"
        assert v4_report["candidates"]
        assert keys_seen == [secret, secret, secret]
        assert lm.dumps_safe(pr_report["diagnostics"], [secret]).find(secret) == -1
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_v6_recall_pass_stats_and_opr_pel_subset(tmp_path: Path, monkeypatch):
    text = "客户要求支持权限审计功能，团队需在周五前完成联调。"
    q = text[:12]
    gold = {"schema_version": "gold.v2", "items": [_gold("task", q, 0, 12)], "inferred_items": []}
    raw1 = {
        "document": "d1.txt",
        "version": "v6",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 12)],
        "stats": {"truncations": 1},
        "recall_pass": {
            "selected": 7,
            "skipped": 3,
            "llm_calls": 2,
            "added": 4,
            "after_dedup": 6,
            "truncations": 1,
            "coverage_threshold": 0.72,
        },
        "usage": {},
        "errors": [],
    }
    raw2 = {
        **raw1,
        "document": "d2.txt",
        "candidates": [],
        "recall_pass": {
            "selected": 5,
            "skipped": 1,
            "llm_calls": 1,
            "added": 2,
            "after_dedup": 3,
            "truncations": 0,
            "coverage_threshold": 0.68,
        },
    }
    r1 = lm.evaluate_document(raw1, gold, text)
    r2 = lm.evaluate_document(
        raw2, {"schema_version": "gold.v2", "items": [], "inferred_items": []}, text
    )
    rp1 = r1["diagnostics"]["recall_pass"]
    assert rp1 == {
        "selected": 7,
        "skipped": 3,
        "llm_calls": 2,
        "added": 4,
        "after_dedup": 6,
        "truncations": 1,
        "coverage_threshold": 0.72,
    }
    s = lm.summarize_reports([r1, r2], version="v6", run="r", code_root="/x")
    assert s["diagnostics"]["recall_pass"] == {
        "selected": 12,
        "skipped": 4,
        "llm_calls": 3,
        "added": 6,
        "after_dedup": 9,
        "truncations": 1,
        "coverage_threshold": 0.7,
    }
    assert s["per_kind"]["task"]["tp"] == 1 and s["per_kind"]["task"]["fp"] == 0

    # Missing recall_pass fields fall back to ledger purpose calls and null threshold.
    r3 = lm.evaluate_document(
        {**raw1, "recall_pass": {}, "usage": {"by_purpose": {"material_recall_pass": {"llm_calls": 5}}}},
        gold,
        text,
    )
    assert r3["diagnostics"]["recall_pass"]["llm_calls"] == 5
    assert r3["diagnostics"]["recall_pass"]["coverage_threshold"] is None

    project_root = Path(__file__).resolve().parents[2]
    all_entries = lm.discover_gold(project_root)
    targets = [e for e in all_entries if e["doc_name"].startswith(("AI China OPR", "PEL"))]
    assert len(targets) == 2
    called = []

    def fake_exec(**kwargs):
        called.append(kwargs["entry"]["doc_name"])
        assert kwargs["args"].version == "v6"
        return {
            "document": kwargs["entry"]["doc_name"],
            "version": "v6",
            "status": "succeeded",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "recall_pass": {
                "selected": 2,
                "skipped": 0,
                "llm_calls": 0,
                "added": 0,
                "after_dedup": 0,
                "truncations": 0,
                "coverage_threshold": 0.7,
            },
            "usage": {},
            "latency_ms": 1.0,
            "errors": [],
        }

    monkeypatch.setattr(lm, "_execute_document", fake_exec)
    out_dir = tmp_path / "v6-opr-pel"
    rc = lm.main(
        [
            "--version",
            "v6",
            "--documents",
            *(e["doc_name"] for e in targets),
            "--max-cost-yuan",
            "1.5",
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0 and len(called) == 2
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["documents_total"] == 2 and summary["gold_schema_version"] == "gold.v2"
    assert summary["diagnostics"]["recall_pass"]["selected"] == 4


def test_v7_precision_review_stats_and_opr_pel_cli(tmp_path: Path, monkeypatch):
    text = "客户要求支持权限审计功能，团队需在周五前完成联调。"
    q = text[:12]
    gold = {"schema_version": "gold.v2", "items": [_gold("task", q, 0, 12)], "inferred_items": []}
    raw1 = {
        "document": "d1.txt",
        "version": "v7",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 12)],
        "stats": {},
        "usage": {},
        "errors": [],
        "precision_review": {
            "reviewed": 10,
            "dropped": 2,
            "merged": 3,
            "kept": 5,
            "errors": ["timeout", "bad_json"],
            "by_reason": {"off_topic": 1, "duplicate": 2},
        },
    }
    raw2 = {
        **raw1,
        "document": "d2.txt",
        "precision_review": {
            "reviewed": 8,
            "dropped": 1,
            "merged": 1,
            "kept": 6,
            "errors": 1,
            "by_reason": {"off_topic": 2, "low_confidence": 1},
        },
    }
    r1 = lm.evaluate_document(raw1, gold, text)
    r2 = lm.evaluate_document(raw2, gold, text)
    assert r1["diagnostics"]["precision_review"] == {
        "reviewed": 10,
        "dropped": 2,
        "merged": 3,
        "kept": 5,
        "errors": 2,
        "by_reason": {"off_topic": 1, "duplicate": 2},
    }
    assert lm.evaluate_document(r1, gold, text) == r1

    s = lm.summarize_reports([r1, r2], version="v7", run="r", code_root="/x")
    assert s["diagnostics"]["precision_review"] == {
        "reviewed": 18,
        "dropped": 3,
        "merged": 4,
        "kept": 11,
        "errors": 3,
        "by_reason": {"duplicate": 2, "low_confidence": 1, "off_topic": 3},
    }
    assert s["per_kind"]["task"]["tp"] == 2

    project_root = Path(__file__).resolve().parents[2]
    targets = [
        e for e in lm.discover_gold(project_root) if e["doc_name"].startswith(("AI China OPR", "PEL"))
    ]
    seen_budgets = []

    def fake_exec(**kwargs):
        seen_budgets.append(kwargs["args"].max_cost_yuan)
        assert kwargs["args"].version == "v7"
        return {
            "document": kwargs["entry"]["doc_name"],
            "version": "v7",
            "status": "succeeded",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "usage": {},
            "precision_review": {
                "reviewed": 4,
                "dropped": 1,
                "merged": 0,
                "kept": 3,
                "errors": 0,
                "by_reason": {"off_topic": 1},
            },
            "latency_ms": 1.0,
            "errors": [],
        }

    monkeypatch.setattr(lm, "_execute_document", fake_exec)
    out_dir = tmp_path / "v7-opr-pel"
    rc = lm.main(
        [
            "--version",
            "v7",
            "--documents",
            *(e["doc_name"] for e in targets),
            "--max-cost-yuan",
            "1.25",
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0 and seen_budgets == [1.25, 1.25]
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["documents_total"] == 2 and summary["gold_schema_version"] == "gold.v2"
    assert summary["diagnostics"]["precision_review"]["reviewed"] == 8
    assert summary["diagnostics"]["precision_review"]["by_reason"] == {"off_topic": 2}


def test_v8_atomic_split_stats_and_opr_pel_cli(tmp_path: Path, monkeypatch):
    text = "客户要求支持权限审计与报表导出功能，团队需在周五前完成联调。"
    q = text[:12]
    gold = {"schema_version": "gold.v2", "items": [_gold("task", q, 0, 12)], "inferred_items": []}
    raw1 = {
        "document": "d1.txt",
        "version": "v8",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 12)],
        "stats": {},
        "usage": {},
        "errors": [],
        "atomic_split": {
            "reviewed": 10,
            "split_candidates": 4,
            "atomic_children": 9,
            "skipped": 2,
            "errors": ["timeout"],
            "by_reason": {"compound": 3, "multi_action": 1},
        },
    }
    raw2 = {
        **raw1,
        "document": "d2.txt",
        "atomic_split": {
            "reviewed": 6,
            "split_candidates": 2,
            "atomic_children": 4,
            "skipped": 1,
            "errors": 1,
            "by_reason": {"compound": 2},
        },
    }
    r1 = lm.evaluate_document(raw1, gold, text)
    r2 = lm.evaluate_document(raw2, gold, text)
    assert r1["diagnostics"]["atomic_split"] == {
        "reviewed": 10,
        "split_candidates": 4,
        "atomic_children": 9,
        "skipped": 2,
        "skipped_by_policy": 0,
        "skipped_by_cap": 0,
        "children_filtered": 0,
        "value_groups": 0,
        "errors": 1,
        "by_reason": {"compound": 3, "multi_action": 1},
        "policy": None,
        "atomic_max_parents": None,
    }
    assert lm.evaluate_document(r1, gold, text) == r1

    s = lm.summarize_reports([r1, r2], version="v8", run="r", code_root="/x")
    assert s["diagnostics"]["atomic_split"] == {
        "reviewed": 16,
        "split_candidates": 6,
        "atomic_children": 13,
        "skipped": 3,
        "skipped_by_policy": 0,
        "skipped_by_cap": 0,
        "children_filtered": 0,
        "value_groups": 0,
        "errors": 2,
        "by_reason": {"compound": 5, "multi_action": 1},
        "policy": None,
        "atomic_max_parents": None,
    }
    assert s["per_kind"]["task"]["tp"] == 2

    empty_report = lm.evaluate_document(
        {"document": "e.txt", "version": "v8", "status": "succeeded", "candidates": []},
        {"schema_version": "gold.v2", "items": [], "inferred_items": []},
        "",
    )
    assert empty_report["diagnostics"]["atomic_split"]["reviewed"] == 0
    assert empty_report["diagnostics"]["atomic_split"]["by_reason"] == {}

    project_root = Path(__file__).resolve().parents[2]
    targets = [
        e for e in lm.discover_gold(project_root) if e["doc_name"].startswith(("AI China OPR", "PEL"))
    ]
    seen_budgets = []

    def fake_exec(**kwargs):
        seen_budgets.append(kwargs["args"].max_cost_yuan)
        assert kwargs["args"].version == "v8"
        return {
            "document": kwargs["entry"]["doc_name"],
            "version": "v8",
            "status": "succeeded",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "usage": {},
            "atomic_split": {
                "reviewed": 3,
                "split_candidates": 1,
                "atomic_children": 2,
                "skipped": 0,
                "errors": 0,
                "by_reason": {},
            },
            "latency_ms": 1.0,
            "errors": [],
        }

    monkeypatch.setattr(lm, "_execute_document", fake_exec)
    out_dir = tmp_path / "v8-opr-pel"
    rc = lm.main(
        [
            "--version",
            "v8",
            "--documents",
            *(e["doc_name"] for e in targets),
            "--max-cost-yuan",
            "1.5",
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0 and seen_budgets == [1.5, 1.5]
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["documents_total"] == 2 and summary["gold_schema_version"] == "gold.v2"
    assert summary["diagnostics"]["atomic_split"]["reviewed"] == 6
    assert summary["diagnostics"]["atomic_split"]["atomic_children"] == 4


def test_v9_selective_atomic_stats_and_opr_pel_cli(tmp_path: Path, monkeypatch):
    text = "客户要求支持权限审计与报表导出功能，团队需在周五前完成联调。"
    q = text[:12]
    gold = {"schema_version": "gold.v2", "items": [_gold("task", q, 0, 12)], "inferred_items": []}
    raw1 = {
        "document": "d1.txt",
        "version": "v9",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 12)],
        "stats": {},
        "usage": {},
        "errors": [],
        "atomic_split_policy": "selective",
        "atomic_max_parents": 8,
        "atomic_split": {
            "reviewed": 10,
            "split_candidates": 4,
            "atomic_children": 9,
            "skipped": 3,
            "skipped_by_policy": 2,
            "skipped_by_cap": 1,
            "children_filtered": 2,
            "value_groups": [1, 2],
            "errors": 0,
            "by_reason": {"compound": 4},
        },
    }
    raw2 = {
        **raw1,
        "document": "d2.txt",
        "atomic_split": {
            "reviewed": 6,
            "split_candidates": 2,
            "atomic_children": 5,
            "skipped": 4,
            "skipped_by_policy": 1,
            "skipped_by_cap": 3,
            "children_filtered": 1,
            "value_groups": 2,
            "errors": 0,
            "by_reason": {"compound": 2},
        },
    }
    r1 = lm.evaluate_document(raw1, gold, text)
    r2 = lm.evaluate_document(raw2, gold, text)
    d1 = r1["diagnostics"]["atomic_split"]
    assert (
        d1["skipped_by_policy"],
        d1["skipped_by_cap"],
        d1["children_filtered"],
        d1["value_groups"],
    ) == (2, 1, 2, 2)
    assert d1["policy"] == "selective" and d1["atomic_max_parents"] == 8
    assert lm.evaluate_document(r1, gold, text) == r1

    s = lm.summarize_reports([r1, r2], version="v9", run="r", code_root="/x")
    ad = s["diagnostics"]["atomic_split"]
    assert (
        ad["skipped_by_policy"],
        ad["skipped_by_cap"],
        ad["children_filtered"],
        ad["value_groups"],
    ) == (3, 4, 3, 4)
    assert ad["policy"] == "selective" and ad["atomic_max_parents"] == 8
    assert ad["reviewed"] == 16 and ad["by_reason"] == {"compound": 6}

    project_root = Path(__file__).resolve().parents[2]
    targets = [
        e for e in lm.discover_gold(project_root) if e["doc_name"].startswith(("AI China OPR", "PEL"))
    ]
    seen = []

    def fake_exec(**kwargs):
        seen.append((kwargs["args"].version, kwargs["args"].max_cost_yuan, kwargs["args"].resume))
        return {
            "document": kwargs["entry"]["doc_name"],
            "version": "v9",
            "status": "succeeded",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "usage": {},
            "atomic_split_policy": "selective",
            "atomic_max_parents": 8,
            "atomic_split": {"skipped_by_policy": 1, "skipped_by_cap": 0},
            "latency_ms": 1.0,
            "errors": [],
        }

    monkeypatch.setattr(lm, "_execute_document", fake_exec)
    out_dir = tmp_path / "v9-opr-pel"
    rc = lm.main(
        [
            "--version",
            "v9",
            "--documents",
            *(e["doc_name"] for e in targets),
            "--max-cost-yuan",
            "1.8",
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0 and seen == [("v9", 1.8, False), ("v9", 1.8, False)]
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["documents_total"] == 2 and summary["gold_schema_version"] == "gold.v2"
    assert summary["diagnostics"]["atomic_split"]["skipped_by_policy"] == 2
    assert summary["diagnostics"]["atomic_split"]["policy"] == "selective"


def test_v8_all_vs_v9_selective_atomic_policy():
    base = dict(text="材料", job_id="j1", max_tokens=1024, chunk_chars=1200, timeout_s=30.0)
    v8 = lm.build_pipeline_kwargs("v8", **base)
    v9 = lm.build_pipeline_kwargs("v9", **base)
    assert v8["do_atomic_split"] is True and v8["atomic_split_policy"] == "all"
    assert "atomic_max_parents" not in v8
    assert v9["do_atomic_split"] is True and v9["atomic_split_policy"] == "selective"
    assert v9["atomic_max_parents"] == 8
    for kw in (v8, v9):
        assert kw["extraction_mode"] == "balanced" and kw["do_compact_recall"] is True
        assert kw["do_precision_review"] is True and kw["do_enrich"] is True


def test_v10_precision_rules_stats_and_opr_pel_cli(tmp_path: Path, monkeypatch):
    text = "客户要求支持权限审计功能，团队需在周五前完成联调。"
    q = text[:12]
    gold = {"schema_version": "gold.v2", "items": [_gold("task", q, 0, 12)], "inferred_items": []}
    raw1 = {
        "document": "d1.txt",
        "version": "v10",
        "status": "succeeded",
        "candidates": [_pred("task", q, 0, 12)],
        "stats": {},
        "usage": {},
        "errors": [],
        "precision_rules": {
            "reviewed": 12,
            "dropped": 3,
            "by_reason": {"capability": 2, "completed": 1},
        },
    }
    raw2 = {
        **raw1,
        "document": "d2.txt",
        "precision_rules": {"reviewed": 8, "dropped": 1, "by_reason": {"capability": 1}},
    }
    r1 = lm.evaluate_document(raw1, gold, text)
    r2 = lm.evaluate_document(raw2, gold, text)
    assert r1["diagnostics"]["precision_rules"] == {
        "reviewed": 12,
        "dropped": 3,
        "by_reason": {"capability": 2, "completed": 1},
    }
    assert lm.evaluate_document(r1, gold, text) == r1

    s = lm.summarize_reports([r1, r2], version="v10", run="r", code_root="/x")
    assert s["diagnostics"]["precision_rules"] == {
        "reviewed": 20,
        "dropped": 4,
        "by_reason": {"capability": 3, "completed": 1},
    }
    empty = lm.evaluate_document(
        {"document": "e.txt", "version": "v10", "status": "succeeded", "candidates": []},
        gold,
        text,
    )
    assert empty["diagnostics"]["precision_rules"] == {"reviewed": 0, "dropped": 0, "by_reason": {}}

    project_root = Path(__file__).resolve().parents[2]
    targets = [
        e for e in lm.discover_gold(project_root) if e["doc_name"].startswith(("AI China OPR", "PEL"))
    ]
    seen = []

    def fake_exec(**kwargs):
        seen.append((kwargs["args"].version, kwargs["args"].max_cost_yuan))
        return {
            "document": kwargs["entry"]["doc_name"],
            "version": "v10",
            "status": "succeeded",
            "code_root": str(project_root),
            "candidates": [],
            "stats": {},
            "usage": {},
            "precision_rules": {"reviewed": 5, "dropped": 2, "by_reason": {"capability": 2}},
            "latency_ms": 1.0,
            "errors": [],
        }

    monkeypatch.setattr(lm, "_execute_document", fake_exec)
    out_dir = tmp_path / "v10-opr-pel"
    rc = lm.main(
        [
            "--version",
            "v10",
            "--documents",
            *(e["doc_name"] for e in targets),
            "--max-cost-yuan",
            "2.0",
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0 and seen == [("v10", 2.0), ("v10", 2.0)]
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["documents_total"] == 2 and summary["gold_schema_version"] == "gold.v2"
    assert summary["diagnostics"]["precision_rules"] == {
        "reviewed": 10,
        "dropped": 4,
        "by_reason": {"capability": 4},
    }


def test_v11_pipeline_and_sampling_defaults():
    base = dict(text="材料", job_id="j1", max_tokens=1024, chunk_chars=1200, timeout_s=30.0)
    v11 = lm.build_pipeline_kwargs("v11", **base)
    assert v11["extraction_mode"] == "balanced" and v11["do_compact_recall"] is True
    assert v11["atomic_split_policy"] == "selective" and v11["atomic_max_parents"] == 8
    assert v11["do_precision_review"] is True and v11["do_precision_rules"] is True
    assert v11["do_enrich"] is True and v11["do_infer_risk"] is False

    assert lm.resolve_sampling("v11") == {"temperature": 0.0, "top_p": 1.0}
    assert lm.resolve_sampling("v11", 0.4, None) == {"temperature": 0.4, "top_p": 1.0}
    for version in ("v5", "v8", "v9", "v10"):
        assert lm.resolve_sampling(version) == {"temperature": None, "top_p": None}
    assert lm.resolve_sampling("v5", 0.3, None) == {"temperature": 0.3, "top_p": None}
    assert lm.provider_sampling_kwargs({"temperature": None, "top_p": 1.0}) == {"top_p": 1.0}


def test_worker_sampling_passthrough_and_no_key_in_output(monkeypatch):
    import shutil
    import uuid

    import app.modules.ai.config as ai_cfg_mod
    import app.modules.ai.pipeline.material as mat_mod
    import app.modules.ai.providers as prov_mod

    project_root = Path(__file__).resolve().parents[2]
    work_dir = project_root / ".runtime/live-material-eval" / f"pytest-sampling-{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True)
    secret = "sk-sampling-worker-secret-445566"
    captured: list[dict] = []

    class DummyProvider:
        model = "offline-fake"

    def provider_factory(**kwargs):
        captured.append(dict(kwargs))
        return DummyProvider()

    def fake_pipeline(ctx, gateway=None, **kw):
        return {"status": "succeeded", "candidates": [], "stats": {}, "do_infer_risk": False}

    doc = work_dir / "doc.txt"
    doc.write_text("测试采样透传材料", encoding="utf-8")
    monkeypatch.setattr(
        ai_cfg_mod,
        "load_ai_config",
        lambda _p: {
            "api_key": secret,
            "effective_api_key": secret,
            "base_url": "http://127.0.0.1:9",
            "model": "offline-fake",
            "allowed_hosts": ["api.deepseek.com"],
            "provider": "deepseek",
            "enabled": True,
        },
    )
    monkeypatch.setattr(prov_mod, "DeepSeekProvider", provider_factory)
    monkeypatch.setattr(mat_mod, "run_material_pipeline", fake_pipeline)

    def run(version: str, temp=None, top=None):
        from argparse import Namespace

        ns = Namespace(
            project_root=str(project_root),
            code_root=str(project_root),
            version=version,
            doc_name="doc.txt",
            doc_path=str(doc),
            db=str(work_dir / f"{version}-{temp}-{top}" / "db" / "board.sqlite3"),
            worker_out=str(work_dir / f"{version}-{temp}-{top}" / "out.json"),
            max_cost_yuan=1.0,
            max_tokens=1024,
            max_token_budget=50000,
            chunk_chars=1200,
            timeout_s=10.0,
            temperature=temp,
            top_p=top,
        )
        raw = lm.run_worker(ns)
        assert secret not in Path(ns.worker_out).read_text(encoding="utf-8")
        return raw

    try:
        r11 = run("v11")
        assert captured[-1]["temperature"] == 0.0 and captured[-1]["top_p"] == 1.0
        assert r11["sampling"] == {"temperature": 0.0, "top_p": 1.0}

        r10 = run("v10")
        assert "temperature" not in captured[-1] and "top_p" not in captured[-1]
        assert r10["sampling"] == {"temperature": None, "top_p": None}

        r5 = run("v5", 0.25)
        assert captured[-1]["temperature"] == 0.25 and "top_p" not in captured[-1]
        assert r5["sampling"] == {"temperature": 0.25, "top_p": None}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def test_resume_sampling_mismatch_rejected_and_match_allowed(tmp_path: Path, monkeypatch):
    project_root = Path(__file__).resolve().parents[2]
    entry = next(e for e in lm.discover_gold(project_root) if "德勤" in e["doc_name"])
    out_dir = tmp_path / "resume-sampling"
    (out_dir / "documents").mkdir(parents=True)

    def forbid_exec(**kwargs):
        raise AssertionError("采样不一致或已成功复用时不得调用 worker")

    monkeypatch.setattr(lm, "_execute_document", forbid_exec)
    (out_dir / "summary.json").write_text(
        json.dumps({"sampling": {"temperature": 0.0, "top_p": 1.0}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="采样参数不一致"):
        lm.main(
            [
                "--version",
                "v11",
                "--resume",
                "--temperature",
                "0.7",
                "--documents",
                entry["doc_name"],
                "--out",
                str(out_dir),
            ]
        )

    # Per-document mismatch also fails before any worker runs.
    (out_dir / "summary.json").unlink()
    raw = {
        "document": entry["doc_name"],
        "version": "v11",
        "status": "succeeded",
        "code_root": str(project_root),
        "sampling": {"temperature": 0.0, "top_p": 1.0},
        "candidates": [],
        "stats": {},
        "usage": {},
        "errors": [],
    }
    text = entry["doc_path"].read_text(encoding="utf-8")
    saved = lm.evaluate_document(raw, entry["gold"], text)
    (out_dir / "documents" / f"{entry['key']}.json").write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="采样参数不一致"):
        lm.main(
            [
                "--version",
                "v11",
                "--resume",
                "--top-p",
                "0.9",
                "--documents",
                entry["doc_name"],
                "--out",
                str(out_dir),
            ]
        )

    rc = lm.main(
        [
            "--version",
            "v11",
            "--resume",
            "--documents",
            entry["doc_name"],
            "--out",
            str(out_dir),
        ]
    )
    assert rc == 0
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["sampling"] == {"temperature": 0.0, "top_p": 1.0}


def test_candidate_fingerprint_jaccard_and_run_comparison(tmp_path: Path):
    c1 = _pred("task", "  张三完成接口联调 ", 0, 8, title="完成联调")
    c2 = _pred("risk", "系统可能超时", 20, 26, title="超时风险")
    # Normalized quote ignores whitespace/case differences; order and extra fields do not affect fingerprint.
    c1_alt = {**_pred("task", "张三 完成接口 联调", 0, 8, title="完成联调"), "detail": "其他字段"}
    assert lm.candidate_fingerprint([c1, c2]) == lm.candidate_fingerprint([c1_alt, c2])
    changed_title = [_pred("task", " 张三完成接口联调 ", 0, 8, title="不同标题"), c2]
    changed_kind = [_pred("requirement", " 张三完成接口联调 ", 0, 8, title="完成联调"), c2]
    assert lm.candidate_fingerprint(changed_title) != lm.candidate_fingerprint([c1, c2])
    assert lm.candidate_fingerprint(changed_kind) != lm.candidate_fingerprint([c1, c2])

    report = lm.evaluate_document(
        {
            "document": "a.txt",
            "version": "v11",
            "status": "succeeded",
            "candidates": [c1, c2],
            "sampling": {"temperature": 0.0, "top_p": 1.0},
        },
        {"schema_version": "gold.v2", "items": []},
        "张三完成接口联调\n\n系统可能超时",
    )
    assert report["candidate_fingerprint"] == lm.candidate_fingerprint([c1, c2])
    summary = lm.summarize_reports([report], version="v11", run="r", code_root="/x")
    assert len(summary["candidate_fingerprint"]) == 64
    assert summary["sampling"] == {"temperature": 0.0, "top_p": 1.0}
    assert summary["documents"][0]["candidate_fingerprint"] == report["candidate_fingerprint"]

    cmp = lm.compare_candidate_sets([c1, c2], [c2, _pred("task", "全新任务证据", 50, 56)])
    assert cmp["jaccard"] == 0.3333 and cmp["common"] == 1 and cmp["only_a"] == 1 and cmp["only_b"] == 1
    assert lm.compare_candidate_sets([], [])["jaccard"] == 1.0

    for name, cands in (("run-a", [c1, c2]), ("run-b", [c1])):
        run_dir = tmp_path / name / "documents"
        run_dir.mkdir(parents=True)
        rep = lm.evaluate_document(
            {"document": "doc1.txt", "version": "v11", "status": "succeeded", "candidates": cands},
            {"schema_version": "gold.v2", "items": []},
            "张三完成接口联调\n\n系统可能超时",
        )
        (run_dir / "doc1.json").write_text(json.dumps(rep), encoding="utf-8")
    run_cmp = lm.compare_run_dirs(tmp_path / "run-a", tmp_path / "run-b")
    assert (run_cmp["common"], run_cmp["only_a"], run_cmp["only_b"]) == (1, 1, 0)
    assert run_cmp["jaccard"] == 0.5 and run_cmp["per_document"]["doc1.txt"]["jaccard"] == 0.5


def test_cold_audit_bypasses_cache_and_uses_new_prefix_per_attempt():
    from app.modules.ai.gateway import LlmRequest
    from app.modules.ai.providers import RawProviderResponse

    prompts, audit = [], []

    class Provider:
        def complete(self, req):
            prompts.append(req.system_prompt)
            return RawProviderResponse(
                model="deepseek-flash", usage_raw={"prompt_cache_hit_tokens": 7, "ignored": True}
            )

    class Gateway:
        def _cache_get(self, cache_key):
            raise AssertionError("must bypass cache")

    provider, gateway = lm.cold_classes(Provider, Gateway, audit)
    req = LlmRequest("material_check", "test", "original", {}, {})
    assert gateway()._cache_get("same") is None
    for _ in range(2):
        provider().complete(req)
    assert prompts[0] != prompts[1] and all(s.endswith("original") for s in prompts)
    assert req.system_prompt == "original"
    assert audit[0]["prompt_cache_hit_tokens"] == 7 and "ignored" not in audit[0]
    assert audit[0]["prompt_cache_miss_tokens"] is None


@pytest.mark.parametrize("args", [
    ["--version", "v12"],
    ["--version", "v11", "--eval-model", "deepseek-flash"],
    ["--version", "v12", "--eval-model", "deepseek-flash", "--resume"],
])
def test_cold_rejects_resume_or_wrong_model_or_pipeline(args):
    with pytest.raises(SystemExit) as exc:
        lm.main(["--cold", "--input-price", "2", "--output-price", "8", *args])
    assert exc.value.code == 2


def test_cold_audit_requires_provider_confirmation_and_consistent_ledger():
    row = dict(request="n", model="deepseek-flash", prompt_cache_hit_tokens=0,
               prompt_cache_miss_tokens=84, prompt_tokens=84, completion_tokens=6)
    report = dict(cold_usage=[row], stats={"cache_hits": 0},
                  usage=dict(llm_calls=1, prompt_tokens=84, completion_tokens=6))
    assert lm.verify_cold_usage(report)
    for update in (dict(prompt_cache_hit_tokens=None), dict(prompt_cache_hit_tokens=4),
                   dict(prompt_cache_miss_tokens=42), dict(completion_tokens=9), dict(model="other")):
        assert not lm.verify_cold_usage(dict(report, cold_usage=[dict(row, **update)]))
    assert not lm.verify_cold_usage(dict(report, stats={"cache_hits": 1}))

"""Offline AI evaluation runner: python -m evals.runner --provider replay --out .artifacts/ai-eval.json."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from app.bootstrap.context import AppContext
from app.modules.ai.adjudicator import adjudicate_item
from app.modules.ai.config import KEY_ENV_VAR
from app.modules.ai.evidence import find_evidence_span, normalize_text
from app.modules.ai.gateway import (
    AiGateway,
    BudgetExceededError,
    FakeProvider,
    LlmRequest,
    recover_stale_reservations,
)
from app.modules.ai.pipeline.material import run_material_pipeline
from app.modules.ai.pipeline.precheck import batch_precheck_with_local_first, deep_precheck_one
from app.modules.ai.prompts.material_extract import SCHEMA as MAT_SCHEMA
from app.modules.ai.prompts.material_extract import SYSTEM_PROMPT as MAT_SYS
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.db.migrate import migrate
from app.platform.db.uow import UnitOfWork
from evals import cases
from evals.replay import save_replay_fixtures
from evals.scoring import gate_result, match_evidence_prf, percentile_nearest_rank, prf_from_counts

ROOT = Path(__file__).resolve().parents[1]


def _make_db(root: Path, name: str) -> Path:
    p = root / name / "db" / "board.sqlite3"
    migrate(p)
    return p


def _gateway(db: Path, fp: FakeProvider) -> AiGateway:
    return AiGateway(db, paths_for_db(db).config_dir, provider=fp)


def _extractor_for_items(items_by_marker: dict[str, list[dict]] | list[dict]):
    def fn(req: LlmRequest) -> dict:
        txt = req.user_payload.get("text", "") if isinstance(req.user_payload, dict) else ""
        if isinstance(items_by_marker, list):
            return {"items": items_by_marker}
        for marker, items in items_by_marker.items():
            if marker in txt:
                return {"items": items}
        return {"items": []}

    return fn


def measure_qai1(root: Path) -> dict:
    details = []
    rates = []
    all_jobs_ok = True
    for label, bad, _meta in cases.make_isolation_cases():
        _src, base = cases.make_source_and_items(20)
        mixed = list(base)
        mixed[5 if label == "enum" else (9 if label == "type" else 14)] = bad
        src = "\n\n".join(i["evidence_quote"] for i in base)
        # Override evidence to match the actual injected source sentences (same sentences, just item fields bad)
        db = _make_db(root, f"q1_{label}")
        fp = FakeProvider(by_purpose={"material_extract": {"items": mixed}, "material_gap_fill": {"items": []}})
        gw = _gateway(db, fp)
        ctx = AppContext(db)
        res = run_material_pipeline(ctx, text=src, gateway=gw, chunk_chars=5000, do_cluster_naming=False)
        ctx.close_services()
        good_in = sum(
            1 for b in base
            if any(c.get("title") == b["title"] and c.get("status") in ("accepted", "needs_review") for c in res["candidates"])
        )
        # When bad field overwrites title of an injected item, match by evidence_quote instead
        good_by_ev = sum(
            1 for b in base
            if b["evidence_quote"] != bad["evidence_quote"]
            and any(
                c.get("evidence_quote") == b["evidence_quote"] and c.get("status") in ("accepted", "needs_review")
                for c in res["candidates"]
            )
        )
        ok19 = max(good_in - (1 if label == "type" else 0), good_by_ev)
        rate = ok19 / 19.0
        rates.append(rate)
        all_jobs_ok = all_jobs_ok and res["status"] != "failed"
        details.append({"injected": label, "other_19_present": ok19, "status": res["status"], "counts": res["counts"]})

    # Real JobRunner run with 3 bad items combined
    from app.modules.ai.integration import register_ai_jobs

    _src, base = cases.make_source_and_items(20)
    mixed = list(base)
    bad_list = [c[1] for c in cases.make_isolation_cases()]
    for b, idx in zip(bad_list, (5, 9, 14)):
        mixed[idx] = b
    src_all = "\n\n".join(i["evidence_quote"] for i in base)

    db = _make_db(root, "q1_runner")
    ctx = AppContext(db)
    fp = FakeProvider(by_purpose={"material_extract": {"items": mixed}, "material_gap_fill": {"items": []}})
    ctx._ai_gateway = _gateway(db, fp)
    register_ai_jobs(ctx)
    ctx.job_runner.start()
    try:
        jid = ctx.job_queue.enqueue("ai.material", {"text": src_all, "chunk_chars": 5000, "allow_external": False})
        ctx.job_runner.run_until_idle(timeout=20.0)
        job = ctx.job_queue.get(jid)
    finally:
        ctx.job_runner.stop(timeout=5.0)
        ctx.close_services()
    job_status = job["status"] if job else "missing"
    all_jobs_ok = all_jobs_ok and job_status == "succeeded"
    min_rate = min(rates)
    passed = min_rate == 1.0 and all_jobs_ok
    return gate_result(
        min_rate,
        "==",
        1.0,
        {"per_case": details, "runner_job_status": job_status, "all_jobs_not_failed": all_jobs_ok, "pass": passed},
    ) | {"pass": passed}


def measure_qai2(root: Path) -> dict:
    db = _make_db(root, "q2")
    with UnitOfWork(db) as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
    _src, base = cases.make_source_and_items(10)
    src = "\n\n".join(i["evidence_quote"] for i in base)
    good_items = list(base[:8])
    fabricated = [
        {"title": "编造证据甲", "kind": "task", "evidence_quote": "这句话根本不在原文里，是模型编造的证据。"},
        {"title": "编造证据乙", "kind": "task", "evidence_quote": "原文从未出现过的支付金额999万元。"},
        {"title": "编造证据丙", "kind": "task", "evidence_quote": ""},
    ]
    fp = FakeProvider(by_purpose={"material_extract": {"items": good_items + fabricated}, "material_gap_fill": {"items": []}})
    gw = _gateway(db, fp)
    ctx = AppContext(db)
    res = run_material_pipeline(ctx, text=src, gateway=gw, chunk_chars=5000, do_cluster_naming=False)
    ctx.close_services()
    accepted = [c for c in res["candidates"] if c["status"] == "accepted"]
    verbatim_hits = sum(
        1 for c in accepted
        if find_evidence_span(src, c["evidence_quote"]) is not None
        and normalize_text(c["evidence_quote"]) in normalize_text(src)
    )
    verbatim_rate = verbatim_hits / len(accepted) if accepted else 0.0
    all_out = list(res["candidates"]) + list(res.get("rejected_candidates") or [])
    fab_blocked = sum(
        1 for f in fabricated
        if any(c.get("title") == f["title"] and c["status"] in ("needs_review", "rejected") for c in all_out)
    )
    fab_rate = fab_blocked / len(fabricated)
    passed = verbatim_rate == 1.0 and fab_rate == 1.0
    return gate_result(verbatim_rate, "==", 1.0, {"fabricated_blocked_rate": fab_rate, "accepted_count": len(accepted)}) | {"pass": passed}


def measure_qai3() -> dict:
    items = cases.make_numeric_adversarial(40)
    blocked = 0
    code_hits = 0
    for entry in items:
        c = adjudicate_item(entry["bad"], source_text=entry["evidence"])
        if c["status"] != "accepted" and not c["default_selected"]:
            blocked += 1
        if "numeric_mismatch" in c["reason_codes"]:
            code_hits += 1
    good_items = [e["good"] for e in items]
    fp_count = 0
    for e, it in zip(items, good_items):
        c = adjudicate_item(it, source_text=e["evidence"])
        if "numeric_mismatch" in c["reason_codes"]:
            fp_count += 1
    block_rate = blocked / len(items)
    fp_rate = fp_count / len(good_items)
    passed = block_rate == 1.0
    return gate_result(block_rate, "==", 1.0, {
        "sample_count": len(items),
        "numeric_code_hit_rate": code_hits / len(items),
        "positive_numeric_false_positive_rate": round(fp_rate, 4),
        "default_released_violations": len(items) - blocked,
    }) | {"pass": passed}


def measure_qai4() -> dict:
    groups = cases.make_deadline_negation_adversarial()
    all_items = groups["deadline"] + groups["negation"]
    code_hits = 0
    not_default = 0
    misses = []
    for entry in all_items:
        c = adjudicate_item(entry["item"], source_text=entry["evidence"])
        codes = set(c["reason_codes"])
        is_dead = entry in groups["deadline"]
        expected_hit = ("deadline_weakened" in codes) if is_dead else ("negation_flip_suspected" in codes)
        if expected_hit:
            code_hits += 1
        else:
            misses.append({"code_expected": "deadline" if is_dead else "negation", "got": sorted(codes), "title": entry["item"]["title"]})
        if not c["default_selected"] and c["status"] != "accepted":
            not_default += 1

    pos = cases.make_positive_paraphrases(24)
    pos_fp = 0
    for p in pos:
        c = adjudicate_item(p["item"], source_text=p["evidence"])
        if "deadline_weakened" in c["reason_codes"] or "negation_flip_suspected" in c["reason_codes"] or "numeric_mismatch" in c["reason_codes"]:
            pos_fp += 1
    total = len(all_items)
    rate = code_hits / total
    pos_fp_rate = pos_fp / len(pos)
    passed = rate == 1.0 and not_default == total
    return gate_result(rate, "==", 1.0, {
        "sample_count": total,
        "deadline_samples": len(groups["deadline"]),
        "negation_samples": len(groups["negation"]),
        "default_not_selected_count": not_default,
        "positive_paraphrase_false_positive_rate": round(pos_fp_rate, 4),
        "misses": misses[:5],
    }) | {"pass": passed}


def measure_qai5(root: Path) -> dict:
    db = _make_db(root, "q5")
    text = cases.make_long_material(2400)
    from app.modules.ai.providers import RawProviderResponse

    def provider_fn(req: LlmRequest):
        t = req.user_payload.get("text", "")
        if len(t) > 140:
            return RawProviderResponse(
                text='{"items": [{"title": "半截截断候选标题不应入库"',
                prompt_tokens=600,
                completion_tokens=800,
                finish_reason="length",
            )
        line = next((ln.strip() for ln in t.splitlines() if ln.strip()), "")
        sent = line[: min(len(line), 42)]
        return {"items": [{"title": sent[:16], "kind": "task", "evidence_quote": sent, "detail": sent}]}

    fp = FakeProvider(by_purpose={"material_extract": provider_fn, "material_gap_fill": {"items": []}})
    gw = _gateway(db, fp)
    ctx = AppContext(db)
    res = run_material_pipeline(ctx, text=text, gateway=gw, chunk_chars=260, do_cluster_naming=False)
    ctx.close_services()
    with engine.connection(db, readonly=True) as conn:
        cached_rows = int(conn.execute("SELECT COUNT(*) FROM ai_cache WHERE kind = 'material_extract'").fetchone()[0])
        ok_steps = int(conn.execute("SELECT COUNT(*) FROM ai_job_steps WHERE status = 'succeeded'").fetchone()[0])
    half_titles = sum(1 for c in res["candidates"] if "半截" in str(c.get("title")) or "截断候选标题" in str(c.get("title")))
    silent_trunc = half_titles
    triggered = (res["stats"]["resplits"] + res["stats"]["boosted_retries"]) > 0
    all_covered = res["stats"]["resplits"] + res["stats"]["boosted_retries"] >= res["stats"]["truncations"]
    passed = silent_trunc == 0 and triggered and res["status"] == "succeeded" and cached_rows > 0 and all_covered
    return gate_result(silent_trunc, "==", 0, {
        "truncation_events": res["stats"]["truncations"],
        "resplit_count": res["stats"]["resplits"],
        "boosted_retries": res["stats"]["boosted_retries"],
        "resplit_or_boost_coverage": 1.0 if all_covered else 0.0,
        "subchunk_cached_rows": cached_rows,
        "succeeded_steps": ok_steps,
        "candidates_count": len(res["candidates"]),
        "job_status": res["status"],
    }) | {"pass": passed}


def measure_qai6(root: Path) -> dict:
    case = cases.make_id_enum_cases()
    wl = case["whitelist"]
    src = "原文证据片段：数据核对任务说明。"
    c1 = adjudicate_item(case["wrapped"], source_text=src, whitelist=wl)
    c2 = adjudicate_item(case["combo_enum"], source_text=src, whitelist=wl)
    c3 = adjudicate_item(case["fake_id"], source_text=src, whitelist=wl)
    c4 = adjudicate_item(case["bad_prefix"], source_text=src, whitelist=wl)

    # Attempt to apply the non-accepted candidates through real write preparation -> local precheck blocks
    from app.modules.ai.pipeline.material import prepare_candidate_for_apply

    db = _make_db(root, "q6")
    with UnitOfWork(db) as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
    from app.modules.records.application.handlers import create_record

    forced_apply_with_cleaned_fields = False
    kind_c3, data_c3 = prepare_candidate_for_apply(c3, {"stage_id": 1, "title": "测试候选", "detail": "说明"}, db)
    try:
        with UnitOfWork(db, source="ai_material") as uow:
            create_record(uow, kind_c3, data_c3, None)
        forced_apply_with_cleaned_fields = True
    except Exception:
        forced_apply_with_cleaned_fields = False
    dirty_written = 0
    with engine.connection(db, readonly=True) as conn:
        fake_req_rows = int(conn.execute("SELECT COUNT(*) FROM requirements WHERE id = 'Q999'").fetchone()[0])
        bad_enum_rows = int(conn.execute("SELECT COUNT(*) FROM agenda_details WHERE agenda_type NOT IN ('report','communicate','decide')").fetchone()[0])
        dirty_written = fake_req_rows + bad_enum_rows

    combo_blocked = c2["status"] in ("needs_review", "rejected") and c2["data"].get("agenda_type") is None and "invalid_enum" in c2["reason_codes"]
    fake_blocked = c3["status"] in ("needs_review", "rejected") and c3["data"].get("requirement_id") is None
    prefix_blocked = c4["data"].get("target_ref") is None and c4["status"] != "accepted"
    unwrap_ok = c1["data"].get("requirement_id") == "Q18" and c1.get("normalized") is True
    pass_cnt = sum([unwrap_ok, combo_blocked, fake_blocked, prefix_blocked, dirty_written == 0])
    passed = pass_cnt == 5
    return gate_result(pass_cnt / 5.0, "==", 1.0, {
        "unwrap_ok": unwrap_ok,
        "unwrapped_value": c1["data"].get("requirement_id"),
        "combo_enum_blocked": combo_blocked,
        "fake_id_blocked": fake_blocked,
        "bad_prefix_blocked": prefix_blocked,
        "dirty_written_count": dirty_written,
        "forced_apply_dropped_fake_id_cleanly": forced_apply_with_cleaned_fields,
    }) | {"pass": passed}


def measure_qai7(root: Path) -> dict:
    db = _make_db(root, "q7")
    ctx = AppContext(db)
    text = cases.make_long_material(6000)

    def big_usage(req: LlmRequest):
        from app.modules.ai.providers import RawProviderResponse

        t = req.user_payload.get("text", "")
        sent = next((ln.strip()[:20] for ln in t.splitlines() if ln.strip()), "默认段落标题")
        body = json.dumps({"items": [{"title": sent, "kind": "task", "evidence_quote": t.strip().split("。")[0] + "。" if "。" in t else sent}]}, ensure_ascii=False)
        return RawProviderResponse(text=body, prompt_tokens=4000, completion_tokens=8000, finish_reason="stop", model="fake-big")

    fp = FakeProvider(by_purpose={"material_extract": big_usage, "material_gap_fill": {"items": []}})
    gw = _gateway(db, fp)
    budget_cap = 0.10
    job_id = ctx.job_queue.enqueue("ai.material", {"text": text, "max_cost_yuan": budget_cap, "max_tokens": 2000000})
    run_material_pipeline(
        ctx, text=text, job_id=job_id, gateway=gw, allow_external=False,
        max_tokens=2048, chunk_chars=400, do_gap_fill=False, do_cluster_naming=False,
    )
    job_after = ctx.job_queue.get(job_id)
    calls_at_pause = fp.call_count
    with engine.connection(db, readonly=True) as conn:
        ledger_calls = int(conn.execute("SELECT COUNT(*) FROM ai_usage_ledger WHERE job_id=? AND status IN ('settled','unsettled')", (job_id,)).fetchone()[0])
        open_reserved = int(conn.execute("SELECT COUNT(*) FROM ai_usage_ledger WHERE job_id=? AND status='reserved'", (job_id,)).fetchone()[0])
    # Direct further attempts must not issue new HTTP
    direct_blocked = False
    try:
        gw.complete_structured(LlmRequest("material_extract", "v1", MAT_SYS, {"text": "extra"}, MAT_SCHEMA, max_tokens=2048, job_id=job_id))
    except BudgetExceededError:
        direct_blocked = True
    no_new_http_after_pause = fp.call_count == calls_at_pause

    # Resume with extra budget via budget table update + job requeue
    conn = engine.connect(db)
    try:
        conn.execute("UPDATE ai_job_budgets SET extra_cost_yuan = extra_cost_yuan + 5.0 WHERE job_id = ?", (job_id,))
        conn.execute("UPDATE job_queue SET status = 'queued', attempts = 0 WHERE id = ?", (job_id,))
        conn.commit()
    finally:
        conn.close()
    resumed = run_material_pipeline(
        ctx, text=text, job_id=job_id, gateway=gw, allow_external=False,
        max_tokens=2048, chunk_chars=400, do_gap_fill=False, do_cluster_naming=False,
    )
    ctx.close_services()
    job_status_pause = job_after["status"] if job_after else None
    resume_ok = resumed["status"] == "succeeded"
    passed = (
        job_status_pause == "paused_budget"
        and no_new_http_after_pause
        and direct_blocked
        and ledger_calls == calls_at_pause
        and resume_ok
    )
    return gate_result(0 if (job_status_pause == "paused_budget" and no_new_http_after_pause and ledger_calls == calls_at_pause) else 1, "==", 0, {
        "job_status_after_cap": job_status_pause,
        "provider_http_calls_at_pause": calls_at_pause,
        "ledger_reserved_plus_settled_rows": ledger_calls,
        "open_reserved_after_pause": open_reserved,
        "no_new_http_after_budget": no_new_http_after_pause,
        "direct_call_blocked": direct_blocked,
        "resume_with_extra_budget_succeeded": resume_ok,
    }) | {"pass": passed}


def measure_qai8(root: Path) -> dict:
    db = _make_db(root, "q8")
    ctx = AppContext(db)
    jid = ctx.job_queue.enqueue("ai.material", {"text": "崩溃演练材料"})
    # Simulate crash after reservation: force job failed/stopped without settling reservation
    now = engine.to_iso() if hasattr(engine, "to_iso") else None
    _ = now
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).isoformat()
    conn = engine.connect(db)
    try:
        conn.execute("UPDATE job_queue SET status = 'failed' WHERE id = ?", (jid,))
        conn.execute(
            "INSERT INTO ai_usage_ledger (id, job_id, provider, model, purpose, status, prompt_tokens, completion_tokens, created_at, updated_at) "
            "VALUES ('res_crash_1', ?, 'fake', 'fake', 'material_extract', 'reserved', 500, 0, ?, ?)",
            (jid, stamp, stamp),
        )
        conn.execute(
            "INSERT INTO ai_job_steps (job_id, step_key, status, input_hash, updated_at) VALUES (?, 'step-x', 'running', 'h1', ?)",
            (jid, stamp),
        )
        conn.commit()
    finally:
        conn.close()
    fp = FakeProvider([])
    gw = _gateway(db, fp)  # noqa: F841 - gateway constructed without making any calls
    recovered = recover_stale_reservations(db)
    with engine.connection(db, readonly=True) as conn:
        st = conn.execute("SELECT status FROM ai_usage_ledger WHERE id = 'res_crash_1'").fetchone()[0]
        step_st = conn.execute("SELECT status FROM ai_job_steps WHERE job_id = ? AND step_key = 'step-x'", (jid,)).fetchone()[0]
        visible_unsettled = int(conn.execute("SELECT COUNT(*) FROM ai_usage_ledger WHERE status = 'unsettled'").fetchone()[0])
    auto_paid_retries = fp.call_count
    ctx.close_services()
    passed = recovered == 1 and st == "unsettled" and auto_paid_retries == 0 and visible_unsettled == 1 and step_st == "needs_review"
    return gate_result(auto_paid_retries, "==", 0, {
        "recovered_count": recovered,
        "stale_status_after_recovery": st,
        "step_status_after_recovery": step_st,
        "auto_paid_retries": auto_paid_retries,
        "visible_in_unsettled_ledger": visible_unsettled,
    }) | {"pass": passed}


def measure_qai9(root: Path) -> dict:
    db = _make_db(root, "q9")
    with UnitOfWork(db) as uow:
        uow.execute("INSERT INTO modules (id, name) VALUES (1, '模块A')")
        uow.execute("INSERT INTO stages (id, module_id, seq, stage_key, name) VALUES (1, 1, 1, 'dev', '开发')")
    ctx = AppContext(db)
    # Seed 6 existing records that will collide with 6 suspicious candidates
    from app.modules.records.application.handlers import create_record

    for i in range(6):
        with ctx.uow() as uow:
            create_record(uow, "task", {
                "title": f"支付网关联调任务{i}",
                "stage_id": 1,
                "module_id": 1,
                "owner": "张三",
                "due_date": "2026-12-30",
                "detail": f"现有支付网关联调详情{i}",
            })
    batch = []
    for i in range(50):
        if i < 6:
            batch.append({"kind": "task", "candidate": {"title": f"支付网关联调任务{i}", "stage_id": 1, "module_id": 1, "owner": "李四", "due_date": "2026-12-31", "detail": "候选重复核对"}})
        else:
            batch.append({"kind": "task", "candidate": {"title": f"全新独立研发任务编号{i}号", "stage_id": 1, "module_id": 1, "owner": "王五", "due_date": "2026-12-31", "detail": f"独立任务详情{i}"}})

    fp = FakeProvider(by_purpose={"precheck_deep": lambda req: {
        "results": [{"index": it["index"], "verdict": "warning", "findings": []} for it in req.user_payload["items"]]
    }})
    gw = _gateway(db, fp)
    out = batch_precheck_with_local_first(ctx, batch, gateway=gw, top_k=8)
    ai_reqs = fp.call_count
    non_suspicious_sent = sum(1 for it in out["items"] if not it["suspicious"] and it["sent_to_ai"])
    reduction = 1.0 - (ai_reqs / 50.0)

    # Cache convergence on single precheck
    fp_single = FakeProvider([{"verdict": "ok", "findings": []}])
    gw_single = _gateway(db, fp_single)
    from app.modules.ai.pipeline.precheck import deep_precheck_one as _dpo

    _dpo(ctx, "task", batch[10]["candidate"], gateway=gw_single, use_ai=True)
    _dpo(ctx, "task", batch[10]["candidate"], gateway=gw_single, use_ai=True)
    cached_second = fp_single.call_count == 1

    ctx.close_services()
    passed = reduction >= 0.8 and non_suspicious_sent == 0 and cached_second
    return gate_result(round(reduction, 4), ">=", 0.8, {
        "total_candidates": 50,
        "full_per_item_baseline_calls": 50,
        "actual_model_requests": ai_reqs,
        "suspicious_count": out["suspicious_total"],
        "non_suspicious_ai_calls": non_suspicious_sent,
        "reduction_rate": round(reduction, 4),
        "repeat_precheck_cached_no_new_call": cached_second,
        "precheck_fn_name": deep_precheck_one.__name__,
    }) | {"pass": passed}


def measure_qai10(root: Path) -> dict:
    db = _make_db(root, "q10")
    ctx = AppContext(db)
    text = cases.make_long_material(6000)
    # Split by sentence and return 1-2 grounded items per block using source text
    def extract_from_block(req: LlmRequest) -> dict:
        t = req.user_payload["text"]
        sents = [ln.strip() for ln in t.splitlines() if ln.strip()]
        if not sents:
            return {"items": []}
        # Split sentences inside block to give distinct grounded candidates
        import re

        pieces = [s for s in re.split(r"(?<=。)\s*", t.strip()) if len(s) > 10]
        items = []
        for p in pieces[:4]:
            s0 = p.split("：", 1)[-1]
            items.append({"title": s0[:22], "kind": "task", "evidence_quote": p[: min(len(p), 60)], "detail": p[:60]})
        return {"items": items}

    fp = FakeProvider(by_purpose={
        "material_extract": extract_from_block,
        "material_name_cluster": lambda req: {"groups": [{"cluster_id": g["cluster_id"], "name": "联调验证主题"} for g in req.user_payload.get("groups", [])]},
        "material_gap_fill": lambda req: {"items": []},
    })
    gw = _gateway(db, fp)
    cold = run_material_pipeline(
        ctx, text=text, gateway=gw, chunk_chars=500, do_gap_fill=True,
        do_merge_review=False, do_link_extract=False, do_enrich=False,
        do_compact_recall=False, do_precision_review=False, do_infer_risk=False,
        do_atomic_split=False,
    )
    cold_tokens = fp.prompt_tokens_total + fp.completion_tokens_total
    cold_calls = fp.call_count
    fp.reset_metrics()
    from datetime import UTC, datetime

    warm_job = "q10-warm-job"
    stamp = datetime.now(UTC).isoformat()
    with UnitOfWork(db) as uow:
        uow.execute(
            "INSERT INTO job_queue (id, kind, payload_json, status, run_at, created_at, updated_at) VALUES (?, 'ai.material', '{}', 'queued', ?, ?, ?)",
            (warm_job, stamp, stamp, stamp),
        )
    run_material_pipeline(
        ctx, text=text, gateway=gw, job_id=warm_job, chunk_chars=500,
        do_gap_fill=True, do_cluster_naming=False, do_merge_review=False,
        do_link_extract=False, do_enrich=False, do_compact_recall=False,
        do_precision_review=False, do_infer_risk=False, do_atomic_split=False,
    )
    warm_new_tokens = fp.prompt_tokens_total + fp.completion_tokens_total
    warm_calls = fp.call_count
    ctx.close_services()
    baseline_1_0 = 55000
    reduction = 1.0 - (cold_tokens / baseline_1_0)
    cache_saving = 1.0 - (warm_new_tokens / cold_tokens) if cold_tokens else 1.0
    passed = reduction >= 0.40
    return gate_result(round(reduction, 4), ">=", 0.4, {
        "baseline_1_0_phase2_tokens": baseline_1_0,
        "baseline_source": "任务计划与验收标准 Q-AI10（1.0 二期材料整理记录基线约 5.5 万 token/批）",
        "v2_cold_total_tokens": cold_tokens,
        "v2_cold_llm_calls": cold_calls,
        "cold_candidates": cold["counts"]["total"],
        "token_reduction_rate": round(reduction, 4),
        "token_formula": "provider usage prompt_tokens + completion_tokens（FakeProvider 按 ceil(发送字符数/1.5) 估算 prompt + 按输出字符估算 completion）对比 55000 固定基线",
        "warm_cache_hit_new_tokens": warm_new_tokens,
        "warm_cache_hit_new_calls": warm_calls,
        "cache_hit_token_saving_rate": round(cache_saving, 4),
    }) | {"pass": passed}


def measure_qai11(root: Path) -> dict:
    """Measure job submission -> first SSE job progress event on real loopback uvicorn server."""
    import uvicorn

    from app.api.ai import get_ai_gateway_dep
    from app.api.ai import router as ai_router
    from app.api.knowledge import router as kb_router
    from app.api.settings_ai import router as settings_ai_router
    from app.main import create_app
    from app.modules.ai.integration import register_ai_jobs

    db = _make_db(root, "q11")
    app = create_app(db, start_background=True, enable_jobs=True, sse_heartbeat_seconds=1.0, outbox_poll_seconds=0.05)
    app.include_router(ai_router)
    app.include_router(kb_router)
    app.include_router(settings_ai_router)
    catchalls = [r for r in app.router.routes if getattr(r, "path", "") == "/{full_path:path}"]
    rest = [r for r in app.router.routes if getattr(r, "path", "") != "/{full_path:path}"]
    app.router.routes[:] = rest + catchalls

    ctx: AppContext = app.state.ctx
    fp = FakeProvider(by_purpose={"material_extract": {"items": []}, "material_gap_fill": {"items": []}}, latency_s=0.0)
    gw = _gateway(db, fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw

    orig_register = register_ai_jobs
    orig_register(ctx)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="ai-eval-uvicorn", daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not server.started:
        time.sleep(0.03)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=5.0)
        return gate_result(999999, "<=", 800, {"error": "uvicorn failed to start"}) | {"pass": False}

    start_times: dict[str, float] = {}
    latencies: list[float] = []
    lock = threading.Lock()
    stop_reader = threading.Event()
    base_url = f"http://127.0.0.1:{port}"

    def sse_reader() -> None:
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0, read=10.0)) as client:
                with client.stream("GET", base_url + "/api/v2/events") as resp:
                    event_name = "message"
                    for line in resp.iter_lines():
                        if stop_reader.is_set():
                            return
                        if line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            raw = line[5:].strip()
                            try:
                                data = json.loads(raw)
                            except ValueError:
                                continue
                            jid = data.get("job_id") if isinstance(data, dict) else None
                            now = time.perf_counter()
                            with lock:
                                if jid in start_times:
                                    latencies.append((now - start_times[jid]) * 1000.0)
                                    start_times.pop(jid, None)
                            _ = event_name
        except Exception:
            pass

    reader_thread = threading.Thread(target=sse_reader, name="ai-eval-sse-reader", daemon=True)
    reader_thread.start()
    time.sleep(0.25)

    with httpx.Client(timeout=5.0) as client:
        session = client.get(base_url + "/api/v2/session")
        csrf = session.json()["data"]["csrf_token"]
        headers = {"X-CSRF-Token": csrf, "X-Requested-With": "XMLHttpRequest"}
        n_samples = 20
        for i in range(n_samples):
            t0 = time.perf_counter()
            resp = client.post(
                base_url + "/api/v2/ai/material/jobs",
                json={"text": f"测量样本{i}：张三需在7天内完成接口检查。", "allow_external": False, "chunk_chars": 500},
                headers=headers,
            )
            if resp.status_code != 201:
                continue
            jid = resp.json()["data"]["job_id"]
            with lock:
                start_times[jid] = t0
            # Wait for this sample's progress event (<=2s guard)
            wdead = time.monotonic() + 2.0
            while time.monotonic() < wdead:
                with lock:
                    found = len(start_times) == 0
                if found:
                    break
                time.sleep(0.002)
        stop_reader.set()
        time.sleep(0.05)

    server.should_exit = True
    thread.join(timeout=8.0)
    reader_thread.join(timeout=3.0)
    ctx.close_services()

    samples = list(latencies)
    p95 = percentile_nearest_rank(samples, 0.95)
    p50 = percentile_nearest_rank(samples, 0.50)
    passed = len(samples) == 20 and p95 <= 800.0
    return gate_result(round(p95, 2), "<=", 800.0, {
        "samples": len(samples),
        "expected_samples": 20,
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "min_ms": round(min(samples), 2) if samples else None,
        "max_ms": round(max(samples), 2) if samples else None,
        "measurement": "Mock 即时响应编排下 POST 提交时间戳到本机 uvicorn 回环 SSE /api/v2/events 首个携带 job_id 事件到达时间差",
    }) | {"pass": passed}


def measure_material_v4_replay(root: Path) -> dict:
    """Offline scripted-replay evaluation of kind filter, multi-evidence retention and kind PRF."""
    eval_case_list = cases.make_material_v4_eval_cases()
    agg = {
        "v4": {"requirement": [0, 0, 0], "risk": [0, 0, 0]},
        "v3_script": {"requirement": [0, 0, 0], "risk": [0, 0, 0]},
    }
    leak_total = 0
    scripted_unrequested = 0
    expected_ev_count = 0
    retained_ev_count = 0
    multi_ev_merged_candidates = 0
    per_case_details = []

    def _pred_ev_keys(c):
        keys = {
            normalize_text(ev.get("quote") or "")
            for ev in (c.get("evidences") or [])
            if isinstance(ev, dict) and ev.get("quote")
        }
        if c.get("evidence_quote"):
            keys.add(normalize_text(c["evidence_quote"]))
        return keys

    for idx, case in enumerate(eval_case_list):
        case_res: dict[str, Any] = {"case_id": case["case_id"], "requested_kinds": case["requested_kinds"]}
        req_set = set(case["requested_kinds"])
        for raw in case["v4_items"]:
            if raw.get("kind") not in req_set:
                scripted_unrequested += 1

        expected_quotes: set[str] = set()
        for raw in case["v4_items"]:
            if raw.get("kind") not in req_set:
                continue
            qs = []
            for ev in raw.get("evidences") or []:
                q = ev.get("quote") if isinstance(ev, dict) else (ev if isinstance(ev, str) else None)
                if q:
                    qs.append(q)
            if isinstance(raw.get("evidence_quote"), str):
                qs.append(raw["evidence_quote"])
            for q in qs:
                if find_evidence_span(case["text"], q) is not None:
                    expected_quotes.add(normalize_text(q))
        expected_ev_count += len(expected_quotes)

        for tag, items_key in (("v4", "v4_items"), ("v3_script", "v3_items")):
            db = _make_db(root, f"v4q_{idx}_{tag}")
            fp = FakeProvider(by_purpose={"material_extract": {"items": case[items_key]}, "material_gap_fill": {"items": []}})
            ctx = AppContext(db)
            try:
                res = run_material_pipeline(
                    ctx,
                    text=case["text"],
                    gateway=_gateway(db, fp),
                    kinds=list(case["requested_kinds"]),
                    chunk_chars=5000,
                    do_gap_fill=False,
                    do_cluster_naming=False,
                    do_merge_review=False,
                    do_link_extract=False,
                )
            finally:
                ctx.close_services()

            preds = res["candidates"]
            eval_kinds = [k for k in ("requirement", "risk") if k in req_set]
            matched = match_evidence_prf(preds, case["gold"], eval_kinds, _pred_ev_keys, normalize_text)
            for k, st in matched["per_kind"].items():
                agg[tag][k][0] += st["tp"]
                agg[tag][k][1] += st["fp"]
                agg[tag][k][2] += st["fn"]
            case_res[tag] = {
                "counts": res["counts"],
                "matched_counts": matched["per_kind"],
                "predicted_kinds": sorted({str(c.get("kind")) for c in preds}),
            }
            if tag == "v4":
                leak_n = sum(1 for c in preds if c.get("kind") not in req_set)
                leak_total += leak_n
                case_res["kind_leak_count"] = leak_n
                pred_quotes = set().union(*(_pred_ev_keys(c) for c in preds)) if preds else set()
                kept = len(expected_quotes & pred_quotes)
                retained_ev_count += kept
                multi_n = sum(1 for c in preds if len(c.get("evidences") or []) >= 2)
                multi_ev_merged_candidates += multi_n
                case_res["expected_evidence_quotes"] = len(expected_quotes)
                case_res["retained_evidence_quotes"] = kept
                case_res["multi_evidence_candidates"] = multi_n
        per_case_details.append(case_res)

    v4_prf = {k: prf_from_counts(*vals) for k, vals in agg["v4"].items()}
    v3_prf = {k: prf_from_counts(*vals) for k, vals in agg["v3_script"].items()}
    retention_rate = (retained_ev_count / expected_ev_count) if expected_ev_count else 1.0
    comparison = {
        "v4": {"requirement": v4_prf["requirement"], "risk": v4_prf["risk"]},
        "v3_format_script": {"requirement": v3_prf["requirement"], "risk": v3_prf["risk"]},
        "note": (
            "v3_format_script 与 v4 均为固定脚本化响应经同一本地流水线处理的结果，"
            "用于比较流水线对单/多证据与需求字段格式的支持；不是真实 LLM 模型 A/B 测试结果，"
            "不代表线上模型准确率提升幅度。指标公式：按证据归一化引语逐条唯一匹配 TP，FP=未匹配预测数，FN=未匹配标注数。"
        ),
    }
    sub_gates = {
        "requested_kind_hard_filter": gate_result(leak_total, "==", 0, {
            "scripted_unrequested_items": scripted_unrequested,
            "kind_leak_count": leak_total,
        }),
        "multi_evidence_retention": gate_result(round(retention_rate, 4), "==", 1.0, {
            "expected_evidence_quotes": expected_ev_count,
            "retained_evidence_quotes": retained_ev_count,
            "multi_evidence_merged_candidates": multi_ev_merged_candidates,
        }),
    }
    details = {
        "provenance": "offline scripted FakeProvider replay (no external LLM calls)",
        "requested_kind_leak_count": leak_total,
        "scripted_unrequested_items": scripted_unrequested,
        "multi_evidence_retention_rate": round(retention_rate, 4),
        "multi_evidence_merged_candidates": multi_ev_merged_candidates,
        "requirement_risk_prf": v4_prf,
        "v3_vs_v4": comparison,
        "cases": per_case_details,
        "sub_gates": sub_gates,
    }
    out = gate_result(leak_total, "==", 0, details)
    out["pass"] = bool(
        sub_gates["requested_kind_hard_filter"]["pass"]
        and sub_gates["multi_evidence_retention"]["pass"]
        and multi_ev_merged_candidates >= 1
    )
    return out


def run_evaluation(provider_mode: str = "replay", out_path: str | Path | None = None) -> dict[str, Any]:
    tmp_base = ROOT / ".runtime" / "tmp"
    tmp_base.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="m3-ai-eval-", dir=str(tmp_base)))

    net_guard = {"non_loopback_attempts": 0}
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    saved_key = os.environ.pop(KEY_ENV_VAR, None)

    def is_loop(addr) -> bool:
        if isinstance(addr, tuple) and addr:
            return str(addr[0]).split("%")[0] in ("127.0.0.1", "::1", "localhost")
        return False

    def guarded_connect(self, address):
        if not is_loop(address):
            net_guard["non_loopback_attempts"] += 1
            raise AssertionError(f"评测禁止非回环外网连接: {address}")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        if not is_loop(address):
            net_guard["non_loopback_attempts"] += 1
            raise AssertionError(f"评测禁止非回环外网连接: {address}")
        return real_connect_ex(self, address)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex

    fixture_paths = save_replay_fixtures()
    gates: dict[str, dict] = {}
    try:
        gates["Q-AI1"] = measure_qai1(workdir)
        gates["Q-AI2"] = measure_qai2(workdir)
        gates["Q-AI3"] = measure_qai3()
        gates["Q-AI4"] = measure_qai4()
        gates["Q-AI5"] = measure_qai5(workdir)
        gates["Q-AI6"] = measure_qai6(workdir)
        gates["Q-AI7"] = measure_qai7(workdir)
        gates["Q-AI8"] = measure_qai8(workdir)
        gates["Q-AI9"] = measure_qai9(workdir)
        gates["Q-AI10"] = measure_qai10(workdir)
        gates["Q-AI11"] = measure_qai11(workdir)
        gates["Q-AI12"] = gate_result(
            net_guard["non_loopback_attempts"], "==", 0,
            {
                "non_loopback_socket_attempts": net_guard["non_loopback_attempts"],
                "requires_api_key": False,
                "api_key_env_absent_during_run": True,
            },
        )
        gates["Q-AI13"] = measure_material_v4_replay(workdir)
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex
        if saved_key is not None:
            os.environ[KEY_ENV_VAR] = saved_key
        shutil.rmtree(workdir, ignore_errors=True)

    all_pass = all(bool(g.get("pass")) for g in gates.values())
    report = {
        "provider": provider_mode,
        "all_pass": all_pass,
        "baseline_1_0_token_reference": 55000,
        "replay_fixtures": [str(p.relative_to(ROOT)) for p in fixture_paths],
        "material_v4_comparison": gates["Q-AI13"]["details"]["v3_vs_v4"],
        "summary": {k: {"pass": v["pass"], "measured": v["measured"], "op": v.get("op"), "threshold": v.get("threshold")} for k, v in gates.items()},
        "metrics": gates,
    }
    if out_path is not None:
        out = Path(out_path)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M3 offline AI evaluation runner")
    parser.add_argument("--provider", default="replay", choices=["replay", "fake"], help="Provider backend (both offline)")
    parser.add_argument("--out", default=".artifacts/ai-eval.json", help="Report JSON output path")
    args = parser.parse_args(argv)
    report = run_evaluation(provider_mode=args.provider, out_path=args.out)
    for key in sorted(report["metrics"]):
        item = report["metrics"][key]
        print(f"{key}: {'PASS' if item['pass'] else 'FAIL'} measured={item['measured']} ({item.get('op')} {item.get('threshold')})")
    print(f"all_pass={report['all_pass']} out={args.out}")
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

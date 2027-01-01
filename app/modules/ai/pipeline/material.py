"""Material pipeline entry point, version routing and stage orchestration."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.adjudicator import KINDS as EXTRACT_KINDS
from app.modules.ai.adjudicator import (
    counts_by_status,
    load_whitelist,
)
from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import sha256_hex
from app.modules.ai.material_history import record_analysis
from app.modules.ai.material_links import extract_material_links_with_llm
from app.modules.ai.material_risk import infer_material_risks
from app.modules.ai.material_v5 import (
    EXTRACT_RELEVANCE_CATEGORIES,
    RELEVANCE_CATEGORIES,
    apply_chunk_relevance,
    apply_semantic_merge_review,
    deduplicate_candidates,
    deduplicate_with_stats,
    deterministic_dedup,
    enrich_candidates,
    evidence_or_fact_related,
    has_high_signal,
    normalize_document_type,
    normalize_extraction_mode,
    normalize_relevance_policy,
    rule_classify_chunk,
    select_compact_recall_chunks,
    triage_document,
)
from app.modules.ai.pipeline.material_batches import (
    _atomic_split_batches,
    _enrich_batches,
    _precision_review_batches,
    _relevance_llm_labels,
)
from app.modules.ai.pipeline.material_candidates import (
    SPLIT_SIMILARITY_THRESHOLD,
    _adjudicate_batch,
    _candidate_fact_key,
    apply_merge_review,
    assign_clusters,
    canonical_key,
    compose_risk_description,
    merge_canonical,
    normalize_title_key,
    prepare_candidate_for_apply,
    title_similarity,
)
from app.modules.ai.pipeline.material_chunks import (
    Chunk,
    chunk_material,
    find_uncovered_spans,
    split_in_half_with_pos,
)
from app.modules.ai.pipeline.material_extraction import (
    DEFAULT_MAX_TOKENS,
    MAX_TOKENS_CAP,
    ExtractionSession,
)
from app.modules.ai.pipeline.material_steps import (
    _prepare_budget_row,
    _save_job_result_json,
    emit_job_progress,
)
from app.modules.ai.precision_rules import apply_precision_rules
from app.modules.ai.prompts import (
    material_extract,
    material_gap_fill,
    material_merge_review,
    material_name_cluster,
)
from app.platform.db import engine

__all__ = [
    "emit_job_progress", "split_in_half_with_pos", "find_uncovered_spans", "canonical_key",
    "normalize_title_key", "title_similarity", "prepare_candidate_for_apply", "compose_risk_description",
    "DEFAULT_MAX_TOKENS", "MAX_TOKENS_CAP", "SPLIT_SIMILARITY_THRESHOLD",
    "Chunk", "chunk_material", "run_material_pipeline", "merge_canonical", "assign_clusters",
    "apply_merge_review", "deterministic_dedup", "deduplicate_candidates", "enrich_candidates",
    "triage_document", "apply_chunk_relevance", "select_compact_recall_chunks", "rule_classify_chunk", "has_high_signal",
    "RELEVANCE_CATEGORIES", "EXTRACT_RELEVANCE_CATEGORIES",
]


@record_analysis
def run_material_pipeline(
    ctx: Any,
    *,
    text: str,
    job_id: str | None = None,
    gateway: AiGateway | None = None,
    allow_external: bool = False,
    kinds: list[str] | None = None,
    module_id: int | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    chunk_chars: int = 1200,
    cancel_event: Any = None,
    timeout_s: float = 60.0,
    do_gap_fill: bool | None = None,
    do_compact_recall: bool | None = None,
    recall_coverage_threshold: float = 0.35,
    do_precision_review: bool | None = None,
    precision_batch_size: int = 8,
    do_atomic_split: bool | None = None,
    atomic_batch_size: int = 4,
    do_cluster_naming: bool = True,
    do_merge_review: bool = True,
    do_link_extract: bool = True,
    extraction_mode: str = "balanced",
    relevance_policy: str = "advisory",
    document_type: str | None = None,
    force_extract: bool = False,
    do_infer_risk: bool = False,
    prompt_version: str | None = None,
    do_enrich: bool = True,
    relevance_batch_size: int = 8,
    enrich_batch_size: int = 5,
    on_progress: Callable[[float, str], None] | None = None,
    **extra_options: Any,
) -> dict[str, Any]:
    from app.modules.ai.gateway import get_ai_gateway

    atomic_split_policy = str(extra_options.pop("atomic_split_policy", "selective") or "selective")
    atomic_max_parents = int(extra_options.pop("atomic_max_parents", 8) or 8)
    raw_precision_rules = extra_options.pop("do_precision_rules", None)
    do_precision_rules = bool(raw_precision_rules) if type(raw_precision_rules) is bool else None

    db_path = Path(ctx.db_path)
    gateway = gateway or get_ai_gateway(ctx)
    job_id = job_id or "adhoc-" + uuid.uuid4().hex[:12]
    from app.modules.ai.prompts import material_events
    use_events = material_events.enabled(
        text, pipeline_version=extra_options.get("pipeline_version", "v11"),
        extraction_mode=extraction_mode, prompt_version=prompt_version, do_infer_risk=do_infer_risk,
    )
    legacy_v4_prompt = str(prompt_version or "") in ("v4", material_extract.V4_PROMPT_VERSION)
    prompt_version = material_extract.V4_PROMPT_VERSION if legacy_v4_prompt else material_extract.PROMPT_VERSION
    schema = material_extract.V4_SCHEMA if legacy_v4_prompt else material_extract.SCHEMA
    requested_kinds = list(
        dict.fromkeys(
            k for k in (kinds if kinds is not None else list(EXTRACT_KINDS)) if k in EXTRACT_KINDS
        )
    )

    with engine.connection(db_path, readonly=True) as conn:
        whitelist = load_whitelist(conn)
        module_name = None
        if module_id is not None:
            row = conn.execute("SELECT name FROM modules WHERE id = ?", (module_id,)).fetchone()
            module_name = row[0] if row else None

    def precheck_fn(kind: str, data: dict) -> dict:
        from app.modules.records.application.precheck_local import precheck_import

        candidate = {k: v for k, v in data.items() if v is not None}
        if kind == "task":
            candidate["detail"] = candidate.get("detail") or candidate.get("title") or ""
            if not candidate.get("owner") or not candidate.get("due_date"):
                candidate["need_info"] = 1
        elif kind == "risk":
            candidate["desc"] = candidate.get("desc") or candidate.get("description") or candidate.get("title") or ""
        return precheck_import(db_path, kind, candidate)

    mode = normalize_extraction_mode(extraction_mode)
    relevance_policy = normalize_relevance_policy(relevance_policy)
    if document_type not in (None, "") and normalize_document_type(document_type) is None:
        raise ValueError(f"不支持的 document_type: {document_type!r}")
    triage_info = triage_document(
        text, document_type, force_extract=bool(force_extract), extraction_mode=mode,
    )
    doc_type_code = triage_info["document_type"]
    gap_fill_enabled = bool(do_gap_fill) if do_gap_fill is not None else (mode == "high_recall" or legacy_v4_prompt)
    force_keep_chunks = legacy_v4_prompt or mode == "high_recall" or bool(force_extract) or bool(triage_info["explicit_non_knowledge_override"])

    chunks = chunk_material(text, max_chars=chunk_chars, hard_limit=extra_options.get("pipeline_version") == "layered")
    relevance_context_by_chunk: dict[int, dict[str, Any]] = {}
    stats: dict[str, Any] = {"truncations": 0, "resplits": 0, "boosted_retries": 0, "chunks_done": 0}
    failed_chunks: list[dict[str, Any]] = []
    budget_state = {"paused": False, "details": None}

    def check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            from app.platform.jobs.runner import JobCancelled

            raise JobCancelled()

    version = extra_options.get("pipeline_version", "v11")
    if version == "layered":
        from app.modules.ai.pipeline.layered import run_layered

        return run_layered(
            db_path=db_path, gateway=gateway, job_id=job_id, text=text, chunks=chunks,
            allow_external=allow_external, kinds=requested_kinds, module_id=module_id,
            triage=triage_info, mode=mode, whitelist=whitelist, precheck=precheck_fn,
            max_tokens=max_tokens, timeout_s=timeout_s, check_cancel=check_cancel,
            gap=do_gap_fill is not False, review=do_precision_review is not False,
            full_review=extra_options.get("full_review", len(chunks) > 1),
            infer=do_infer_risk, links=do_link_extract, on_progress=on_progress,
        )
    if version != "v11":
        raise ValueError("不支持的材料分析版本")

    if use_events and triage_info["extract_enabled"]:
        from app.modules.ai.material_events import extract

        started = time.perf_counter()
        result = extract(
            db_path=db_path, gateway=gateway, job_id=job_id, text=text, kinds=requested_kinds,
            module=module_id, whitelist=whitelist, precheck=precheck_fn, timeout_s=timeout_s,
            allow_external=allow_external, check_cancel=check_cancel, on_progress=on_progress,
            links=do_link_extract,
        )
        result.update(status="succeeded", job_id=job_id, prompt_version=material_events.VERSION,
                      extraction_mode=mode, relevance_policy=relevance_policy, document_type=doc_type_code,
                      triage=triage_info, text=text, text_hash=sha256_hex(text), requested_kinds=requested_kinds,
                      elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
        if not job_id.startswith("adhoc-"):
            _save_job_result_json(db_path, job_id, result)
        return result

    started = time.perf_counter()
    check_cancel()
    if on_progress:
        on_progress(0.02, f"开始解析材料，共 {len(chunks)} 个分块")

    if job_id and not job_id.startswith("adhoc-"):
        _prepare_budget_row(db_path, job_id)

    relevance_info: dict[str, Any]
    selected_chunks: list[Chunk] = []
    if (triage_info["extract_enabled"] or legacy_v4_prompt) and not budget_state["paused"]:
        labels: dict[int, Any] = {}
        strict_relevance = mode == "balanced" and relevance_policy == "strict" and not force_keep_chunks
        rel_run_info: dict[str, Any] = {
            "attempted": strict_relevance, "batches": 0,
            "llm_calls": 0, "failed_batches": 0, "retries": 0,
        }
        if strict_relevance:
            labels, rel_run_info = _relevance_llm_labels(
                chunks, gateway=gateway, job_id=job_id, timeout_s=timeout_s,
                allow_external=allow_external, batch_size=relevance_batch_size,
                budget_state=budget_state,
            )
        selected_chunks, rel_filter_info = apply_chunk_relevance(
            chunks, labels, extraction_mode=mode, force_keep=force_keep_chunks,
            relevance_policy=relevance_policy,
        )
        relevance_info = {**rel_run_info, **rel_filter_info}
        relevance_info["batches"] = rel_run_info.get("batches", 0)
        relevance_info["llm_calls"] = rel_run_info.get("llm_calls", 0)
        relevance_info["failed_batches"] = rel_run_info.get("failed_batches", 0)
        relevance_info["errors"] = rel_run_info.get("errors", [])
        if budget_state["paused"]:
            selected_chunks = selected_chunks or chunks
    else:
        relevance_info = {
            "policy": relevance_policy, "relevance_policy": relevance_policy,
            "advisory": relevance_policy == "advisory" and mode == "balanced", "advisory_kept": 0,
            "enabled": False, "skipped": True, "skip_reason": triage_info["skip_reason"],
            "total": len(chunks), "kept": 0, "filtered_out": 0, "categories": {}, "chunks": [],
            "unclassified_kept": 0, "retries": 0, "incomplete": 0, "llm_calls": 0,
        }

    for entry in relevance_info.get("chunks") or []:
        hint: dict[str, Any] = {}
        if entry.get("categories"):
            hint["categories"] = list(entry["categories"])
        if entry.get("project_item_present") is not None:
            hint["project_item_present"] = entry["project_item_present"]
        if entry.get("confidence") is not None:
            hint["confidence"] = entry["confidence"]
        if hint and isinstance(entry.get("chunk_index"), int):
            relevance_context_by_chunk[entry["chunk_index"]] = hint

    extraction = ExtractionSession(
        db_path=db_path, job_id=job_id, gateway=gateway, check_cancel=check_cancel,
        on_progress=on_progress, budget_state=budget_state, stats=stats, failed_chunks=failed_chunks,
        whitelist=whitelist, precheck_fn=precheck_fn, requested_kinds=requested_kinds,
        module_id=module_id, module_name=module_name, mode=mode, doc_type_code=doc_type_code,
        relevance_policy=relevance_policy, relevance_context_by_chunk=relevance_context_by_chunk,
        triage_info=triage_info, schema=schema, prompt_version=prompt_version,
        legacy_v4_prompt=legacy_v4_prompt, max_tokens=max_tokens, timeout_s=timeout_s,
        allow_external=allow_external,
    )
    stats["chunks_selected"] = len(selected_chunks)
    candidates_raw = (
        asyncio.run(extraction.run_all(selected_chunks)) if not _has_running_loop() else _run_coro_sync(extraction.run_all(selected_chunks))
    ) if selected_chunks and not budget_state["paused"] else []

    check_cancel()
    if on_progress:
        on_progress(0.88, "候选合并与聚类中")

    kind_kept = [
        c for c in candidates_raw
        if not c.get("filtered_out") and (c.get("kind") is None or c.get("kind") in requested_kinds)
    ]
    non_rejected = [c for c in kind_kept if c.get("status") != "rejected"]
    rejected_cands = [c for c in kind_kept if c.get("status") == "rejected"]

    default_compact_recall = mode == "balanced" and not legacy_v4_prompt
    compact_recall_requested = bool(do_compact_recall) if do_compact_recall is not None else default_compact_recall
    compact_recall_active = (
        compact_recall_requested and mode == "balanced" and not legacy_v4_prompt
        and bool(triage_info["extract_enabled"]) and not budget_state["paused"]
    )
    recall_info: dict[str, Any] = {
        "enabled": compact_recall_active, "selected": 0,
        "skipped": len(chunks) if compact_recall_active else len(selected_chunks or chunks),
        "llm_calls": 0, "added": 0, "after_dedup": 0, "raw_added": 0, "total_after_dedup": 0,
        "truncations": 0, "failed_chunks": 0, "invalid_evidence": 0, "cache_hits": 0,
        "retries": 0, "retry_errors": 0, "errors": {}, "failures": [], "concurrency": 2,
        "coverage_threshold": float(recall_coverage_threshold),
    }
    if not compact_recall_active:
        recall_info["skip_reason"] = (
            "disabled" if not compact_recall_requested else
            ("budget_paused" if budget_state["paused"] else "triage_or_mode")
        )

    base_non_rejected = non_rejected
    recall_added_pool: list[dict[str, Any]] = []
    if compact_recall_active:
        recall_chunks, sel_info = select_compact_recall_chunks(
            selected_chunks, base_non_rejected, coverage_threshold=float(recall_coverage_threshold),
        )
        recall_info.update({
            "selected": sel_info["selected"], "skipped": sel_info["skipped"],
            "coverage_threshold": sel_info["coverage_threshold"], "chunks": sel_info["chunks"],
        })
        existing_by_chunk: dict[int, list[dict[str, Any]]] = {}
        for c in base_non_rejected:
            if isinstance(c.get("chunk_index"), int):
                existing_by_chunk.setdefault(c["chunk_index"], []).append(c)
        if recall_chunks:
            if on_progress:
                on_progress(0.86, f"补漏解析 {len(recall_chunks)} 个低覆盖分块")
            recall_cands, recall_counts = (
                asyncio.run(extraction.run_recall_pass(recall_chunks, existing_by_chunk))
                if not _has_running_loop() else _run_coro_sync(extraction.run_recall_pass(recall_chunks, existing_by_chunk))
            )
            recall_info.update(recall_counts)
            failed_chunks.extend(recall_info.get("failures") or [])
            recall_info["raw_added"] = len(recall_cands)
            recall_added_pool = recall_cands
            non_rejected = base_non_rejected + recall_added_pool

    dedup_input_count = len(non_rejected)
    baseline_pool_count = 0
    if recall_added_pool:
        base_dedup, _base_det = deduplicate_with_stats(base_non_rejected)
        baseline_pool_count = len(merge_canonical(base_dedup))
    deduped, det_stats = deduplicate_with_stats(non_rejected)
    candidates = merge_canonical(deduped)
    recall_info["total_after_dedup"] = len(candidates)
    if compact_recall_active:
        net_added = max(0, len(candidates) - baseline_pool_count) if recall_added_pool else 0
        recall_info["added"] = net_added
        recall_info["after_dedup"] = net_added

    default_atomic_split = mode == "balanced" and not legacy_v4_prompt
    atomic_requested = bool(do_atomic_split) if do_atomic_split is not None else default_atomic_split
    if atomic_split_policy not in ("all", "selective"):
        raise ValueError(f"atomic_split_policy 仅支持 all 或 selective（收到 {atomic_split_policy!r}）")
    atomic_active = (
        atomic_requested and bool(triage_info["extract_enabled"])
        and bool(candidates) and not budget_state["paused"]
    )
    if atomic_active:
        atomic_candidates, atomic_info = _atomic_split_batches(
            candidates, source_text=text, document_type=doc_type_code, whitelist=whitelist,
            precheck_fn=precheck_fn, requested_kinds=requested_kinds, db_path=db_path,
            gateway=gateway, job_id=job_id, timeout_s=timeout_s, allow_external=allow_external,
            batch_size=atomic_batch_size, budget_state=budget_state, check_cancel=check_cancel,
            policy=atomic_split_policy, max_parents=atomic_max_parents,
        )
        atomic_dedup, _atomic_det = deduplicate_with_stats(atomic_candidates)
        candidates = merge_canonical(atomic_dedup)
        atomic_info["after_dedup"] = len(candidates)
    else:
        atomic_info = {
            "enabled": False, "attempted": False, "policy": atomic_split_policy, "atomic_max_parents": atomic_max_parents,
            "reviewed": 0, "split_candidates": 0,
            "atomic_children": 0, "skipped": len(candidates), "errors": 0, "by_reason": {},
            "skipped_by_policy": 0, "skipped_by_cap": 0, "children_filtered": 0, "value_groups": [],
            "groups": [], "after_dedup": len(candidates), "llm_calls": 0, "retries": 0,
            "skip_reason": "disabled" if not atomic_requested else ("budget_paused" if budget_state["paused"] else "triage_or_empty"),
        }

    default_precision_rules = mode == "balanced" and not legacy_v4_prompt
    precision_rules_requested = (
        bool(do_precision_rules) if do_precision_rules is not None else default_precision_rules
    )
    precision_rules_info: dict[str, Any] = {
        "enabled": False, "reviewed": 0, "dropped": 0, "kept": len(candidates),
        "by_reason": {}, "llm_calls": 0,
    }
    precision_rules_active = (
        precision_rules_requested and bool(triage_info["extract_enabled"])
        and not budget_state["paused"]
    )
    if precision_rules_active and candidates:
        precision_rules_kept, precision_rules_dropped, precision_rules_info = apply_precision_rules(candidates)
        rejected_cands.extend(precision_rules_dropped)
        candidates = precision_rules_kept
    elif precision_rules_active:
        precision_rules_info["enabled"] = True
        precision_rules_info["reviewed"] = 0
    else:
        precision_rules_info["skip_reason"] = "disabled" if not precision_rules_requested else "triage_or_budget"

    # Gap fill on high-signal uncovered spans (at most 1 targeted round, only new items, non-blocking on failure)
    gap_fill_info: dict[str, Any] = {"attempted": False, "missing_spans": 0, "added": 0}
    if gap_fill_enabled and not budget_state["paused"] and requested_kinds:
        gaps = find_uncovered_spans(text, candidates)
        if gaps:
            gap_fill_info["attempted"] = True
            gap_fill_info["missing_spans"] = len(gaps)
            try:
                summaries = [
                    {
                        "title": str((c.get("data") or {}).get("title") or c.get("title") or ""),
                        "kind": (c.get("data") or {}).get("kind") or c.get("kind"),
                    }
                    for c in candidates[:80]
                ]
                req = LlmRequest(
                    purpose="material_gap_fill",
                    prompt_version=material_gap_fill.PROMPT_VERSION,
                    system_prompt=material_gap_fill.SYSTEM_PROMPT,
                    user_payload={
                        "missing_spans": gaps,
                        "requested_kinds": requested_kinds,
                        "existing_candidate_summaries": summaries,
                    },
                    response_schema=material_gap_fill.SCHEMA,
                    max_tokens=min(2048, max_tokens),
                    timeout_s=timeout_s,
                    job_id=job_id,
                    step_key="gap_fill_1",
                    allow_external=allow_external,
                )
                gres = gateway.complete_structured(req)
                graw = (gres.data or {}).get("items") if isinstance(gres.data, dict) else []
                if isinstance(graw, list):
                    raw_gap_items = [
                        x for x in graw
                        if not (isinstance(x, dict) and x.get("origin") == "inferred")
                    ]
                    gcands = _adjudicate_batch(
                        raw_gap_items, text, whitelist, precheck_fn, 0,
                        requested_kinds=requested_kinds,
                        force_explicit_origin=True, document_type=doc_type_code,
                        defer_requester_check=False,
                    )
                    existing_ids = {
                        _candidate_fact_key(c) for c in candidates
                    }
                    existing_canon = {canonical_key(c) for c in candidates}
                    new_gcands: list[dict] = []
                    seen_new: set[tuple] = set()
                    for gc in gcands:
                        if gc.get("status") == "rejected":
                            continue
                        fk = _candidate_fact_key(gc)
                        ck = canonical_key(gc)
                        if fk in existing_ids or ck in existing_canon or fk in seen_new:
                            continue
                        seen_new.add(fk)
                        new_gcands.append(gc)
                    before_n = len(candidates)
                    candidates = merge_canonical(candidates + new_gcands)
                    gap_fill_info["added"] = max(0, len(candidates) - before_n)
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                gap_fill_info["error"] = "BudgetExceededError"
            except Exception as exc:
                gap_fill_info["error"] = type(exc).__name__

    if gap_fill_info["added"]:
        deduped, det_after_gap = deduplicate_with_stats(candidates)
        candidates = merge_canonical(deduped)
        det_stats["after_gap_after"] = len(candidates)
        det_stats["conflicts"] = max(int(det_stats.get("conflicts") or 0), int(det_after_gap.get("conflicts") or 0))
    cluster_map = assign_clusters(candidates)
    merge_review_info: dict[str, Any] = {
        "triggered_groups": len(cluster_map), "attempted": False, "applied": 0,
        "duplicates": 0, "related": 0, "conflicts": 0, "ignored": 0,
        "merged": 0, "merged_groups": 0, "before": len(candidates), "after": len(candidates),
        "reduction": 0.0, "reduction_ratio": 0.0,
        "evidence_groups": sum(
            1 for members in cluster_map.values()
            if any(evidence_or_fact_related(candidates[i], candidates[j]) for pos, i in enumerate(members) for j in members[pos + 1:])
        ),
    }
    if do_merge_review and cluster_map and not budget_state["paused"]:
        try:
            groups_payload = [
                {
                    "cluster_id": cid,
                    "candidates": [
                        {
                            "candidate_id": candidates[i].get("candidate_id"),
                            "kind": (candidates[i].get("data") or {}).get("kind") or candidates[i].get("kind"),
                            "title": str((candidates[i].get("data") or {}).get("title") or candidates[i].get("title") or ""),
                            "owner": (candidates[i].get("data") or {}).get("owner"),
                            "due_date": (candidates[i].get("data") or {}).get("due_date"),
                            "status": (candidates[i].get("data") or {}).get("status"),
                            "priority": (candidates[i].get("data") or {}).get("priority"),
                            "evidences": [
                                {"quote": ev.get("quote"), "start": ev.get("start"), "end": ev.get("end")}
                                for ev in (candidates[i].get("evidences") or [])[:6]
                                if isinstance(ev, dict)
                            ],
                            "detail": str(
                                (candidates[i].get("data") or {}).get("detail")
                                or (candidates[i].get("data") or {}).get("desc")
                                or (candidates[i].get("data") or {}).get("statement")
                                or ""
                            )[:160],
                        }
                        for i in members[:10]
                    ],
                }
                for cid, members in list(cluster_map.items())[:20]
                if len(members) >= 2
            ]
            if groups_payload:
                merge_review_info["attempted"] = True
                mreq = LlmRequest(
                    purpose="material_merge_review",
                    prompt_version=material_merge_review.PROMPT_VERSION,
                    system_prompt=material_merge_review.SYSTEM_PROMPT,
                    user_payload={"groups": groups_payload},
                    response_schema=material_merge_review.SCHEMA,
                    max_tokens=min(1536, max_tokens),
                    timeout_s=min(20.0, timeout_s),
                    job_id=job_id,
                    step_key="merge_review_v5_1",
                    allow_external=allow_external,
                )
                mres = gateway.complete_structured(mreq)
                candidates, applied_info = apply_semantic_merge_review(candidates, cluster_map, mres.data)
                merge_review_info.update(applied_info)
                merge_review_info["triggered_groups"] = len(groups_payload)
                merge_review_info["attempted"] = True
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            merge_review_info["error"] = "BudgetExceededError"
        except Exception as exc:
            merge_review_info["error"] = type(exc).__name__
    else:
        merge_review_info["after"] = len(candidates)

    default_precision_review = mode == "balanced" and not legacy_v4_prompt
    precision_requested = bool(do_precision_review) if do_precision_review is not None else default_precision_review
    precision_info: dict[str, Any] = {
        "enabled": False, "attempted": False, "reviewed": 0, "dropped": 0, "merged": 0,
        "kept": len(candidates), "errors": 0, "by_reason": {}, "retries": 0, "llm_calls": 0,
        "batch_size": max(1, min(8, int(precision_batch_size or 8))), "confidence_threshold": 0.9,
        "after_dedup": len(candidates),
    }
    precision_active = (
        precision_requested and bool(triage_info["extract_enabled"])
        and bool(candidates) and not budget_state["paused"]
    )
    if precision_active:
        precision_kept, precision_dropped, precision_info = _precision_review_batches(
            candidates, document_type=doc_type_code, gateway=gateway, job_id=job_id,
            timeout_s=timeout_s, allow_external=allow_external, batch_size=precision_batch_size,
            budget_state=budget_state, check_cancel=check_cancel,
        )
        rejected_cands.extend(precision_dropped)
        post_review_dedup, _post_review_det = deduplicate_with_stats(precision_kept)
        candidates = merge_canonical(post_review_dedup)
        precision_info["after_dedup"] = len(candidates)
    else:
        precision_info["skip_reason"] = (
            "disabled" if not precision_requested else
            ("budget_paused" if budget_state["paused"] else "triage_or_empty")
        )

    enrich_info: dict[str, Any] = {
        "enabled": bool(do_enrich), "attempted": False, "batch_size": enrich_batch_size,
        "batches": 0, "failed_batches": 0, "candidates_total": 0, "candidates_enriched": 0,
        "fields_applied": 0, "fields_rejected": 0, "needs_review": 0,
        "length_responses": 0, "retries": 0, "incomplete": 0, "failed": 0, "received": 0,
    }
    if do_enrich and candidates and not budget_state["paused"]:
        candidates, enrich_info = _enrich_batches(
            candidates, source_text=text, gateway=gateway, whitelist=whitelist, job_id=job_id,
            max_tokens=max_tokens, timeout_s=timeout_s, allow_external=allow_external,
            batch_size=enrich_batch_size,
        )
        if enrich_info.get("budget_paused"):
            budget_state["paused"] = True
            budget_state["details"] = enrich_info.get("budget_details") or budget_state["details"]

    for c in candidates:
        if (c.get("data") or {}).get("kind") != "requirement" or c.get("operation", "create") != "create":
            continue
        reasons = list(c.get("reasons") or [])
        codes = set(c.get("reason_codes") or [])
        if (c["data"].get("requester") or "").strip():
            reasons = [r for r in reasons if r.get("code") != "missing_requester"]
            codes.discard("missing_requester")
            c["reasons"] = reasons
            c["reason_codes"] = sorted(codes)
            if c.get("status") == "needs_review" and not codes and not c.get("conflict_fields"):
                c["status"] = "accepted"
                c["default_selected"] = True
        else:
            if "missing_requester" not in codes:
                reasons.append({"code": "missing_requester", "severity": "warning", "message": "需求缺少提出人 requester，须人工补充确认"})
            c["reasons"] = reasons
            c["reason_codes"] = sorted(codes | {"missing_requester"})
            c["status"] = "needs_review"
            c["default_selected"] = False

    dedup_info = {
        "before": dedup_input_count,
        "after": len(candidates),
        "merged": max(0, dedup_input_count - len(candidates)),
        "merged_groups": det_stats.get("merged_groups", 0),
        "conflicts": det_stats.get("conflicts", 0),
        "reduction": round(max(0, dedup_input_count - len(candidates)) / dedup_input_count, 4) if dedup_input_count else 0.0,
        "reduction_ratio": round(max(0, dedup_input_count - len(candidates)) / dedup_input_count, 4) if dedup_input_count else 0.0,
        "attempted": True,
        "triggered_groups": merge_review_info.get("triggered_groups", 0),
        "semantic_merged": merge_review_info.get("merged", 0),
        "semantic": {
            k: merge_review_info.get(k)
            for k in ("triggered_groups", "attempted", "merged", "reduction", "evidence_groups")
        },
        "deterministic": det_stats,
    }
    infer_info: dict[str, Any] = {
        "enabled": bool(do_infer_risk), "attempted": False, "llm_calls": 0,
        "proposed": 0, "added": 0, "count": 0, "duplicates_removed": 0,
        "invalid_evidence": 0, "invalid_shape": 0, "over_limit": 0, "max_risks": 5,
    }
    if do_infer_risk and not budget_state["paused"]:
        candidates, infer_info = infer_material_risks(
            gateway, candidates, source_text=text, whitelist=whitelist, job_id=job_id,
            max_tokens=max_tokens, timeout_s=timeout_s, allow_external=allow_external,
            budget_state=budget_state,
        )
    dedup_info["after_infer_risk"] = len(candidates)
    triage_info["llm_calls"] = 0
    triage_info["candidates"] = len(candidates)

    cluster_map = assign_clusters(candidates)

    cluster_names: dict[str, str] = {}
    if cluster_map:
        for cid, members in cluster_map.items():
            first_title = (candidates[members[0]].get("data") or {}).get("title") or candidates[members[0]].get("title") or ""
            cluster_names[cid] = str(first_title)
        if do_cluster_naming and not budget_state["paused"]:
            try:
                groups_payload = [
                    {"cluster_id": cid, "titles": [str((candidates[i].get("data") or {}).get("title") or candidates[i].get("title") or "") for i in members[:6]]}
                    for cid, members in list(cluster_map.items())[:20]
                ]
                nreq = LlmRequest(
                    purpose="material_name_cluster",
                    prompt_version=material_name_cluster.PROMPT_VERSION,
                    system_prompt=material_name_cluster.SYSTEM_PROMPT,
                    user_payload={"groups": groups_payload},
                    response_schema=material_name_cluster.SCHEMA,
                    max_tokens=512,
                    timeout_s=min(20.0, timeout_s),
                    job_id=job_id,
                    step_key="cluster_naming",
                    allow_external=allow_external,
                )
                nres = gateway.complete_structured(nreq)
                named = nres.data.get("groups") if isinstance(nres.data, dict) else None
                if isinstance(named, list):
                    valid_names = {
                        str(g.get("cluster_id")): str(g.get("name")).strip()
                        for g in named if isinstance(g, dict) and g.get("cluster_id") and str(g.get("name") or "").strip()
                    }
                    for cid in cluster_names:
                        if valid_names.get(cid):
                            cluster_names[cid] = valid_names[cid]
            except Exception:
                pass
    for cid, members in cluster_map.items():
        for idx in members:
            candidates[idx]["cluster_name"] = cluster_names.get(cid)

    relations: list[dict[str, Any]] = []
    rejected_relations: list[dict[str, Any]] = []
    relation_conflicts_preview: list[dict[str, Any]] = []
    link_extract_info: dict[str, Any] = {
        "attempted": False, "count": 0, "direct": 0, "pair_candidates": 0,
        "llm": 0, "rejected": 0, "llm_calls": 0, "length_responses": 0, "retries": 0,
    }
    if do_link_extract and candidates and not budget_state["paused"]:
        link_extract_info["attempted"] = True
        try:
            link_out = extract_material_links_with_llm(
                gateway,
                candidates,
                whitelist,
                job_id=job_id,
                timeout_s=min(20.0, timeout_s),
                allow_external=allow_external,
                max_tokens=max(2048, min(4096, max_tokens)),
            )
            relations = link_out["relations"]
            rejected_relations = link_out["rejected"]
            relation_conflicts_preview = link_out["conflicts_preview"]
            link_extract_info.update(link_out.get("stats") or {})
            link_extract_info["attempted"] = True
            if link_extract_info.get("budget_paused"):
                budget_state["paused"] = True
                if link_extract_info.get("budget_details"):
                    budget_state["details"] = link_extract_info["budget_details"]
        except Exception as exc:
            link_extract_info["error"] = type(exc).__name__

    counts = counts_by_status(candidates)
    new_tokens = 0
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM ai_usage_ledger "
            "WHERE job_id = ? AND status = 'settled'",
            (job_id,),
        ).fetchone()
        new_tokens = int(row[0] or 0)

    status_str = "paused_budget" if budget_state["paused"] else "succeeded"
    result = {
        "status": status_str,
        "job_id": job_id,
        "prompt_version": prompt_version,
        "extraction_mode": mode,
        "relevance_policy": relevance_policy,
        "document_type": doc_type_code,
        "force_extract": bool(force_extract),
        "do_infer_risk": bool(do_infer_risk),
        "do_compact_recall": compact_recall_requested,
        "do_precision_review": precision_requested,
        "precision_review": precision_info,
        "do_atomic_split": atomic_requested,
        "atomic_split_policy": atomic_split_policy,
        "atomic_max_parents": int(atomic_max_parents),
        "atomic_split": atomic_info,
        "do_precision_rules": precision_rules_requested,
        "precision_rules": precision_rules_info,
        "recall_pass": recall_info,
        "document_summary": triage_info.get("document_summary") or "",
        "triage": triage_info,
        "relevance": relevance_info,
        "dedup": dedup_info,
        "enrich": enrich_info,
        "infer_risk": infer_info,
        "text": text,
        "text_hash": sha256_hex(text),
        "candidates": candidates,
        "rejected_candidates": rejected_cands,
        "counts": counts,
        "failed_chunks": failed_chunks,
        "stats": {
            **stats, "chunks_total": len(chunks), "tokens": new_tokens,
            "triage": {"document_type": doc_type_code, "extract_enabled": triage_info["extract_enabled"]},
            "relevance": {
                k: relevance_info.get(k)
                for k in ("policy", "enabled", "kept", "advisory_kept", "filtered_out", "high_signal_kept", "batches", "llm_calls", "unclassified_kept", "retries", "incomplete", "mixed_chunks", "soft_kept")
            },
            "dedup": {k: dedup_info.get(k) for k in ("before", "after", "merged", "reduction", "triggered_groups")},
            "enrich": {k: enrich_info.get(k) for k in ("attempted", "batches", "received", "candidates_enriched", "fields_applied", "fields_rejected", "length_responses", "retries", "incomplete", "failed")},
            "infer_risk": {k: infer_info.get(k) for k in ("enabled", "attempted", "llm_calls", "added", "duplicates_removed")},
            "link_extract": {k: link_extract_info.get(k) for k in ("direct", "pair_candidates", "llm", "rejected", "length_responses", "retries")},
            "recall_pass": {k: recall_info.get(k) for k in ("enabled", "selected", "skipped", "llm_calls", "added", "after_dedup", "truncations", "coverage_threshold", "failed_chunks", "retries", "retry_errors")},
            "precision_review": {k: precision_info.get(k) for k in ("reviewed", "dropped", "merged", "kept", "errors", "by_reason")},
            "atomic_split": {k: atomic_info.get(k) for k in ("reviewed", "split_candidates", "atomic_children", "skipped", "errors", "by_reason", "skipped_by_policy", "skipped_by_cap", "children_filtered")},
            "precision_rules": {k: precision_rules_info.get(k) for k in ("enabled", "reviewed", "dropped", "kept", "by_reason")},
        },
        "clusters": [
            {"cluster_id": cid, "name": cluster_names.get(cid, ""), "candidate_ids": [candidates[i]["candidate_id"] for i in idxs]}
            for cid, idxs in cluster_map.items()
        ],
        "gap_fill": gap_fill_info,
        "merge_review": merge_review_info,
        "requested_kinds": requested_kinds,
        "relations": relations,
        "rejected_relations": rejected_relations,
        "relation_conflicts_preview": relation_conflicts_preview,
        "link_extract": link_extract_info,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
    if budget_state["details"]:
        result["budget_details"] = budget_state["details"]

    if job_id and not job_id.startswith("adhoc-"):
        _save_job_result_json(db_path, job_id, result)

    return result


def _has_running_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _run_coro_sync(coro):
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()

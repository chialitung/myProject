"""Relevance, enrichment, atomic splitting and precision review batches."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.errors import BudgetExceededError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.material_atomic import (
    evaluate_atomic_group,
    is_suspected_compound,
    normalize_atomic_results,
    selective_parent_policy,
)
from app.modules.ai.material_precision import apply_precision_review, normalize_precision_decisions
from app.modules.ai.material_v5 import (
    RELEVANCE_CATEGORIES,
    apply_material_enrich,
    normalize_relevance_category,
)
from app.modules.ai.pipeline.material_chunks import Chunk
from app.modules.ai.pipeline.material_extraction import MAX_TOKENS_CAP
from app.modules.ai.pipeline.material_steps import _read_step, _write_step
from app.modules.ai.prompts import (
    material_atomic_split,
    material_enrich,
    material_precision_review,
    material_relevance,
)


def _parse_relevance_labels(data: Any, batch: list[Chunk]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if not isinstance(data, dict):
        return out
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = next(
            (data[k] for k in ("chunks", "results") if isinstance(data.get(k), list)),
            [],
        )
    valid_indices = {c.index for c in batch}
    for pos, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            continue
        categories: list[str] = []
        raw_cats = entry.get("categories")
        if isinstance(raw_cats, list):
            for item in raw_cats:
                cat = normalize_relevance_category(item)
                if cat in RELEVANCE_CATEGORIES and cat not in categories:
                    categories.append(cat)
        legacy_cat = normalize_relevance_category(entry.get("category") or entry.get("label") or entry.get("type"))
        if legacy_cat in RELEVANCE_CATEGORIES and legacy_cat not in categories:
            categories.append(legacy_cat)
        raw_pip = entry.get("project_item_present")
        has_pip = type(raw_pip) is bool
        if not categories and not has_pip:
            continue
        raw_idx = None
        has_id = False
        for key in ("chunk_index", "index", "id", "chunk_id"):
            if key in entry:
                raw_idx = entry[key]
                has_id = True
                break
        if not has_id:
            idx = batch[pos].index if pos < len(batch) else -1
        else:
            try:
                idx = int(raw_idx)
            except (TypeError, ValueError):
                continue
        if idx not in valid_indices:
            continue
        label: dict[str, Any] = {"categories": categories, "category": categories[0] if categories else None}
        if has_pip:
            label["project_item_present"] = raw_pip
        if "confidence" in entry:
            label["confidence"] = entry["confidence"]
        out[idx] = label
    return out


def _relevance_llm_labels(
    chunks: list[Chunk],
    *,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
) -> tuple[dict[int, Any], dict[str, Any]]:
    labels: dict[int, dict[str, Any]] = {}
    info: dict[str, Any] = {
        "attempted": bool(chunks), "batches": 0, "llm_calls": 0, "failed_batches": 0,
        "batch_size": max(1, int(batch_size or 8)), "retries": 0, "retry_errors": 0,
        "length_responses": 0, "incomplete_before_retry": 0,
    }
    bs = info["batch_size"]
    timeout = max(30.0, float(timeout_s or 30.0))

    def tokens_for(count: int) -> int:
        return min(MAX_TOKENS_CAP, max(2048, int(count) * 256))

    def invoke(targets: list[Chunk], cur_tokens: int, is_retry: bool):
        payload_items = [
            {"chunk_index": c.index, "heading_path": c.heading_path, "text": c.text[:220]}
            for c in targets
        ]
        req = LlmRequest(
            purpose="material_relevance",
            prompt_version=material_relevance.PROMPT_VERSION,
            system_prompt=material_relevance.SYSTEM_PROMPT + (
                "\n上次输出被截断或不完整，本次只输出每个指定 chunk_index 的一行分类。" if is_retry else ""
            ),
            user_payload={"items": payload_items, "format_retry": True} if is_retry else {"items": payload_items},
            response_schema=material_relevance.SCHEMA,
            max_tokens=max(2048, int(cur_tokens)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=sha256_hex(canonical_json({"items": payload_items, "retry": is_retry}))[:20],
            allow_external=allow_external,
        )
        return gateway.complete_structured(req)

    for start in range(0, len(chunks), bs):
        if budget_state["paused"]:
            break
        batch = chunks[start:start + bs]
        info["batches"] += 1
        batch_labels: dict[int, dict[str, Any]] = {}
        initial_failed = False
        length_hit = False
        try:
            res = invoke(batch, tokens_for(len(batch)), False)
            info["llm_calls"] += 1
            length_hit = res.finish_reason == "length"
            if length_hit:
                info["length_responses"] += 1
            batch_labels.update(_parse_relevance_labels(res.data, batch))
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            info["failed_batches"] += 1
            info["error"] = "BudgetExceededError"
            labels.update(batch_labels)
            break
        except Exception as exc:
            initial_failed = True
            info.setdefault("errors", []).append(type(exc).__name__)

        missing = [c for c in batch if c.index not in batch_labels]
        info["incomplete_before_retry"] += len(missing)
        need_retry = initial_failed or length_hit or bool(missing)
        retry_failed = False
        if need_retry and not budget_state["paused"]:
            targets = missing or batch
            retry_tokens = min(MAX_TOKENS_CAP, max(2048, tokens_for(len(targets)) * 2))
            info["retries"] += 1
            try:
                rres = invoke(targets, retry_tokens, True)
                info["llm_calls"] += 1
                if rres.finish_reason == "length":
                    info["length_responses"] += 1
                batch_labels.update(_parse_relevance_labels(rres.data, targets))
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                retry_failed = True
                info["error"] = "BudgetExceededError"
            except Exception as exc:
                retry_failed = True
                info["retry_errors"] += 1
                info.setdefault("errors", []).append(type(exc).__name__)

        final_missing = [c for c in batch if c.index not in batch_labels]
        if final_missing and (initial_failed or retry_failed):
            info["failed_batches"] += 1
        labels.update(batch_labels)

    return labels, info


def _enrich_tokens_for(count: int) -> int:
    return min(MAX_TOKENS_CAP, max(3072, int(count) * 1024))


def _enrich_batches(
    candidates: list[dict[str, Any]],
    *,
    source_text: str,
    gateway: AiGateway,
    whitelist: dict[str, Any],
    job_id: str,
    max_tokens: int,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from app.modules.ai.material_v5 import ENRICH_FIELDS_BY_KIND

    targets = [
        c for c in candidates
        if str((c.get("data") or {}).get("kind") or c.get("kind") or "") in ENRICH_FIELDS_BY_KIND
        and c.get("status") != "rejected"
        and bool(c.get("evidence_quote") or c.get("evidences"))
        and "evidence_not_found" not in (c.get("reason_codes") or [])
    ]
    bs = max(1, min(20, int(batch_size or 5)))
    timeout = max(60.0, float(timeout_s or 60.0))
    stats: dict[str, Any] = {
        "enabled": True, "attempted": bool(targets), "batch_size": bs,
        "max_tokens": _enrich_tokens_for(min(bs, max(1, len(targets)))),
        "batches": 0, "retry_calls": 0, "failed_batches": 0,
        "candidates_total": len(targets), "eligible": len(targets),
        "received": 0, "matched_candidates": 0, "candidates_enriched": 0,
        "fields_applied": 0, "fields_rejected": 0, "needs_review": 0,
        "length_responses": 0, "retries": 0, "incomplete": 0,
        "incomplete_before_retry": 0, "failed": 0,
    }
    work = list(candidates)
    pos_by_id = {c.get("candidate_id"): i for i, c in enumerate(work)}
    returned_ids: set[str] = set()
    budget_paused = False
    all_props = material_enrich.SCHEMA["properties"]["items"]["items"]["properties"]

    def call_and_apply(sub: list[dict[str, Any]], is_retry: bool, tag: str) -> tuple[set[str], bool, bool]:
        nonlocal budget_paused
        if not sub or budget_paused:
            return set(), False, False
        payload_candidates = []
        for c in sub:
            data = c.get("data") or {}
            quotes = [
                ev.get("quote") for ev in (c.get("evidences") or [])
                if isinstance(ev, dict) and ev.get("quote")
            ]
            if not quotes and c.get("evidence_quote"):
                quotes = [c["evidence_quote"]]
            entry_payload: dict[str, Any] = {
                "candidate_id": c.get("candidate_id"),
                "kind": data.get("kind") or c.get("kind"),
                "title": str(data.get("title") or c.get("title") or "")[:40],
                "evidence_quotes": list(dict.fromkeys(quotes))[:3],
            }
            current_fields = {
                k: v for k, v in data.items()
                if k in ("owner", "due_date", "requester", "priority", "status") and v is not None
            }
            if current_fields:
                entry_payload["current_fields"] = current_fields
            payload_candidates.append(entry_payload)
        allowed_props: set[str] = set()
        for item in payload_candidates:
            allowed_props |= ENRICH_FIELDS_BY_KIND.get(str(item.get("kind") or ""), frozenset())
        item_props = {"candidate_id": all_props["candidate_id"]}
        item_props.update({k: all_props[k] for k in sorted(allowed_props) if k in all_props})
        batch_schema = {
            "type": "object", "required": ["items"],
            "properties": {
                "items": {
                    "type": "array",
                    "items": {"type": "object", "required": ["candidate_id"], "properties": item_props},
                }
            },
        }
        req = LlmRequest(
            purpose="material_enrich",
            prompt_version=material_enrich.PROMPT_VERSION,
            system_prompt=material_enrich.SYSTEM_PROMPT + (
                "\n仅补指定缺失 candidate_id，直接输出字段。" if is_retry else ""
            ),
            user_payload={"candidates": payload_candidates, "format_retry": True} if is_retry else {"candidates": payload_candidates},
            response_schema=batch_schema,
            max_tokens=_enrich_tokens_for(len(sub)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=f"enrich_{tag}",
            allow_external=allow_external,
        )
        try:
            res = gateway.complete_structured(req)
        except BudgetExceededError as exc:
            budget_paused = True
            stats["budget_paused"] = True
            stats["budget_details"] = exc.details
            stats.setdefault("errors", []).append("BudgetExceededError")
            return set(), False, False
        except Exception as exc:
            stats.setdefault("errors", []).append(type(exc).__name__)
            return set(), False, True

        length_hit = res.finish_reason == "length"
        if length_hit:
            stats["length_responses"] += 1
        data = res.data if isinstance(res.data, dict) else {}
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            raw_items = data.get("results") if isinstance(data.get("results"), list) else []
        wanted_ids = {str(c.get("candidate_id")) for c in sub}
        merged_entries: dict[str, dict[str, Any]] = {}
        for entry in raw_items:
            if not isinstance(entry, dict) or entry.get("candidate_id") not in wanted_ids:
                continue
            cid = str(entry["candidate_id"])
            dest = merged_entries.setdefault(cid, {"candidate_id": cid})
            for k, v in entry.items():
                if k != "candidate_id" and v not in (None, "", []) and k not in dest:
                    dest[k] = v

        current_sub = [work[pos_by_id[str(c["candidate_id"])]] for c in sub]
        updated, part = apply_material_enrich(
            current_sub, {"items": list(merged_entries.values())},
            source_text=source_text, whitelist=whitelist,
        )
        for idx_in_sub, c in enumerate(sub):
            work[pos_by_id[str(c["candidate_id"])]] = updated[idx_in_sub]
        for key in ("matched_candidates", "candidates_enriched", "fields_applied", "fields_rejected", "needs_review"):
            stats[key] += int(part.get(key) or 0)
        now_ids = set(merged_entries.keys())
        returned_ids.update(now_ids)
        return now_ids, True, length_hit

    for start in range(0, len(targets), bs):
        if budget_paused:
            break
        batch = targets[start:start + bs]
        stats["batches"] += 1
        tag_base = sha256_hex(canonical_json([c.get("candidate_id") for c in batch]))[:12]
        _now_ids, initial_ok, initial_len = call_and_apply(batch, False, tag_base)
        missing = [c for c in batch if str(c.get("candidate_id")) not in returned_ids]
        stats["incomplete_before_retry"] += len(missing)
        retry_bs = max(1, (len(batch) + 1) // 2)
        if (initial_len or missing) and not budget_paused:
            for r_start in range(0, len(missing), retry_bs):
                sub = missing[r_start:r_start + retry_bs]
                stats["retries"] += 1
                stats["retry_calls"] += 1
                __ids, ok, _len = call_and_apply(sub, True, f"{tag_base}_r{stats['retries']}")
                if not ok and budget_paused:
                    break
        final_missing = [c for c in batch if str(c.get("candidate_id")) not in returned_ids]
        if final_missing or not initial_ok:
            stats["failed_batches"] += 1

    remaining_missing = [c for c in targets if str(c.get("candidate_id")) not in returned_ids]
    stats["received"] = len(returned_ids)
    stats["incomplete"] = len(remaining_missing)
    stats["failed"] = len(remaining_missing)
    if remaining_missing and stats["failed_batches"] == 0:
        stats["failed_batches"] = 1
    return work, stats


def _atomic_split_batches(
    candidates: list[dict[str, Any]],
    *,
    source_text: str,
    document_type: str,
    whitelist: dict[str, Any],
    precheck_fn: Callable[[str, dict], dict] | None,
    requested_kinds: list[str],
    db_path: Path,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
    check_cancel: Callable[[], None],
    policy: str = "all",
    max_parents: int = 8,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import inspect

    from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
    from app.platform.jobs.runner import JobCancelled

    bs = max(1, min(5, int(batch_size or 4)))
    suspected: list[tuple[int, dict[str, Any]]] = []
    non_compound_reasons: dict[str, str] = {}
    policy_priorities: dict[str, int] = {}
    skipped_by_policy = 0
    for idx, c in enumerate(candidates):
        cid = str(c.get("candidate_id") or "")
        if policy == "selective":
            eligible, p_reason, prio = selective_parent_policy(c)
            if not eligible:
                if cid:
                    non_compound_reasons[cid] = p_reason
                skipped_by_policy += 1
                continue
            policy_priorities[cid] = prio
        is_comp, reason = is_suspected_compound(c)
        if is_comp and cid:
            suspected.append((idx, c))
        elif cid:
            non_compound_reasons[cid] = reason

    run_stats: dict[str, Any] = {
        "batches": 0, "llm_calls": 0, "retries": 0, "cache_hits": 0,
        "errors": 0, "budget_paused": False, "errors_by_type": {},
    }
    groups_by_parent: dict[str, dict[str, Any]] = {}
    try:
        supports_attempts = "max_attempts" in inspect.signature(gateway.complete_structured).parameters
    except (TypeError, ValueError):
        supports_attempts = False
    control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)

    def summaries_for(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in items:
            data = c.get("data") or {}
            quotes = [str(ev.get("quote")) for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")][:6]
            if not quotes and c.get("evidence_quote"):
                quotes = [str(c["evidence_quote"])]
            out.append({
                "candidate_id": str(c.get("candidate_id")),
                "title": str(data.get("title") or c.get("title") or "")[:120],
                "kind": str(data.get("kind") or c.get("kind") or ""),
                "evidence_quotes": quotes,
                "document_type": document_type,
            })
        return out

    def invoke(sub_summaries: list[dict[str, Any]], is_retry: bool, step_key: str):
        payload: dict[str, Any] = {
            "document_type": document_type, "requested_kinds": requested_kinds,
            "split_policy": policy, "candidates": sub_summaries,
        }
        if is_retry:
            payload["format_retry"] = True
            payload["retry_id"] = uuid.uuid4().hex[:12]
        req = LlmRequest(
            purpose="material_atomic_split",
            prompt_version=material_atomic_split.PROMPT_VERSION,
            system_prompt=material_atomic_split.SYSTEM_PROMPT + (
                "\n上次缺候选或格式错误，本次仅为指定 candidate_id 输出合法 results JSON。" if is_retry else ""
            ),
            user_payload=payload,
            response_schema=material_atomic_split.SCHEMA,
            max_tokens=min(MAX_TOKENS_CAP, max(2048, len(sub_summaries) * 1024)),
            timeout_s=max(60.0, float(timeout_s or 60.0)),
            job_id=job_id,
            step_key=step_key,
            allow_external=allow_external,
        )
        if supports_attempts:
            return gateway.complete_structured(req, max_attempts=1)
        return gateway.complete_structured(req)

    for start in range(0, len(suspected), bs):
        check_cancel()
        if budget_state["paused"]:
            break
        batch = [c for _idx, c in suspected[start:start + bs]]
        run_stats["batches"] += 1
        summaries = summaries_for(batch)
        parent_ids = [s["candidate_id"] for s in summaries]
        expected = set(parent_ids)
        step_key = sha256_hex(canonical_json({"atomic_parent_ids": parent_ids}))
        in_hash = sha256_hex(canonical_json({
            "pv": material_atomic_split.PROMPT_VERSION, "document_type": document_type,
            "requested_kinds": requested_kinds, "policy": policy, "candidates": summaries,
        }))
        cached = _read_step(db_path, job_id, step_key, in_hash)
        if cached is not None and isinstance(cached.get("results"), list):
            for g in normalize_atomic_results({"results": cached["results"]}):
                if g["candidate_id"] in expected:
                    groups_by_parent[g["candidate_id"]] = g
            run_stats["cache_hits"] += 1
            continue

        batch_map: dict[str, dict[str, Any]] = {}
        initial_failed = False
        try:
            res = invoke(summaries, False, step_key)
            run_stats["llm_calls"] += 1
            for g in normalize_atomic_results(res.data):
                if g["candidate_id"] in expected:
                    batch_map[g["candidate_id"]] = g
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            run_stats["budget_paused"] = True
            break
        except control_errors:
            raise
        except Exception as exc:
            initial_failed = True
            run_stats["errors"] += 1
            name = type(exc).__name__
            run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        missing_ids = [pid for pid in parent_ids if pid not in batch_map]
        summary_by_id = {s["candidate_id"]: s for s in summaries}
        if (missing_ids or initial_failed) and missing_ids and not budget_state["paused"]:
            run_stats["retries"] += 1
            try:
                rres = invoke([summary_by_id[pid] for pid in missing_ids], True, step_key)
                run_stats["llm_calls"] += 1
                for g in normalize_atomic_results(rres.data):
                    if g["candidate_id"] in expected:
                        batch_map[g["candidate_id"]] = g
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                run_stats["budget_paused"] = True
            except control_errors:
                raise
            except Exception as exc:
                run_stats["errors"] += 1
                name = type(exc).__name__
                run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        for pid, g in batch_map.items():
            groups_by_parent[pid] = g
        missing_after = [pid for pid in parent_ids if pid not in batch_map]
        if missing_after:
            _write_step(
                db_path, job_id, step_key, "failed", in_hash, None,
                {"code": "incomplete_atomic_split_response", "type": "MissingGroup", "missing": len(missing_after)},
            )
        else:
            raw_results = [{"candidate_id": pid, "confidence": batch_map[pid]["confidence"], "items": batch_map[pid]["items"]} for pid in parent_ids]
            _write_step(db_path, job_id, step_key, "succeeded", in_hash, {"results": raw_results})
        if budget_state["paused"]:
            break

    by_index_children: dict[int, list[dict[str, Any]]] = {}
    reason_by_parent: dict[str, str] = dict(non_compound_reasons)
    groups_trace: list[dict[str, Any]] = []
    by_reason: dict[str, int] = {}
    errors = int(run_stats["errors"])
    invalid_groups = 0
    evaluated: list[dict[str, Any]] = []

    for idx, c in suspected:
        pid = str(c["candidate_id"])
        group = groups_by_parent.get(pid)
        if group is None:
            children = None
            reason = "budget_skipped" if run_stats["budget_paused"] and pid not in groups_by_parent else "missing_response"
            if reason == "missing_response":
                errors += 1
            meta = {"children_filtered": 0, "value_score": 0.0, "priority_score": policy_priorities.get(pid, 0)}
        else:
            children, reason, meta = evaluate_atomic_group(
                c, group, source_text=source_text, whitelist=whitelist, precheck_fn=precheck_fn,
                requested_kinds=requested_kinds, document_type=document_type,
                policy=policy, priority_score=policy_priorities.get(pid, 0),
            )
        evaluated.append({"idx": idx, "pid": pid, "children": children, "reason": reason, "meta": meta})

    valid_entries = [e for e in evaluated if e["children"] is not None]
    invalid_groups = sum(1 for e in evaluated if e["children"] is None and e["reason"] not in ("missing_response", "budget_skipped"))
    if policy == "selective":
        cap = max(1, int(max_parents or 8))
        ordered_valid = sorted(
            valid_entries,
            key=lambda e: (-float(e["meta"].get("value_score") or 0.0), -int(e["meta"].get("priority_score") or 0), e["idx"]),
        )
        selected_indices = {e["idx"] for e in ordered_valid[:cap]}
        value_groups = [
            {
                "parent_id": e["pid"], "rank": rank + 1,
                "value_score": e["meta"].get("value_score"), "priority_score": e["meta"].get("priority_score"),
                "selected": e["idx"] in selected_indices,
            }
            for rank, e in enumerate(ordered_valid)
        ]
    else:
        cap = max(1, int(max_parents or 8))
        selected_indices = {e["idx"] for e in valid_entries}
        value_groups = [
            {"parent_id": e["pid"], "rank": rank + 1, "value_score": e["meta"].get("value_score"), "selected": True}
            for rank, e in enumerate(valid_entries)
        ]

    skipped_by_cap = 0
    for e in evaluated:
        if e["children"] is not None and e["idx"] in selected_indices:
            children = e["children"]
            by_index_children[e["idx"]] = children
            groups_trace.append({
                "atomic_parent_id": e["pid"], "atomic_group_id": children[0]["atomic_group_id"],
                "atomic_child_ids": [x["candidate_id"] for x in children],
                "confidence": groups_by_parent[e["pid"]].get("confidence"),
            })
            by_reason["split"] = by_reason.get("split", 0) + 1
        else:
            if e["children"] is not None:
                e["reason"] = "cap_skipped" if policy == "selective" else e["reason"]
                if policy == "selective":
                    skipped_by_cap += 1
            reason_by_parent[e["pid"]] = e["reason"]

    out: list[dict[str, Any]] = []
    for idx, c in enumerate(candidates):
        if idx in by_index_children:
            out.extend(by_index_children[idx])
        else:
            out.append(c)
            if c.get("candidate_id"):
                r = reason_by_parent.get(str(c["candidate_id"]), "not_compound")
                by_reason[r] = by_reason.get(r, 0) + 1

    split_candidates = len(by_index_children)
    atomic_children = sum(len(children) for children in by_index_children.values())
    children_filtered = sum(int(e["meta"].get("children_filtered") or 0) for e in evaluated)
    stats = {
        **run_stats,
        "enabled": True, "attempted": run_stats["batches"] > 0, "policy": policy, "atomic_max_parents": cap,
        "reviewed": len(suspected), "split_candidates": split_candidates,
        "atomic_children": atomic_children, "skipped": len(candidates) - split_candidates,
        "errors": errors, "by_reason": by_reason, "invalid_groups": invalid_groups,
        "skipped_by_policy": skipped_by_policy, "skipped_by_cap": skipped_by_cap,
        "children_filtered": children_filtered, "value_groups": value_groups,
        "value_group_count": len(value_groups), "groups": groups_trace,
    }
    return out, stats


def _precision_review_batches(
    candidates: list[dict[str, Any]],
    *,
    document_type: str,
    gateway: AiGateway,
    job_id: str,
    timeout_s: float,
    allow_external: bool,
    batch_size: int,
    budget_state: dict[str, Any],
    check_cancel: Callable[[], None],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
    from app.platform.jobs.runner import JobCancelled

    bs = max(1, min(8, int(batch_size or 8)))
    run_stats: dict[str, Any] = {
        "llm_calls": 0, "batches": 0, "retries": 0, "cache_hits": 0,
        "errors": 0, "errors_by_type": {}, "incomplete": 0, "incomplete_batches": 0,
        "budget_paused": False, "batch_size": bs, "confidence_threshold": 0.9,
    }
    collected: dict[str, dict[str, Any]] = {}
    control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)
    timeout = max(60.0, float(timeout_s or 60.0))

    def summaries_for(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in items:
            data = c.get("data") or {}
            quote = next(
                (str(ev.get("quote")) for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")),
                str(c.get("evidence_quote") or ""),
            )
            out.append({
                "candidate_id": str(c.get("candidate_id")),
                "title": str(data.get("title") or c.get("title") or "")[:100],
                "kind": str(data.get("kind") or c.get("kind") or ""),
                "fact_role": c.get("fact_role") or data.get("fact_role"),
                "temporal": c.get("temporal") or data.get("temporal"),
                "quote": quote[:160],
            })
        return out

    def tokens_for(n: int) -> int:
        return min(MAX_TOKENS_CAP, max(2048, int(n) * 512))

    def invoke(items: list[dict[str, Any]], is_retry: bool, step_key: str):
        user_payload: dict[str, Any] = {"document_type": document_type, "candidates": items}
        if is_retry:
            user_payload["format_retry"] = True
            user_payload["retry_id"] = uuid.uuid4().hex[:12]
        req = LlmRequest(
            purpose="material_precision_review",
            prompt_version=material_precision_review.PROMPT_VERSION,
            system_prompt=material_precision_review.SYSTEM_PROMPT + (
                "\n上次复核缺失候选或格式非法，本次只为指定候选输出合法 decisions JSON。" if is_retry else ""
            ),
            user_payload=user_payload,
            response_schema=material_precision_review.SCHEMA,
            max_tokens=tokens_for(len(items)),
            timeout_s=timeout,
            job_id=job_id,
            step_key=step_key,
            allow_external=allow_external,
        )
        return gateway.complete_structured(req, max_attempts=1)

    for start in range(0, len(candidates), bs):
        check_cancel()
        if budget_state["paused"]:
            break
        batch = candidates[start:start + bs]
        run_stats["batches"] += 1
        summaries = summaries_for(batch)
        ordered_ids: list[str] = []
        for s in summaries:
            if s["candidate_id"] not in ordered_ids:
                ordered_ids.append(s["candidate_id"])
        expected_ids = set(ordered_ids)
        step_key = sha256_hex(canonical_json({"precision_ids": ordered_ids}))
        in_hash = sha256_hex(canonical_json({
            "pv": material_precision_review.PROMPT_VERSION, "document_type": document_type,
            "candidates": summaries,
        }))
        cached = _read_step(Path(gateway.db_path), job_id, step_key, in_hash)
        if cached is not None and isinstance(cached.get("decisions"), list):
            for d in normalize_precision_decisions({"decisions": cached["decisions"]}):
                if d["candidate_id"] in expected_ids:
                    collected[d["candidate_id"]] = d
            run_stats["cache_hits"] += 1
            continue

        batch_map: dict[str, dict[str, Any]] = {}
        length_hit = False
        initial_failed = False
        explicit_list = False
        try:
            res = invoke(summaries, False, step_key)
            run_stats["llm_calls"] += 1
            length_hit = res.finish_reason == "length"
            explicit_list = isinstance(res.data, dict) and any(
                isinstance(res.data.get(k), list) for k in ("decisions", "items", "results")
            )
            for d in normalize_precision_decisions(res.data):
                if d["candidate_id"] in expected_ids:
                    batch_map[d["candidate_id"]] = d
        except BudgetExceededError as exc:
            budget_state["paused"] = True
            budget_state["details"] = exc.details
            run_stats["budget_paused"] = True
            break
        except control_errors:
            raise
        except Exception as exc:
            initial_failed = True
            run_stats["errors"] += 1
            name = type(exc).__name__
            run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        summary_by_id = {s["candidate_id"]: s for s in summaries}
        missing_ids = [cid for cid in ordered_ids if cid not in batch_map]
        missing = [summary_by_id[cid] for cid in missing_ids]
        final_length = length_hit
        retry_missing = bool(missing) and not (explicit_list and not batch_map and not length_hit)
        if (retry_missing or (length_hit and missing) or (initial_failed and missing)) and not budget_state["paused"]:
            run_stats["retries"] += 1
            try:
                rres = invoke(missing, True, step_key)
                run_stats["llm_calls"] += 1
                if rres.finish_reason == "length":
                    final_length = True
                for d in normalize_precision_decisions(rres.data):
                    if d["candidate_id"] in expected_ids:
                        batch_map[d["candidate_id"]] = d
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                run_stats["budget_paused"] = True
            except control_errors:
                raise
            except Exception as exc:
                run_stats["errors"] += 1
                name = type(exc).__name__
                run_stats["errors_by_type"][name] = run_stats["errors_by_type"].get(name, 0) + 1

        batch_valid = [batch_map[cid] for cid in ordered_ids if cid in batch_map]
        for d in batch_valid:
            collected[d["candidate_id"]] = d
        missing_after = [cid for cid in ordered_ids if cid not in batch_map]
        if missing_after or final_length:
            run_stats["incomplete"] += len(missing_after)
            run_stats["incomplete_batches"] += 1
            run_stats["errors"] += len(missing_after)
            run_stats["errors_by_type"]["MissingDecision"] = run_stats["errors_by_type"].get("MissingDecision", 0) + len(missing_after)
            _write_step(
                Path(gateway.db_path), job_id, step_key, "failed", in_hash, None,
                {"code": "incomplete_precision_response", "type": "MissingDecision", "missing": len(missing_after)},
            )
        else:
            _write_step(
                Path(gateway.db_path), job_id, step_key, "succeeded", in_hash,
                {"decisions": batch_valid},
            )
        if budget_state["paused"]:
            break

    input_ids = [str(c.get("candidate_id")) for c in candidates if c.get("candidate_id")]
    ordered_decisions = [collected[cid] for cid in dict.fromkeys(input_ids) if cid in collected]
    kept, pure_stats = apply_precision_review(candidates, {"decisions": ordered_decisions})
    dropped_items = pure_stats.pop("dropped_items")
    for key in ("llm_calls", "batches", "retries", "cache_hits", "incomplete", "incomplete_batches", "budget_paused", "batch_size", "confidence_threshold"):
        pure_stats[key] = run_stats[key]
    pure_stats["errors"] = int(pure_stats.get("errors") or 0) + int(run_stats["errors"])
    pure_stats["errors_by_type"] = run_stats["errors_by_type"]
    pure_stats["unreviewed"] = len({cid for cid in input_ids if cid not in collected})
    pure_stats["enabled"] = True
    pure_stats["attempted"] = run_stats["batches"] > 0
    return kept, dropped_items, pure_stats

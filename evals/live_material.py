"""Real-material v3-v11 A/B evaluation with isolated jobs and secret redaction."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REDACTED = "***REDACTED***"
DEFAULT_MAX_COST_YUAN = 2.0
DEFAULT_MAX_TOKENS = 4096
DEFAULT_MAX_TOKEN_BUDGET = 2_000_000
DEFAULT_CHUNK_CHARS = 1200
STATUS_KEYS = ("accepted", "needs_review", "rejected")


def prf_from_counts(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(f1, 4),
        "tp": int(tp),
        "fp": int(fp),
        "fn": int(fn),
    }


def normalize_quote(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"\s+", "", text)


def redact_secrets(value: Any, secrets: list[str] | tuple[str, ...] | None = None) -> Any:
    active = [s for s in (secrets or ()) if s]

    def clean(obj: Any) -> Any:
        if isinstance(obj, str):
            for secret in active:
                obj = obj.replace(secret, REDACTED)
            return obj
        if isinstance(obj, dict):
            return {clean(k) if isinstance(k, str) else k: clean(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [clean(v) for v in obj]
        return obj

    return clean(value)


def dumps_safe(value: Any, secrets: list[str] | tuple[str, ...] | None = None) -> str:
    return json.dumps(redact_secrets(value, secrets), ensure_ascii=False, indent=2, default=str) + "\n"


def write_json_atomic(
    path: Path, value: Any, secrets: list[str] | tuple[str, ...] | None = None
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(dumps_safe(value, secrets), encoding="utf-8")
    os.replace(tmp, path)


def gateway_public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "provider",
        "model",
        "base_url",
        "enabled",
        "input_price_yuan_per_million",
        "output_price_yuan_per_million",
    )
    out = {k: cfg[k] for k in keys if k in cfg}
    out["allowed_hosts"] = list(cfg.get("allowed_hosts") or [])
    out["api_key"] = ""
    return out


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


def item_kind(item: dict[str, Any]) -> str | None:
    kind = item.get("kind") or (item.get("data") or {}).get("kind")
    return str(kind) if kind else None


def item_origin(item: dict[str, Any]) -> str:
    origin = item.get("origin") or (item.get("data") or {}).get("origin") or "explicit"
    return str(origin)


def evidence_entries(item: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, str]] = set()

    def add(start: Any, end: Any, quote: Any, verified: Any = None) -> None:
        s, e = _int_or_none(start), _int_or_none(end)
        q = str(quote or "")
        key = (s, e, q)
        if key in seen or (s is None and not q):
            return
        seen.add(key)
        entries.append({"start": s, "end": e, "quote": q, "verified": verified})

    for ev in item.get("evidences") or []:
        if isinstance(ev, dict):
            add(ev.get("start"), ev.get("end"), ev.get("quote"), ev.get("verified"))
        elif isinstance(ev, str):
            add(None, None, ev)
    top_s = item.get("evidence_start") if item.get("evidence_start") is not None else item.get("start")
    top_e = item.get("evidence_end") if item.get("evidence_end") is not None else item.get("end")
    add(top_s, top_e, item.get("evidence_quote"))
    return entries


def overlap_ratio(a: dict[str, Any], b: dict[str, Any]) -> float:
    s1, e1, s2, e2 = a.get("start"), a.get("end"), b.get("start"), b.get("end")
    if s1 is None or e1 is None or s2 is None or e2 is None:
        return 0.0
    len_a, len_b = e1 - s1, e2 - s2
    if len_a <= 0 or len_b <= 0:
        return 0.0
    inter = max(0, min(e1, e2) - max(s1, s2))
    return inter / min(len_a, len_b)


def pair_match_quality(pred: dict[str, Any], gold: dict[str, Any]) -> tuple[float, int] | None:
    kind = item_kind(pred)
    if not kind or kind != item_kind(gold):
        return None
    p_ev, g_ev = evidence_entries(pred), evidence_entries(gold)
    best_overlap = max((overlap_ratio(a, b) for a in p_ev for b in g_ev), default=0.0)
    containment = 0
    for a in p_ev:
        qa = normalize_quote(a["quote"])
        if not qa:
            continue
        for b in g_ev:
            qb = normalize_quote(b["quote"])
            if qb and (qa in qb or qb in qa):
                containment = 1
                break
    if best_overlap >= 0.5 or containment:
        return (round(best_overlap, 6), containment)
    return None


def match_candidates(predictions: list[dict[str, Any]], golds: list[dict[str, Any]]) -> dict[str, Any]:
    scored: list[tuple[float, int, int, int]] = []
    for pi, pred in enumerate(predictions):
        for gi, gold in enumerate(golds):
            quality = pair_match_quality(pred, gold)
            if quality is not None:
                ov, contain = quality
                scored.append((-ov, -contain, pi, gi))
    scored.sort()
    used_p: set[int] = set()
    used_g: set[int] = set()
    pairs: list[list[int]] = []
    for _ov, _contain, pi, gi in scored:
        if pi in used_p or gi in used_g:
            continue
        used_p.add(pi)
        used_g.add(gi)
        pairs.append([pi, gi])
    pairs.sort()
    return {
        "matched_pairs": pairs,
        "unmatched_prediction_indices": [i for i in range(len(predictions)) if i not in used_p],
        "unmatched_gold_indices": [j for j in range(len(golds)) if j not in used_g],
    }


def prf_by_kind(
    predictions: list[dict[str, Any]], golds: list[dict[str, Any]], match: dict[str, Any]
) -> dict[str, Any]:
    kinds = sorted({k for it in [*predictions, *golds] if (k := item_kind(it))})
    per_kind: dict[str, Any] = {}
    tp_total = fp_total = fn_total = 0
    for kind in kinds:
        tp = sum(
            1
            for pi, gi in match["matched_pairs"]
            if item_kind(predictions[pi]) == kind and item_kind(golds[gi]) == kind
        )
        fp = sum(1 for pi in match["unmatched_prediction_indices"] if item_kind(predictions[pi]) == kind)
        fn = sum(1 for gi in match["unmatched_gold_indices"] if item_kind(golds[gi]) == kind)
        row = prf_from_counts(tp, fp, fn)
        row["predictions"] = sum(1 for p in predictions if item_kind(p) == kind)
        row["gold"] = sum(1 for g in golds if item_kind(g) == kind)
        per_kind[kind] = row
        tp_total += tp
        fp_total += fp
        fn_total += fn
    overall = prf_from_counts(tp_total, fp_total, fn_total)
    overall["predictions"] = len(predictions)
    overall["gold"] = len(golds)
    return {"per_kind": per_kind, "overall": overall}


def evidence_locatability(predictions: list[dict[str, Any]], text: str) -> dict[str, Any]:
    norm_source = normalize_quote(text)
    total = locatable = 0
    for item in predictions:
        for ev in evidence_entries(item):
            total += 1
            q = normalize_quote(ev["quote"])
            ok = bool(q and norm_source and q in norm_source)
            if not ok and ev.get("verified") is True and ev.get("start") is not None:
                ok = True
            if ok:
                locatable += 1
    return {
        "total": total,
        "locatable": locatable,
        "rate": round(locatable / total, 4) if total else 1.0,
    }


def build_pipeline_kwargs(
    version: str,
    *,
    text: str,
    job_id: str,
    max_tokens: int,
    chunk_chars: int,
    timeout_s: float,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "text": text,
        "job_id": job_id,
        "allow_external": True,
        "max_tokens": int(max_tokens),
        "chunk_chars": int(chunk_chars),
        "timeout_s": float(timeout_s),
    }
    if version == "v4":
        kwargs.update(
            prompt_version="material_extract.v4",
            do_gap_fill=True,
            do_merge_review=True,
            do_link_extract=True,
        )
    elif version == "v5":
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=False,
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version == "v6":
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=True,
            do_precision_review=False,
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version == "v7":
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=True,
            do_atomic_split=False,
            do_precision_review=True,
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version == "v8":
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=True,
            do_atomic_split=True,
            atomic_split_policy="all",
            do_precision_review=True,
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version in ("v9", "v10"):
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=True,
            do_atomic_split=True,
            atomic_split_policy="selective",
            atomic_max_parents=8,
            do_precision_review=True,
            do_precision_rules=(version == "v10"),
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version == "v11":
        kwargs.update(
            extraction_mode="balanced",
            do_compact_recall=True,
            do_atomic_split=True,
            atomic_split_policy="selective",
            atomic_max_parents=8,
            do_precision_review=True,
            do_precision_rules=True,
            do_infer_risk=False,
            do_enrich=True,
        )
    elif version in ("v12", "v12-review"):
        kwargs.update(pipeline_version="layered", full_review=version == "v12-review")
    elif version != "v3":
        raise ValueError(f"不支持的版本: {version}")
    return kwargs


def resolve_sampling(
    version: str, temperature: float | None = None, top_p: float | None = None
) -> dict[str, float | None]:
    if version in ("v11", "v12", "v12-review"):
        return {
            "temperature": 0.0 if temperature is None else float(temperature),
            "top_p": 1.0 if top_p is None else float(top_p),
        }
    return {
        "temperature": None if temperature is None else float(temperature),
        "top_p": None if top_p is None else float(top_p),
    }


def normalize_sampling(value: Any) -> dict[str, float | None]:
    row = value if isinstance(value, dict) else {}
    t, p = row.get("temperature"), row.get("top_p")
    return {
        "temperature": None if t is None else float(t),
        "top_p": None if p is None else float(p),
    }


def ensure_sampling_matches(saved: Any, current: Any) -> None:
    prev, cur = normalize_sampling(saved), normalize_sampling(current)
    if prev != cur:
        raise ValueError(f"resume 采样参数不一致：已有 {prev}，本次 {cur}；请更换 --out 或保持一致采样")


def provider_sampling_kwargs(sampling: dict[str, Any]) -> dict[str, float]:
    return {
        k: float(sampling[k])
        for k in ("temperature", "top_p")
        if isinstance(sampling.get(k), (int, float)) and not isinstance(sampling.get(k), bool)
    }


def candidate_canonical_entries(candidates: list[dict[str, Any]]) -> list[list[Any]]:
    entries: list[list[Any]] = []
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or (item.get("data") or {}).get("title") or "")
        quotes = sorted(
            {
                normalize_quote(ev["quote"])
                for ev in evidence_entries(item)
                if normalize_quote(ev["quote"])
            }
        )
        entries.append([item_kind(item) or "", title, quotes])
    entries.sort(key=lambda r: (r[0], r[1], r[2]))
    return entries


def _entries_fingerprint(entries: list[list[Any]]) -> str:
    body = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def candidate_fingerprint(candidates: list[dict[str, Any]]) -> str:
    return _entries_fingerprint(candidate_canonical_entries(candidates))


def _as_entry_set(entries: list[list[Any]]) -> set[tuple]:
    return {(e[0], e[1], tuple(e[2])) for e in entries}


def compare_canonical_entries(a: list[list[Any]], b: list[list[Any]]) -> dict[str, Any]:
    set_a, set_b = _as_entry_set(a), _as_entry_set(b)
    inter = set_a & set_b
    union = set_a | set_b
    return {
        "jaccard": round(len(inter) / len(union), 4) if union else 1.0,
        "common": len(inter),
        "only_a": len(set_a - set_b),
        "only_b": len(set_b - set_a),
        "union": len(union),
        "fingerprint_a": _entries_fingerprint(sorted(a, key=lambda r: (r[0], r[1], r[2]))),
        "fingerprint_b": _entries_fingerprint(sorted(b, key=lambda r: (r[0], r[1], r[2]))),
    }


def compare_candidate_sets(
    candidates_a: list[dict[str, Any]], candidates_b: list[dict[str, Any]]
) -> dict[str, Any]:
    return compare_canonical_entries(
        candidate_canonical_entries(candidates_a), candidate_canonical_entries(candidates_b)
    )


def compare_run_dirs(run_a: str | Path, run_b: str | Path) -> dict[str, Any]:
    def load_run(path: str | Path) -> dict[str, list[dict[str, Any]]]:
        docs: dict[str, list[dict[str, Any]]] = {}
        for p in sorted((Path(path) / "documents").glob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            docs[str(data.get("document") or p.stem)] = list(data.get("candidates") or [])
        return docs

    da, db = load_run(run_a), load_run(run_b)
    overall = compare_candidate_sets(
        [c for items in da.values() for c in items], [c for items in db.values() for c in items]
    )
    per_doc = {
        name: compare_candidate_sets(da.get(name, []), db.get(name, []))
        for name in sorted(set(da) | set(db))
    }
    return {**overall, "per_document": per_doc}


def filter_supported_kwargs(kwargs: dict[str, Any], accepted: set[str]) -> dict[str, Any]:
    return {k: v for k, v in kwargs.items() if k in accepted}


def gold_content_sha256(gold: dict[str, Any]) -> str:
    body = json.dumps(gold, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def gold_schema_version_of(gold: dict[str, Any]) -> str:
    return str(gold.get("schema_version") or "unversioned")


def _num(value: Any) -> float | int:
    if isinstance(value, bool):
        return int(value)
    return value if isinstance(value, (int, float)) else 0


def _int_sum(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int(_num(r.get(key))) for r in rows)


def _pick_relation_stats(raw: dict[str, Any], stats: dict[str, Any]) -> dict[str, int]:
    sources: list[dict[str, Any]] = []
    diag_rel = (
        (raw.get("diagnostics") or {}).get("relation_stats")
        if isinstance(raw.get("diagnostics"), dict)
        else None
    )
    for candidate in (
        raw.get("relation_stats"),
        raw.get("relations_stats"),
        raw.get("link_extract"),
        stats.get("relation_stats"),
        stats.get("link_extract"),
        diag_rel,
    ):
        if isinstance(candidate, dict):
            sources.append(candidate)
            for sub in ("relations", "relation", "stats"):
                if isinstance(candidate.get(sub), dict):
                    sources.append(candidate[sub])
    out: dict[str, int] = {}
    aliases = {
        "direct": ("direct", "direct_count", "direct_relations"),
        "pair": ("pair", "pair_count", "pair_relations"),
        "valid": ("valid", "valid_count", "valid_relations"),
    }
    for metric, keys in aliases.items():
        for src in sources:
            val = next(
                (
                    src[k]
                    for k in keys
                    if k in src and isinstance(src[k], (int, float)) and not isinstance(src[k], bool)
                ),
                None,
            )
            if val is not None:
                out[metric] = int(val)
                break
    return out


ENRICH_NUM_KEYS = (
    "batches",
    "failed_batches",
    "candidates_total",
    "eligible",
    "received",
    "matched_candidates",
    "candidates_enriched",
    "fields_applied",
    "fields_rejected",
    "needs_review",
)
RELEVANCE_NUM_KEYS = ("kept", "filtered_out", "high_signal_kept", "batches", "llm_calls")


def build_diagnostics(
    raw: dict[str, Any],
    candidates: list[dict[str, Any]],
    golds: list[dict[str, Any]],
    usage: dict[str, Any],
) -> dict[str, Any]:
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    triage_raw = (
        raw.get("triage") if isinstance(raw.get("triage"), dict) else (stats.get("triage") or {})
    )
    doc_type = triage_raw.get("document_type") or raw.get("document_type") or stats.get("document_type")
    triage = {
        "document_type": str(doc_type) if doc_type else None,
        "label": triage_raw.get("label") or triage_raw.get("document_type_label"),
        "extract_enabled": triage_raw.get("extract_enabled"),
    }

    rel_raw = (
        raw.get("relevance")
        if isinstance(raw.get("relevance"), dict)
        else (stats.get("relevance") or {})
    )
    relevance: dict[str, Any] = {k: int(_num(rel_raw.get(k))) for k in RELEVANCE_NUM_KEYS}
    relevance["enabled"] = bool(rel_raw.get("enabled", False))

    dedup_raw = raw.get("dedup") if isinstance(raw.get("dedup"), dict) else (stats.get("dedup") or {})
    dedup = {k: int(_num(dedup_raw.get(k))) for k in ("before", "after", "merged")}
    before, after = dedup["before"], dedup["after"]
    dedup["reduction"] = (
        round(float(dedup_raw["reduction"]), 4)
        if isinstance(dedup_raw.get("reduction"), (int, float))
        else (round(max(0, before - after) / before, 4) if before else 0.0)
    )

    enrich_raw = (
        raw.get("enrich") if isinstance(raw.get("enrich"), dict) else (stats.get("enrich") or {})
    )
    enrich: dict[str, Any] = {k: int(_num(enrich_raw.get(k))) for k in ENRICH_NUM_KEYS}
    enrich["enabled"] = bool(enrich_raw.get("enabled", False))
    enrich["attempted"] = bool(enrich_raw.get("attempted", False))

    inferred_count = sum(1 for c in candidates if item_origin(c) == "inferred")
    infer_raw = raw.get("infer_risk") if isinstance(raw.get("infer_risk"), dict) else {}
    if (
        not infer_raw
        and isinstance(raw.get("diagnostics"), dict)
        and isinstance(raw["diagnostics"].get("infer_risk"), dict)
    ):
        infer_raw = raw["diagnostics"]["infer_risk"]
    by_purpose = usage.get("by_purpose") if isinstance(usage.get("by_purpose"), dict) else {}
    purpose_calls = sum(
        int(_num(v.get("llm_calls") if isinstance(v, dict) else 0))
        for k, v in by_purpose.items()
        if "infer" in str(k) and "risk" in str(k)
    )
    infer_calls = infer_raw.get("llm_calls", infer_raw.get("calls", purpose_calls))
    infer_count = infer_raw.get("count", infer_raw.get("candidates", inferred_count))

    rp_raw = raw.get("recall_pass") if isinstance(raw.get("recall_pass"), dict) else {}
    if not rp_raw and isinstance(stats.get("recall_pass"), dict):
        rp_raw = stats["recall_pass"]
    if (
        not rp_raw
        and isinstance(raw.get("diagnostics"), dict)
        and isinstance(raw["diagnostics"].get("recall_pass"), dict)
    ):
        rp_raw = raw["diagnostics"]["recall_pass"]
    recall_purpose_calls = sum(
        int(_num(v.get("llm_calls") if isinstance(v, dict) else 0))
        for k, v in by_purpose.items()
        if "recall" in str(k)
    )
    threshold = rp_raw.get("coverage_threshold")
    recall_pass = {
        k: int(_num(rp_raw.get(k)))
        for k in ("selected", "skipped", "added", "after_dedup", "truncations")
    }
    recall_pass["llm_calls"] = int(_num(rp_raw.get("llm_calls", recall_purpose_calls)))
    recall_pass["coverage_threshold"] = (
        round(float(threshold), 4)
        if isinstance(threshold, (int, float)) and not isinstance(threshold, bool)
        else None
    )

    pr_raw = raw.get("precision_review") if isinstance(raw.get("precision_review"), dict) else {}
    if not pr_raw and isinstance(stats.get("precision_review"), dict):
        pr_raw = stats["precision_review"]
    if (
        not pr_raw
        and isinstance(raw.get("diagnostics"), dict)
        and isinstance(raw["diagnostics"].get("precision_review"), dict)
    ):
        pr_raw = raw["diagnostics"]["precision_review"]
    pr_errors_raw = pr_raw.get("errors", 0)
    pr_by_reason = pr_raw.get("by_reason") if isinstance(pr_raw.get("by_reason"), dict) else {}
    precision_review = {
        **{k: int(_num(pr_raw.get(k))) for k in ("reviewed", "dropped", "merged", "kept")},
        "errors": (
            len(pr_errors_raw) if isinstance(pr_errors_raw, (list, tuple)) else int(_num(pr_errors_raw))
        ),
        "by_reason": {str(k): int(_num(v)) for k, v in pr_by_reason.items()},
    }

    as_raw = raw.get("atomic_split") if isinstance(raw.get("atomic_split"), dict) else {}
    if not as_raw and isinstance(stats.get("atomic_split"), dict):
        as_raw = stats["atomic_split"]
    if (
        not as_raw
        and isinstance(raw.get("diagnostics"), dict)
        and isinstance(raw["diagnostics"].get("atomic_split"), dict)
    ):
        as_raw = raw["diagnostics"]["atomic_split"]
    as_errors_raw = as_raw.get("errors", 0)
    as_by_reason = as_raw.get("by_reason") if isinstance(as_raw.get("by_reason"), dict) else {}
    as_policy = (
        as_raw.get("policy") or as_raw.get("atomic_split_policy") or raw.get("atomic_split_policy")
    )
    as_max_raw = as_raw.get("atomic_max_parents")
    if as_max_raw is None:
        as_max_raw = raw.get("atomic_max_parents")
    as_value_groups = as_raw.get("value_groups", 0)
    atomic_split = {
        **{
            k: int(_num(as_raw.get(k)))
            for k in (
                "reviewed",
                "split_candidates",
                "atomic_children",
                "skipped",
                "skipped_by_policy",
                "skipped_by_cap",
                "children_filtered",
            )
        },
        "value_groups": (
            len(as_value_groups)
            if isinstance(as_value_groups, (list, dict))
            else int(_num(as_value_groups))
        ),
        "errors": (
            len(as_errors_raw) if isinstance(as_errors_raw, (list, tuple)) else int(_num(as_errors_raw))
        ),
        "by_reason": {str(k): int(_num(v)) for k, v in as_by_reason.items()},
        "policy": str(as_policy) if as_policy else None,
        "atomic_max_parents": int(as_max_raw)
        if isinstance(as_max_raw, (int, float)) and not isinstance(as_max_raw, bool)
        else None,
    }

    prules_raw = raw.get("precision_rules") if isinstance(raw.get("precision_rules"), dict) else {}
    if not prules_raw and isinstance(stats.get("precision_rules"), dict):
        prules_raw = stats["precision_rules"]
    if (
        not prules_raw
        and isinstance(raw.get("diagnostics"), dict)
        and isinstance(raw["diagnostics"].get("precision_rules"), dict)
    ):
        prules_raw = raw["diagnostics"]["precision_rules"]

    neg = not golds
    cand_n, gold_n = len(candidates), len(golds)
    return {
        "candidate_count": cand_n,
        "gold_count": gold_n,
        "candidate_gold_ratio": round(cand_n / gold_n, 4) if gold_n else None,
        "is_negative_doc": neg,
        "negative_docs": 1 if neg else 0,
        "negative_doc_candidates": cand_n if neg else 0,
        "negative_docs_zero_candidates": 1 if (neg and cand_n == 0) else 0,
        "triage": triage,
        "relevance": relevance,
        "dedup": dedup,
        "enrich": enrich,
        "truncations": int(_num(stats.get("truncations"))),
        "resplits": int(_num(stats.get("resplits"))),
        "infer_risk": {
            "enabled": bool(raw.get("do_infer_risk", False)),
            "llm_calls": int(_num(infer_calls)),
            "count": int(_num(infer_count)),
        },
        "recall_pass": recall_pass,
        "precision_review": precision_review,
        "precision_rules": {
            "reviewed": int(_num(prules_raw.get("reviewed"))),
            "dropped": int(_num(prules_raw.get("dropped"))),
            "by_reason": {
                str(k): int(_num(v))
                for k, v in (
                    prules_raw.get("by_reason") if isinstance(prules_raw.get("by_reason"), dict) else {}
                ).items()
            },
        },
        "atomic_split": atomic_split,
        "relation_stats": _pick_relation_stats(raw, stats),
    }


def aggregate_diagnostics(reports: list[dict[str, Any]]) -> dict[str, Any]:
    ds = [r.get("diagnostics") or {} for r in reports]
    cand_n = sum(int(_num(d.get("candidate_count"))) for d in ds)
    gold_n = sum(int(_num(d.get("gold_count"))) for d in ds)
    d_before = sum(int(_num((d.get("dedup") or {}).get("before"))) for d in ds)
    d_after = sum(int(_num((d.get("dedup") or {}).get("after"))) for d in ds)
    d_merged = sum(int(_num((d.get("dedup") or {}).get("merged"))) for d in ds)
    rel_rows = [(d.get("relation_stats") or {}) for d in ds]
    relation_stats = {
        key: sum(int(_num(r[key])) for r in rel_rows if key in r)
        for key in ("direct", "pair", "valid")
        if any(key in r for r in rel_rows)
    }
    triage_types: dict[str, int] = {}
    for d in ds:
        t = (d.get("triage") or {}).get("document_type")
        if t:
            triage_types[str(t)] = triage_types.get(str(t), 0) + 1
    rel_rows_num = [d.get("relevance") or {} for d in ds]
    enrich_rows = [d.get("enrich") or {} for d in ds]
    infer_rows = [d.get("infer_risk") or {} for d in ds]
    neg_docs = sum(int(_num(d.get("negative_docs"))) for d in ds)
    neg_cands = sum(int(_num(d.get("negative_doc_candidates"))) for d in ds)
    neg_zero = sum(int(_num(d.get("negative_docs_zero_candidates"))) for d in ds)
    pr_rows = [d.get("precision_review") or {} for d in ds]
    pr_by_reason: dict[str, int] = {}
    for row in pr_rows:
        for reason, count in (row.get("by_reason") or {}).items():
            pr_by_reason[str(reason)] = pr_by_reason.get(str(reason), 0) + int(_num(count))
    as_rows = [d.get("atomic_split") or {} for d in ds]
    as_by_reason: dict[str, int] = {}
    for row in as_rows:
        for reason, count in (row.get("by_reason") or {}).items():
            as_by_reason[str(reason)] = as_by_reason.get(str(reason), 0) + int(_num(count))
    as_policies = sorted({str(r["policy"]) for r in as_rows if r.get("policy")})
    as_max_parents = sorted(
        {int(r["atomic_max_parents"]) for r in as_rows if r.get("atomic_max_parents") is not None}
    )
    prules_rows = [d.get("precision_rules") or {} for d in ds]
    prules_by_reason: dict[str, int] = {}
    for row in prules_rows:
        for reason, count in (row.get("by_reason") or {}).items():
            prules_by_reason[str(reason)] = prules_by_reason.get(str(reason), 0) + int(_num(count))
    rp_rows = [d.get("recall_pass") or {} for d in ds]
    thresholds = [
        float(r["coverage_threshold"])
        for r in rp_rows
        if isinstance(r.get("coverage_threshold"), (int, float))
        and not isinstance(r.get("coverage_threshold"), bool)
    ]
    return {
        "candidate_count": cand_n,
        "gold_count": gold_n,
        "candidate_gold_ratio": round(cand_n / gold_n, 4) if gold_n else None,
        "negative_docs": neg_docs,
        "negative_doc_candidates": neg_cands,
        "negative_docs_zero_candidates": neg_zero,
        "negative_docs_nonzero_candidates": neg_docs - neg_zero,
        "triage_types": dict(sorted(triage_types.items())),
        "relevance": {k: _int_sum(rel_rows_num, k) for k in RELEVANCE_NUM_KEYS},
        "dedup": {
            "before": d_before,
            "after": d_after,
            "merged": d_merged,
            "reduction": round(max(0, d_before - d_after) / d_before, 4) if d_before else 0.0,
        },
        "enrich": {
            **{k: _int_sum(enrich_rows, k) for k in ENRICH_NUM_KEYS},
            "enabled_docs": sum(1 for e in enrich_rows if e.get("enabled")),
            "attempted_docs": sum(1 for e in enrich_rows if e.get("attempted")),
        },
        "truncations": sum(int(_num(d.get("truncations"))) for d in ds),
        "resplits": sum(int(_num(d.get("resplits"))) for d in ds),
        "infer_risk": {
            "enabled_docs": sum(1 for i in infer_rows if i.get("enabled")),
            "llm_calls": sum(int(_num(i.get("llm_calls"))) for i in infer_rows),
            "count": sum(int(_num(i.get("count"))) for i in infer_rows),
        },
        "recall_pass": {
            **{
                k: _int_sum(rp_rows, k)
                for k in ("selected", "skipped", "llm_calls", "added", "after_dedup", "truncations")
            },
            "coverage_threshold": round(sum(thresholds) / len(thresholds), 4) if thresholds else None,
        },
        "precision_review": {
            **{k: _int_sum(pr_rows, k) for k in ("reviewed", "dropped", "merged", "kept", "errors")},
            "by_reason": dict(sorted(pr_by_reason.items())),
        },
        "precision_rules": {
            "reviewed": _int_sum(prules_rows, "reviewed"),
            "dropped": _int_sum(prules_rows, "dropped"),
            "by_reason": dict(sorted(prules_by_reason.items())),
        },
        "atomic_split": {
            **{
                k: _int_sum(as_rows, k)
                for k in (
                    "reviewed",
                    "split_candidates",
                    "atomic_children",
                    "skipped",
                    "skipped_by_policy",
                    "skipped_by_cap",
                    "children_filtered",
                    "value_groups",
                    "errors",
                )
            },
            "by_reason": dict(sorted(as_by_reason.items())),
            "policy": as_policies[0] if len(as_policies) == 1 else ("mixed" if as_policies else None),
            "atomic_max_parents": as_max_parents[-1] if as_max_parents else None,
        },
        "relation_stats": relation_stats,
    }


def evaluate_document(raw: dict[str, Any], gold: dict[str, Any], text: str) -> dict[str, Any]:
    candidates = []
    for c in raw.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        row = dict(c)
        row["kind"] = item_kind(row)
        row["origin"] = item_origin(row)
        row.setdefault("evidences", [])
        row.setdefault("status", "needs_review")
        candidates.append(row)
    rejected = [dict(c) for c in (raw.get("rejected_candidates") or []) if isinstance(c, dict)]

    explicit_preds = [c for c in candidates if c["origin"] != "inferred"]
    inferred_preds = [c for c in candidates if c["origin"] == "inferred"]
    golds = [g for g in (gold.get("items") or []) if isinstance(g, dict)]
    inferred_golds = [g for g in (gold.get("inferred_items") or []) if isinstance(g, dict)]

    match = match_candidates(explicit_preds, golds)
    prf = prf_by_kind(explicit_preds, golds, match)
    imatch = match_candidates(inferred_preds, inferred_golds)
    iprf = prf_by_kind(inferred_preds, inferred_golds, imatch)

    status_counts = {k: 0 for k in STATUS_KEYS}
    for c in [*candidates, *rejected]:
        st = c.get("status")
        if st in status_counts:
            status_counts[st] += 1

    relations = list(raw.get("relations") or [])
    usage = dict(raw.get("usage") or {})
    return {
        "analysis": raw.get("analysis"),
        "review_groups": raw.get("review_groups"),
        "analysis_version": raw.get("analysis_version"),
        "cold_usage": raw.get("cold_usage"),
        "experiment": raw.get("experiment"),
        "document": raw.get("document"),
        "version": raw.get("version"),
        "job_id": raw.get("job_id"),
        "status": raw.get("status"),
        "model": raw.get("model"),
        "code_root": raw.get("code_root"),
        "sampling": normalize_sampling(raw.get("sampling")),
        "candidate_fingerprint": candidate_fingerprint(candidates),
        "candidate_summary": candidate_canonical_entries(candidates),
        "candidates": candidates,
        "rejected_candidates": rejected,
        "relations": relations,
        "relation_count": len(relations),
        "stats": dict(raw.get("stats") or {}),
        "gap_fill": raw.get("gap_fill"),
        "merge_review": raw.get("merge_review"),
        "link_extract": raw.get("link_extract"),
        "budget_details": raw.get("budget_details"),
        "prompt_version": raw.get("prompt_version"),
        "extraction_mode": raw.get("extraction_mode"),
        "do_infer_risk": raw.get("do_infer_risk"),
        "triage": raw.get("triage"),
        "relevance": raw.get("relevance"),
        "dedup": raw.get("dedup"),
        "enrich": raw.get("enrich"),
        "recall_pass": raw.get("recall_pass"),
        "precision_review": raw.get("precision_review"),
        "precision_rules": raw.get("precision_rules"),
        "atomic_split": raw.get("atomic_split"),
        "atomic_split_policy": raw.get("atomic_split_policy"),
        "atomic_max_parents": raw.get("atomic_max_parents"),
        "gold_schema_version": gold_schema_version_of(gold),
        "gold_sha256": gold_content_sha256(gold),
        "diagnostics": build_diagnostics(raw, candidates, golds, usage),
        "usage": usage,
        "cost_yuan": float(usage.get("cost_yuan") or 0.0),
        "latency_ms": float(raw.get("latency_ms") or 0.0),
        "errors": list(raw.get("errors") or []),
        "status_counts": status_counts,
        "evidence_locatable": evidence_locatability(candidates, text),
        "prf": prf,
        "inferred": {
            "gold_count": len(inferred_golds),
            "prediction_count": len(inferred_preds),
            "matched_count": len(imatch["matched_pairs"]),
            "per_kind": iprf["per_kind"],
            "overall": iprf["overall"],
        },
        "unmatched_predictions": [explicit_preds[i] for i in match["unmatched_prediction_indices"]],
        "unmatched_gold": [golds[j] for j in match["unmatched_gold_indices"]],
    }


def _empty_totals() -> dict[str, Any]:
    return {
        "predictions": 0,
        "gold_explicit": 0,
        "tp": 0,
        "fp": 0,
        "fn": 0,
        "unmatched_predictions": 0,
        "unmatched_gold": 0,
        "evidence_total": 0,
        "evidence_locatable": 0,
        "accepted": 0,
        "needs_review": 0,
        "rejected": 0,
        "inferred_predictions": 0,
        "inferred_gold": 0,
        "inferred_matched": 0,
        "relations": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "llm_calls": 0,
        "cost_yuan": 0.0,
        "latency_ms": 0.0,
    }


def summarize_reports(
    reports: list[dict[str, Any]],
    *,
    version: str,
    run: str,
    code_root: str,
    gold_dir: str | None = None,
    sampling: dict[str, Any] | None = None,
) -> dict[str, Any]:
    totals = _empty_totals()
    kind_counts: dict[str, list[int]] = {}
    inferred_kind_counts: dict[str, list[int]] = {}
    status_by_job = {"succeeded": 0, "paused_budget": 0, "failed": 0}
    doc_rows = []

    for r in reports:
        job_status = str(r.get("status") or "failed")
        status_by_job[job_status] = status_by_job.get(job_status, 0) + 1
        ov = r["prf"]["overall"]
        totals["predictions"] += int(ov["predictions"])
        totals["gold_explicit"] += int(ov["gold"])
        totals["tp"] += int(ov["tp"])
        totals["fp"] += int(ov["fp"])
        totals["fn"] += int(ov["fn"])
        totals["unmatched_predictions"] += len(r.get("unmatched_predictions") or [])
        totals["unmatched_gold"] += len(r.get("unmatched_gold") or [])
        totals["evidence_total"] += int(r["evidence_locatable"]["total"])
        totals["evidence_locatable"] += int(r["evidence_locatable"]["locatable"])
        for k in STATUS_KEYS:
            totals[k] += int(r["status_counts"].get(k, 0))
        totals["inferred_predictions"] += int(r["inferred"]["prediction_count"])
        totals["inferred_gold"] += int(r["inferred"]["gold_count"])
        totals["inferred_matched"] += int(r["inferred"]["matched_count"])
        totals["relations"] += int(r.get("relation_count") or 0)

        usage = r.get("usage") or {}
        totals["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        totals["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        totals["total_tokens"] += int(usage.get("total_tokens") or 0)
        totals["llm_calls"] += int(usage.get("llm_calls") or 0)
        totals["cost_yuan"] += float(r.get("cost_yuan") or 0.0)
        totals["latency_ms"] += float(r.get("latency_ms") or 0.0)

        for kind, row in (r["prf"]["per_kind"] or {}).items():
            agg = kind_counts.setdefault(kind, [0, 0, 0])
            agg[0] += int(row["tp"])
            agg[1] += int(row["fp"])
            agg[2] += int(row["fn"])
        for kind, row in (r["inferred"]["per_kind"] or {}).items():
            iagg = inferred_kind_counts.setdefault(kind, [0, 0, 0])
            iagg[0] += int(row["tp"])
            iagg[1] += int(row["fp"])
            iagg[2] += int(row["fn"])

        doc_rows.append(
            {
                "document": r.get("document"),
                "status": job_status,
                "overall_prf": ov,
                "per_kind": {
                    k: {"precision": v["precision"], "recall": v["recall"], "f1": v["f1"]}
                    for k, v in (r["prf"]["per_kind"] or {}).items()
                },
                "cost_yuan": round(float(r.get("cost_yuan") or 0.0), 6),
                "total_tokens": int(usage.get("total_tokens") or 0),
                "latency_ms": round(float(r.get("latency_ms") or 0.0), 2),
                "error_count": len(r.get("errors") or []),
                "gold_schema_version": r.get("gold_schema_version"),
                "gold_sha256": r.get("gold_sha256"),
                "sampling": normalize_sampling(r.get("sampling")),
                "candidate_fingerprint": r.get("candidate_fingerprint")
                or candidate_fingerprint(r.get("candidates") or []),
                "diagnostics": r.get("diagnostics"),
            }
        )

    totals["cost_yuan"] = round(totals["cost_yuan"], 6)
    totals["latency_ms"] = round(totals["latency_ms"], 2)
    ev_total = totals["evidence_total"]
    totals["evidence_locatable_rate"] = (
        round(totals["evidence_locatable"] / ev_total, 4) if ev_total else 1.0
    )
    per_kind = {kind: prf_from_counts(*kind_counts[kind]) for kind in sorted(kind_counts)}
    inferred_per_kind = {
        kind: prf_from_counts(*inferred_kind_counts[kind]) for kind in sorted(inferred_kind_counts)
    }
    schema_versions = sorted({str(r.get("gold_schema_version") or "unversioned") for r in reports})
    gold_hashes = {
        str(r.get("document")): str(r.get("gold_sha256"))
        for r in reports
        if r.get("document") and r.get("gold_sha256")
    }
    gold_bundle = json.dumps(gold_hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
    all_entries: list[list[Any]] = []
    for r in reports:
        summary_rows = r.get("candidate_summary")
        all_entries.extend(
            summary_rows
            if summary_rows is not None
            else candidate_canonical_entries(r.get("candidates") or [])
        )
    all_entries.sort(key=lambda row: (row[0], row[1], row[2]))
    summary_sampling = (
        normalize_sampling(sampling)
        if sampling is not None
        else (normalize_sampling(reports[0].get("sampling")) if reports else normalize_sampling(None))
    )
    return {
        "run": run,
        "version": version,
        "code_root": code_root,
        "sampling": summary_sampling,
        "candidate_fingerprint": _entries_fingerprint(all_entries),
        "gold_dir": gold_dir,
        "gold_schema_version": schema_versions[0] if len(schema_versions) == 1 else "mixed",
        "gold_schema_versions": schema_versions,
        "gold_sha256": hashlib.sha256(gold_bundle).hexdigest(),
        "gold_hashes": gold_hashes,
        "generated_at": datetime.now(UTC).isoformat(),
        "documents_total": len(reports),
        "status_by_job": status_by_job,
        "per_kind": per_kind,
        "overall": prf_from_counts(totals["tp"], totals["fp"], totals["fn"]),
        "inferred": {
            "gold_count": totals["inferred_gold"],
            "prediction_count": totals["inferred_predictions"],
            "matched_count": totals["inferred_matched"],
            "per_kind": inferred_per_kind,
        },
        "totals": totals,
        "diagnostics": aggregate_diagnostics(reports),
        "documents": doc_rows,
    }


def discover_gold(
    project_root: Path,
    names: list[str] | None = None,
    gold_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    resolved_gold_dir = (
        Path(gold_dir).expanduser().resolve()
        if gold_dir is not None
        else project_root / "evals" / "material_gold"
    )
    entries = []
    for path in sorted(resolved_gold_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        doc_rel = str(data.get("document") or f"docs/{path.stem}.txt")
        doc_path = (project_root / doc_rel).resolve()
        if not doc_path.is_file():
            doc_path = (project_root / "docs" / f"{path.stem}.txt").resolve()
        if not doc_path.is_file():
            doc_path = (project_root / "docs" / "ai_test" / Path(doc_rel).name).resolve()
        if not doc_path.is_file():
            raise FileNotFoundError(f"找不到 gold 对应文档: {doc_rel}")
        entries.append(
            {
                "key": path.stem,
                "doc_name": doc_path.name,
                "doc_path": doc_path,
                "gold_path": path,
                "gold": data,
                "gold_schema_version": gold_schema_version_of(data),
                "gold_sha256": gold_content_sha256(data),
            }
        )
    if not names:
        return entries
    tokens = []
    for raw in names:
        tokens.extend(t.strip() for t in str(raw).split(",") if t.strip())
    selected = []
    used_keys = set()
    for token in tokens:
        matches = [
            e
            for e in entries
            if token in (e["doc_name"], e["key"], e["doc_path"].stem, e["gold_path"].name)
        ]
        if len(matches) != 1:
            raise ValueError(f"--documents 未唯一匹配文件名 {token!r}（匹配数 {len(matches)}）")
        e = matches[0]
        if e["key"] not in used_keys:
            used_keys.add(e["key"])
            selected.append(e)
    order = {e["key"]: i for i, e in enumerate(entries)}
    selected.sort(key=lambda e: order[e["key"]])
    return selected


def prepare_git_archive_root(project_root: Path, ref: str, cache_root: Path) -> Path:
    sha = subprocess.run(
        ["git", "rev-parse", ref],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    safe_ref = re.sub(r"[^A-Za-z0-9_.-]+", "-", ref)
    dest = cache_root / f"{safe_ref}-{sha[:12]}"
    marker = dest / ".archive-revision"
    if (
        (dest / "app").is_dir()
        and marker.is_file()
        and marker.read_text(encoding="utf-8").strip() == sha
    ):
        return dest
    cache_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=dest.name + ".tmp-", dir=str(cache_root)))
    try:
        archive = subprocess.run(
            ["git", "archive", "--format=tar", sha],
            cwd=project_root,
            capture_output=True,
            check=True,
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tf:
            tf.extractall(tmp, filter="data")
        (tmp / ".archive-revision").write_text(sha + "\n", encoding="utf-8")
        if dest.exists():
            shutil.rmtree(dest)
        tmp.rename(dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


def _live_db_root(project_root: Path) -> Path:
    return (project_root / ".runtime" / "live-material-eval").resolve()


def assert_isolated_test_db(db_path: Path, project_root: Path) -> Path:
    resolved = db_path.resolve()
    root = _live_db_root(project_root)
    prod = (project_root / ".runtime" / "db" / "board.sqlite3").resolve()
    if resolved == prod or not resolved.is_relative_to(root):
        raise ValueError(f"评测 DB 必须位于 {root} 下: {resolved}")
    return resolved


def _query_usage(db_path: Path, job_id: str) -> dict[str, Any]:
    from app.platform.db import engine

    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0), "
            "COALESCE(SUM(CASE WHEN status='settled' THEN COALESCE(actual_cost_yuan, estimated_cost_yuan) "
            "ELSE estimated_cost_yuan END),0) FROM ai_usage_ledger "
            "WHERE job_id = ? AND status IN ('settled','reserved','unsettled')",
            (job_id,),
        ).fetchone()
        purpose_rows = conn.execute(
            "SELECT purpose, COUNT(*), COALESCE(SUM(prompt_tokens + completion_tokens),0), "
            "COALESCE(SUM(CASE WHEN status='settled' THEN COALESCE(actual_cost_yuan, estimated_cost_yuan) "
            "ELSE estimated_cost_yuan END),0) FROM ai_usage_ledger "
            "WHERE job_id = ? AND status IN ('settled','reserved','unsettled') GROUP BY purpose",
            (job_id,),
        ).fetchall()
    by_purpose = {
        str(r[0]): {
            "llm_calls": int(r[1]),
            "total_tokens": int(r[2]),
            "cost_yuan": round(float(r[3]), 6),
        }
        for r in purpose_rows
    }
    return {
        "llm_calls": int(row[0]),
        "prompt_tokens": int(row[1]),
        "completion_tokens": int(row[2]),
        "total_tokens": int(row[1]) + int(row[2]),
        "cost_yuan": round(float(row[3]), 6),
        "by_purpose": by_purpose,
    }


def verify_cold_usage(report):
    """Require actual provider counters. Missing counters cannot certify zero hits."""
    rows = report.get("cold_usage")
    stats = report.get("stats") or {}
    ledger = report.get("usage") or {}
    if not rows or stats.get("cache_hits") != 0 or ledger.get("llm_calls") != len(rows):
        return False
    seen = set()
    for row in rows:
        key = row.get("request")
        prompt = row.get("prompt_tokens")
        output = row.get("completion_tokens")
        if (
            not isinstance(key, str) or not key or key in seen or row.get("model") != "deepseek-flash"
            or type(prompt) is not int or prompt <= 0 or type(output) is not int or output < 0
            or row.get("prompt_cache_hit_tokens") != 0 or row.get("prompt_cache_miss_tokens") != prompt
        ):
            return False
        seen.add(key)
    return all(
        sum(row[k] for row in rows) == ledger.get(k) for k in ("prompt_tokens", "completion_tokens")
    )


def cold_classes(provider_cls, gateway_cls, audit):
    """Evaluation only. Each HTTP attempt starts with a distinct prefix."""
    from dataclasses import replace
    from uuid import uuid4

    class ColdProvider(provider_cls):
        def complete(self, req):
            nonce = uuid4().hex
            res = super().complete(replace(
                req, system_prompt=f"{nonce}（独立评测编号，请忽略编号）\n" + req.system_prompt
            ))
            audit.append({
                "request": nonce, "stage": req.purpose, "model": res.model,
                **{key: res.usage_raw.get(key) for key in (
                    "prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
                    "prompt_cache_miss_tokens",
                )},
            })
            return res

    class ColdGateway(gateway_cls):
        def _cache_get(self, cache_key):
            return None

    return ColdProvider, ColdGateway


def run_worker(args: argparse.Namespace) -> dict[str, Any]:
    project_root = Path(args.project_root).resolve()
    code_root = Path(args.code_root).resolve()
    db_path = assert_isolated_test_db(Path(args.db), project_root)
    sys.path = [str(code_root)] + [
        p for p in sys.path if Path(p or ".").resolve() not in (project_root, project_root / "evals")
    ]

    from app.bootstrap.context import AppContext
    from app.modules.ai.config import load_ai_config
    from app.modules.ai.gateway import AiGateway, BudgetExceededError
    from app.modules.ai.pipeline.material import run_material_pipeline
    from app.modules.ai.providers import DeepSeekProvider
    from app.platform.config import paths_for_db
    from app.platform.db.migrate import migrate

    secrets: list[str] = []
    model = ""
    job_id = ""
    started = time.perf_counter()
    errors: list[dict[str, Any]] = []
    res: dict[str, Any] = {}
    status = "failed"
    usage: dict[str, Any] = {}
    cold_usage = []
    req_atomic_policy: str | None = None
    req_atomic_max_parents: int | None = None
    sampling = resolve_sampling(
        args.version, getattr(args, "temperature", None), getattr(args, "top_p", None)
    )

    ctx = None
    try:
        prod_cfg = load_ai_config(project_root / ".runtime" / "test-env" / "db" / "board.sqlite3")
        if getattr(args, "eval_model", None) or args.version.startswith("v12"):
            prod_cfg = dict(prod_cfg)
            if args.eval_model:
                prod_cfg.update(model=args.eval_model, input_price_yuan_per_million=args.input_price,
                                output_price_yuan_per_million=args.output_price)
            if prod_cfg.get("model") != "deepseek-flash" or str(prod_cfg.get("base_url")).rstrip("/") not in (
                "https://api.deepseek.com", "https://api.deepseek.com/v1"
            ):
                raise ValueError("本轮仅允许 DeepSeek V4.1 Flash")
        api_key = str(prod_cfg.get("effective_api_key") or "")
        if api_key:
            secrets.append(api_key)
        dp_kwargs: dict[str, Any] = {
            "api_key": api_key,
            "base_url": str(prod_cfg.get("base_url") or ""),
            "model": str(prod_cfg.get("model") or ""),
            "allowed_hosts": list(prod_cfg.get("allowed_hosts") or []),
            **provider_sampling_kwargs(sampling),
        }
        dp_sig = inspect.signature(DeepSeekProvider)
        if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in dp_sig.parameters.values()):
            dp_kwargs = filter_supported_kwargs(dp_kwargs, set(dp_sig.parameters))
        provider_type, gateway_type = DeepSeekProvider, AiGateway
        if getattr(args, "cold", False):
            provider_type, gateway_type = cold_classes(provider_type, gateway_type, cold_usage)
        provider = provider_type(**dp_kwargs)
        model = provider.model
        migrate(db_path)
        paths = paths_for_db(db_path)
        write_json_atomic(paths.config_dir / "ai.json", gateway_public_config(prod_cfg))

        text = Path(args.doc_path).read_text(encoding="utf-8")
        ctx = AppContext(db_path)
        gw = gateway_type(db_path, paths.config_dir, provider=provider)
        job_id = ctx.job_queue.enqueue(
            "ai.material",
            {
                "text": text,
                "chunk_chars": args.chunk_chars,
                "max_cost_yuan": args.max_cost_yuan,
                "max_tokens": args.max_token_budget,
                "allow_external": True,
            },
            idempotency_key=f"live-material-{args.version}-{hashlib.sha256(args.doc_name.encode()).hexdigest()[:16]}",
        )
        now_iso = datetime.now(UTC).isoformat()
        with ctx.uow() as uow:
            uow.execute(
                "UPDATE job_queue SET status='queued', attempts=0, lease_token=NULL, lease_until=NULL WHERE id=?",
                (job_id,),
            )
            uow.execute(
                "INSERT INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
                "VALUES (?, ?, ?, 0, 0, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET max_tokens=excluded.max_tokens, max_cost_yuan=excluded.max_cost_yuan",
                (job_id, args.max_token_budget, args.max_cost_yuan, now_iso),
            )
        kw = build_pipeline_kwargs(
            args.version,
            text=text,
            job_id=job_id,
            max_tokens=args.max_tokens,
            chunk_chars=args.chunk_chars,
            timeout_s=args.timeout_s,
        )
        req_atomic_policy = kw.get("atomic_split_policy")
        req_atomic_max_parents = kw.get("atomic_max_parents")
        sig = inspect.signature(run_material_pipeline)
        if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            kw = filter_supported_kwargs(kw, set(sig.parameters))
        try:
            res = run_material_pipeline(ctx, gateway=gw, **kw)
            status = str(res.get("status") or "succeeded")
            for fc in res.get("failed_chunks") or []:
                errors.append(
                    {
                        "type": "failed_chunk",
                        "reason": fc.get("reason"),
                        "error": fc.get("error"),
                    }
                )
        except BudgetExceededError as exc:
            status = "paused_budget"
            errors.append(
                {
                    "type": type(exc).__name__,
                    "message": str(exc),
                    "details": getattr(exc, "details", None),
                }
            )
        except Exception as exc:  # noqa: BLE001 - persist redacted per-document failure
            status = "failed"
            errors.append({"type": type(exc).__name__, "message": str(exc)})

        with ctx.uow() as uow:
            uow.execute(
                "UPDATE job_queue SET status=?, updated_at=? WHERE id=?",
                (
                    status if status in ("succeeded", "paused_budget", "failed") else "failed",
                    datetime.now(UTC).isoformat(),
                    job_id,
                ),
            )
        usage = _query_usage(db_path, job_id)
    except Exception as exc:  # noqa: BLE001 - setup errors also persisted without secrets
        status = "failed"
        errors.append({"type": type(exc).__name__, "message": str(exc)})
    finally:
        if ctx is not None:
            ctx.close_services()

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    raw = {
        "document": args.doc_name,
        "version": args.version,
        "analysis_version": res.get("analysis_version"),
        "cold_usage": cold_usage if getattr(args, "cold", False) else None,
        "job_id": job_id,
        "status": status,
        "model": model,
        "code_root": str(code_root),
        "sampling": sampling,
        "analysis": res.get("analysis"),
        "review_groups": res.get("review_groups"),
        "candidates": res.get("candidates") or [],
        "rejected_candidates": res.get("rejected_candidates") or [],
        "relations": res.get("relations") or [],
        "stats": res.get("stats") or {},
        "prompt_version": res.get("prompt_version"),
        "extraction_mode": res.get("extraction_mode"),
        "do_infer_risk": res.get("do_infer_risk"),
        "triage": res.get("triage"),
        "relevance": res.get("relevance"),
        "dedup": res.get("dedup"),
        "enrich": res.get("enrich"),
        "recall_pass": res.get("recall_pass"),
        "precision_review": res.get("precision_review"),
        "precision_rules": res.get("precision_rules"),
        "atomic_split": res.get("atomic_split"),
        "atomic_split_policy": res.get("atomic_split_policy") or req_atomic_policy,
        "atomic_max_parents": (
            res.get("atomic_max_parents")
            if res.get("atomic_max_parents") is not None
            else req_atomic_max_parents
        ),
        "gap_fill": res.get("gap_fill"),
        "merge_review": res.get("merge_review"),
        "link_extract": res.get("link_extract"),
        "budget_details": res.get("budget_details"),
        "usage": usage,
        "cost_yuan": usage.get("cost_yuan", 0.0),
        "latency_ms": elapsed_ms,
        "errors": errors,
    }
    raw = redact_secrets(raw, secrets)
    write_json_atomic(Path(args.worker_out), raw, secrets)
    return raw


def _execute_document(
    *,
    project_root: Path,
    out_dir: Path,
    code_root: Path,
    version: str,
    entry: dict[str, Any],
    args: argparse.Namespace,
) -> dict[str, Any]:
    run_id = f"{out_dir.name}-{hashlib.sha256(str(out_dir.resolve()).encode()).hexdigest()[:10]}"
    doc_key = hashlib.sha256(entry["doc_name"].encode()).hexdigest()[:16]
    db_dir = _live_db_root(project_root) / run_id / version / doc_key / "db"
    db_path = assert_isolated_test_db(db_dir / "board.sqlite3", project_root)
    doc_runtime_dir = db_dir.parent
    if getattr(args, "cold", False) and doc_runtime_dir.exists():
        raise ValueError("冷测须使用新的独立目录，请更换 --out")
    if not args.resume and doc_runtime_dir.exists():
        if not doc_runtime_dir.resolve().is_relative_to(_live_db_root(project_root)):
            raise ValueError(f"拒绝清理非评测测试目录: {doc_runtime_dir}")
        shutil.rmtree(doc_runtime_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    worker_out = doc_runtime_dir / "worker-result.json"
    worker_out.unlink(missing_ok=True)

    cmd = [
        sys.executable,
        str(project_root / "evals" / "live_material.py"),
        "--_worker",
        "--project-root",
        str(project_root),
        "--code-root",
        str(code_root),
        "--version",
        version,
        "--doc-name",
        entry["doc_name"],
        "--doc-path",
        str(entry["doc_path"]),
        "--db",
        str(db_path),
        "--worker-out",
        str(worker_out),
        "--max-cost-yuan",
        str(args.max_cost_yuan),
        "--max-tokens",
        str(args.max_tokens),
        "--max-token-budget",
        str(args.max_token_budget),
        "--chunk-chars",
        str(args.chunk_chars),
        "--timeout-s",
        str(args.timeout_s),
    ]
    if getattr(args, "cold", False):
        cmd.append("--cold")
    if getattr(args, "eval_model", None):
        cmd.extend(["--eval-model", args.eval_model, "--input-price", str(args.input_price),
                    "--output-price", str(args.output_price)])
    if getattr(args, "temperature", None) is not None:
        cmd.extend(["--temperature", str(args.temperature)])
    if getattr(args, "top_p", None) is not None:
        cmd.extend(["--top-p", str(args.top_p)])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(code_root)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        cmd, cwd=str(code_root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    if worker_out.is_file():
        raw = json.loads(worker_out.read_text(encoding="utf-8"))
        if proc.returncode != 0 and raw.get("status") == "succeeded":
            raw["status"] = "failed"
            raw.setdefault("errors", []).append(
                {"type": "WorkerExitError", "message": f"exit {proc.returncode}"}
            )
        if raw.get("job_id"):
            raw["history_job_db"] = str(db_path)
        return raw
    return {
        "document": entry["doc_name"],
        "version": version,
        "job_id": "",
        "status": "failed",
        "model": "",
        "code_root": str(code_root),
        "sampling": resolve_sampling(
            version, getattr(args, "temperature", None), getattr(args, "top_p", None)
        ),
        "candidates": [],
        "rejected_candidates": [],
        "relations": [],
        "stats": {},
        "usage": {},
        "latency_ms": 0.0,
        "errors": [
            {
                "type": "WorkerProcessError",
                "message": f"worker 退出码 {proc.returncode} 且未产出结果文件",
            }
        ],
    }


def _resolve_out_dir(project_root: Path, raw_out: str | None, version: str) -> Path:
    if raw_out:
        p = Path(raw_out).expanduser()
        return (p if p.is_absolute() else project_root / p).resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return (project_root / ".artifacts" / "live-material" / f"{version}-{stamp}").resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实材料 v3-v11 A/B 评测（独立测试 DB，逐文档子进程）")
    parser.add_argument(
        "--code-root", help="代码根目录；缺省 v4-v11 用当前根，v3 用 git archive 解出的基线根"
    )
    parser.add_argument(
        "--git-ref", default="HEAD", help="v3 未指定 --code-root 时的归档引用（默认 HEAD）"
    )
    parser.add_argument(
        "--version", choices=["v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12", "v12-review"], default="v4"
    )
    parser.add_argument(
        "--temperature", type=float, default=None, help="采样温度；v11 默认 0.0，其他版本默认 None"
    )
    parser.add_argument(
        "--top-p", type=float, default=None, help="采样 top_p；v11 默认 1.0，其他版本默认 None"
    )
    parser.add_argument(
        "--gold-dir", help="gold 目录，默认 evals/material_gold，可指定归档 gold.v1 目录"
    )
    parser.add_argument("--documents", nargs="+", help="可选文件名/词干子集，可逗号分隔")
    parser.add_argument(
        "--max-cost-yuan", type=float, default=DEFAULT_MAX_COST_YUAN, help="每文档成本硬上限（元）"
    )
    parser.add_argument(
        "--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="单次模型响应 max_tokens"
    )
    parser.add_argument(
        "--max-token-budget", type=int, default=DEFAULT_MAX_TOKEN_BUDGET, help="每 job 累计 token 预算"
    )
    parser.add_argument("--cold", action="store_true", help="隔离冷测，绕过本地缓存并记录服务端缓存用量")
    parser.add_argument("--eval-model", choices=["deepseek-flash"])
    parser.add_argument("--input-price", type=float)
    parser.add_argument("--output-price", type=float)
    parser.add_argument("--chunk-chars", type=int, default=DEFAULT_CHUNK_CHARS)
    parser.add_argument("--timeout-s", type=float, default=60.0, help="单次模型请求超时秒数")
    parser.add_argument("--out", help="结果目录，默认 .artifacts/live-material/<run>")
    parser.add_argument(
        "--resume", action="store_true", help="跳过同 --out 下已 succeeded 的文档，恢复暂停/失败文档"
    )
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--project-root", help=argparse.SUPPRESS)
    parser.add_argument("--doc-name", help=argparse.SUPPRESS)
    parser.add_argument("--doc-path", help=argparse.SUPPRESS)
    parser.add_argument("--db", help=argparse.SUPPRESS)
    parser.add_argument("--worker-out", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.cold and (args.resume or args.eval_model != "deepseek-flash" or not args.version.startswith("v12")):
        parser.error("冷测仅支持独立的分层 Flash 实测，禁止续跑")
    if args.eval_model or args.input_price is not None or args.output_price is not None:
        if not args.eval_model or not all(x and 0 < x < float("inf") for x in (args.input_price, args.output_price)):
            parser.error("独立评测须指定模型和完整正数费率")

    if args._worker:
        run_worker(args)
        return 0

    project_root = (
        Path(args.project_root).resolve() if args.project_root else Path(__file__).resolve().parents[1]
    )
    if args.max_cost_yuan <= 0 or args.max_tokens <= 0 or args.max_token_budget <= 0:
        parser.error("预算与 max_tokens 必须为正数")
    if args.gold_dir:
        gp = Path(args.gold_dir).expanduser()
        gold_dir = (gp if gp.is_absolute() else project_root / gp).resolve()
    else:
        gold_dir = project_root / "evals" / "material_gold"
    if not gold_dir.is_dir():
        parser.error(f"gold 目录不存在: {gold_dir}")
    try:
        entries = discover_gold(project_root, args.documents, gold_dir=gold_dir)
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    out_dir = _resolve_out_dir(project_root, args.out, args.version)
    out_dir.mkdir(parents=True, exist_ok=True)
    live_root = _live_db_root(project_root)
    live_root.mkdir(parents=True, exist_ok=True)

    if args.code_root:
        code_root = Path(args.code_root).expanduser().resolve()
    elif args.version == "v3":
        code_root = prepare_git_archive_root(project_root, args.git_ref, live_root / "code-roots")
    else:
        code_root = project_root
    if not (code_root / "app").is_dir():
        parser.error(f"code-root 下缺少 app/: {code_root}")

    docs_dir = out_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    sampling = resolve_sampling(args.version, args.temperature, args.top_p)
    if args.resume:
        summary_file = out_dir / "summary.json"
        if summary_file.is_file():
            try:
                prev_summary = json.loads(summary_file.read_text(encoding="utf-8"))
            except ValueError:
                prev_summary = None
            if isinstance(prev_summary, dict) and "sampling" in prev_summary:
                ensure_sampling_matches(prev_summary["sampling"], sampling)
        for entry in entries:
            saved_file = docs_dir / f"{entry['key']}.json"
            if not saved_file.is_file():
                continue
            try:
                saved_row = json.loads(saved_file.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(saved_row, dict):
                ensure_sampling_matches(saved_row.get("sampling"), sampling)

    reports: list[dict[str, Any]] = []
    for entry in entries:
        report_path = docs_dir / f"{entry['key']}.json"
        text = entry["doc_path"].read_text(encoding="utf-8")
        fingerprint = hashlib.sha256()
        for source in sorted((code_root / "app/modules/ai").rglob("*.py")):
            fingerprint.update(source.read_bytes())
        fingerprint.update(text.encode())
        experiment = dict(hash=fingerprint.hexdigest(), model=args.eval_model,
                          prices=[args.input_price, args.output_price], chunk=args.chunk_chars,
                          limit=args.max_tokens, sampling=sampling)
        report = None
        if args.resume and report_path.is_file():
            try:
                saved = json.loads(report_path.read_text(encoding="utf-8"))
            except ValueError:
                saved = None
            if (
                isinstance(saved, dict)
                and (saved.get("experiment") == experiment or (not args.version.startswith("v12") and not args.eval_model and not saved.get("experiment")))
                and saved.get("status") == "succeeded"
                and saved.get("version") == args.version
                and saved.get("code_root") == str(code_root)
            ):
                report = evaluate_document(saved, entry["gold"], text)
                if report != saved:
                    write_json_atomic(report_path, report)
        if report is None:
            raw = _execute_document(
                project_root=project_root,
                out_dir=out_dir,
                code_root=code_root,
                version=args.version,
                entry=entry,
                args=args,
            )
            raw["experiment"] = experiment
            report = evaluate_document(raw, entry["gold"], text)
            write_json_atomic(report_path, report)
            if raw.get("history_job_db"):
                from evals.material_history import archive_report

                archive_report(report, entry["gold"], text, Path(raw["history_job_db"]),
                               archive=live_root / "material-history.sqlite3")
        reports.append(report)
        print(
            f"{entry['doc_name']}: {report['status']} "
            f"cost={report['cost_yuan']:.4f} yuan tokens={report['usage'].get('total_tokens', 0)}",
            flush=True,
        )

    summary = summarize_reports(
        reports,
        version=args.version,
        run=out_dir.name,
        code_root=str(code_root),
        gold_dir=str(gold_dir),
        sampling=sampling,
    )
    write_json_atomic(out_dir / "summary.json", summary)
    print(f"summary={out_dir / 'summary.json'} overall={summary['overall']}")
    if args.cold and not all(verify_cold_usage(r) for r in reports):
        print("未能验证全部请求零缓存命中，请检查各文档 cold_usage 和 usage。")
        return 1
    return 1 if summary["status_by_job"].get("failed", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())

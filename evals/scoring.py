"""Metric scoring helpers for offline AI evaluation."""

from __future__ import annotations

import math


def ratio(hit: int, total: int) -> float:
    return 1.0 if total == 0 else hit / total


def percentile_nearest_rank(samples: list[float], pct: float = 0.95) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = math.ceil(pct * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return float(ordered[idx])


def gate_result(value: float | int | bool, op: str, threshold: float, details: dict | None = None) -> dict:
    ops = {
        "==": lambda a, b: a == b,
        "<=": lambda a, b: a <= b,
        ">=": lambda a, b: a >= b,
        "<": lambda a, b: a < b,
        ">": lambda a, b: a > b,
    }
    passed = bool(ops[op](value, threshold))
    return {
        "pass": passed,
        "measured": value,
        "op": op,
        "threshold": threshold,
        "details": details or {},
    }


def prf_from_counts(tp: int, fp: int, fn: int) -> dict:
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


def match_evidence_prf(
    predictions: list[dict],
    golds: list[dict],
    kinds: list[str] | tuple[str, ...],
    pred_evidence_keys,
    norm_key,
) -> dict:
    """Greedy unique evidence-grounded matching per kind -> micro TP/FP/FN counts."""
    totals = {"tp": 0, "fp": 0, "fn": 0}
    per_kind: dict[str, dict] = {}
    for kind in kinds:
        pk = [p for p in predictions if (p.get("kind") or (p.get("data") or {}).get("kind")) == kind]
        gk = [g for g in golds if g.get("kind") == kind]
        matched_pred: set[int] = set()
        tp = 0
        for g in gk:
            gkey = norm_key(g["evidence_quote"])
            hit_idx = None
            for idx, p in enumerate(pk):
                if idx in matched_pred:
                    continue
                if gkey in pred_evidence_keys(p):
                    hit_idx = idx
                    break
            if hit_idx is not None:
                matched_pred.add(hit_idx)
                tp += 1
        fn = len(gk) - tp
        fp = len(pk) - len(matched_pred)
        per_kind[kind] = {"tp": tp, "fp": fp, "fn": fn}
        totals["tp"] += tp
        totals["fp"] += fp
        totals["fn"] += fn
    return {"totals": totals, "per_kind": per_kind}
